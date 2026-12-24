"""Tests for Google Gemini OpenAI-compatible council provider and probing."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import agents  # noqa: E402
import model_audit  # noqa: E402
import provider_probe  # noqa: E402


class _FakeResp:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or ""

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"{self.status_code} Error", response=self
            )


class TestGeminiProvider(unittest.TestCase):
    def test_strips_prefix_and_sends_top_level_reasoning_effort(self):
        captured: list[dict] = []

        def fake_post(url, headers=None, json=None, timeout=None):
            captured.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
            return _FakeResp(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": '{"action":"ALLOW","confidence":0.8,"reasons":["ok"],"risk_flags":[]}'
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                },
            )

        p = agents.GeminiApiProvider(
            model="gemini/gemini-2.5-flash",
            api_key="AIzaSyFakeKeyForUnitTest1234567890",
            reasoning_effort="low",
        )
        with mock.patch("requests.post", side_effect=fake_post):
            res = p.complete("sys", "usr", timeout=15.0)
        self.assertIn("ALLOW", res["text"])
        self.assertEqual(p.name, "gemini")
        self.assertEqual(captured[0]["json"]["model"], "gemini-2.5-flash")
        self.assertEqual(captured[0]["json"]["reasoning_effort"], "low")
        self.assertNotIn("reasoning", captured[0]["json"])
        self.assertEqual(
            captured[0]["url"],
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        self.assertEqual(
            captured[0]["headers"]["Authorization"],
            "Bearer AIzaSyFakeKeyForUnitTest1234567890",
        )

    def test_omits_reasoning_effort_when_off(self):
        p = agents.GeminiApiProvider(model="gemini-2.5-flash", api_key="k", reasoning_effort="off")
        self.assertNotIn("reasoning_effort", p.extra_body)
        p2 = agents.GeminiApiProvider(model="gemini-2.5-flash", api_key="k", reasoning_effort="")
        self.assertNotIn("reasoning_effort", p2.extra_body)

    def test_retries_without_reasoning_effort_on_400(self):
        calls: list[dict] = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(dict(json or {}))
            if "reasoning_effort" in (json or {}):
                return _FakeResp(
                    400, text='{"error":{"message":"Unsupported reasoning_effort parameter"}}'
                )
            return _FakeResp(
                200,
                {
                    "choices": [{"message": {"content": '{"action":"VETO","confidence":0.7}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10},
                },
            )

        p = agents.GeminiApiProvider(
            model="gemini-2.5-flash", api_key="AIzaSyFake12345678901234567890", reasoning_effort="low"
        )
        with mock.patch("requests.post", side_effect=fake_post):
            res = p.complete("sys", "usr", timeout=10.0)
        self.assertIn("VETO", res["text"])
        self.assertIn("reasoning_effort", calls[0])
        self.assertNotIn("reasoning_effort", calls[-1])
        # extra_body restored for subsequent calls
        self.assertEqual(p.extra_body.get("reasoning_effort"), "low")

    def test_json_mode_degrades_schema_object_off(self):
        modes_seen: list[str] = []

        def fake_post(url, headers=None, json=None, timeout=None):
            rf = (json or {}).get("response_format")
            if rf is None:
                modes_seen.append("off")
                return _FakeResp(200, {"choices": [{"message": {"content": '{"action":"ALLOW","confidence":0.6}'}}]})
            modes_seen.append(rf["type"])
            return _FakeResp(400, text="bad response_format")

        p = agents.GeminiApiProvider(
            model="gemini-2.5-flash", api_key="AIzaSyFake12345678901234567890", reasoning_effort="off"
        )
        with mock.patch("requests.post", side_effect=fake_post):
            res = p.complete("s", "u", timeout=10.0)
        self.assertIn("ALLOW", res["text"])
        self.assertEqual(modes_seen, ["json_schema", "json_object", "off"])
        self.assertEqual(p.json_mode_used, "off")

    def test_missing_key_raises_clean_error(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            p = agents.GeminiApiProvider(model="gemini-2.5-flash", api_key="", use_adc=False)
            with self.assertRaises(RuntimeError) as ctx:
                p.complete("s", "u")
            self.assertIn("GEMINI_API_KEY", str(ctx.exception))


class TestGeminiAuthAndRedaction(unittest.TestCase):
    def test_resolve_bearer_precedence(self):
        with mock.patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "env-gemini",
                "GOOGLE_API_KEY": "env-google",
                "CLOUDSDK_AUTH_ACCESS_TOKEN": "ya29.tok-from-env-1234567890",
            },
            clear=True,
        ):
            self.assertEqual(agents._resolve_gemini_bearer("explicit"), "explicit")
            self.assertEqual(agents._resolve_gemini_bearer(""), "env-gemini")
        with mock.patch.dict(
            os.environ, {"GOOGLE_API_KEY": "env-google"}, clear=True
        ):
            self.assertEqual(agents._resolve_gemini_bearer(""), "env-google")
        with mock.patch.dict(
            os.environ, {"CLOUDSDK_AUTH_ACCESS_TOKEN": "ya29.tok-from-env-1234567890"}, clear=True
        ):
            self.assertEqual(agents._resolve_gemini_bearer("", use_adc=False), "")
            self.assertEqual(
                agents._resolve_gemini_bearer("", use_adc=True),
                "ya29.tok-from-env-1234567890",
            )

    def test_redact_secrets_scrubs_google_keys_and_oauth(self):
        raw = "HTTP 401: key=AIzaSyD-1234567890abcdefghijklmno tok=ya29.a0AfH6SMBx1234567890abcdef"
        red = agents._redact_secrets(raw)
        self.assertNotIn("AIzaSyD-", red)
        self.assertNotIn("ya29.a0Af", red)
        self.assertIn("AIza<redacted>", red)
        self.assertIn("ya29.<redacted>", red)


class TestGeminiCouncilRoutingAndTools(unittest.TestCase):
    def _cfg(self, **kw):
        base = dict(
            agent_provider="gemini",
            agent_model="gemini-2.5-flash",
            agent_council_gemini="gemini-2.5-flash,gemini-2.5-pro",
            agent_council_gemini_until="",
            agent_gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            agent_gemini_api_key="AIzaSyFakeCouncilKey123456789012",
            agent_gemini_use_adc=False,
            agent_gemini_timeout_sec=45.0,
            agent_gemini_max_tokens=1024,
            agent_gemini_reasoning_effort="low",
            gemini_skip_models="",
            agent_council_models="auto",
            agent_council_models_candidates="",
            agent_council_antigravity="",
            agent_council_muse="",
            agent_council_muse_cli="",
            agent_council_qwen="",
            agent_council_qwencloud="",
            agent_council_local="",
        )
        base.update(kw)
        return SimpleNamespace(**base)

    def test_inactive_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            c = self._cfg(agent_gemini_api_key="")
            self.assertEqual(agents._gemini_council_models(c), [])
            self.assertEqual(agents.build_provider(c).name, "stub")

    def test_active_with_key_and_skip_models(self):
        c = self._cfg(gemini_skip_models="gemini-2.5-pro")
        self.assertEqual(agents._gemini_council_models(c), ["gemini/gemini-2.5-flash"])
        c2 = self._cfg(gemini_skip_models="gemini/gemini-2.5-flash")
        self.assertEqual(agents._gemini_council_models(c2), ["gemini/gemini-2.5-pro"])
        self.assertEqual(agents.build_provider(c).name, "gemini")

    def test_provider_groups_and_date_block(self):
        c = self._cfg(agent_council_gemini_until="2099-01-01")
        with mock.patch.dict(os.environ, {}, clear=True):
            models = agents._council_models(c)
        self.assertFalse(any(m.startswith("gemini/") for m in models))

        groups = dict((tag, ms) for ms, tag in agents._provider_groups({"gemini/gemini-2.5-flash": object(), "auto": object()}))
        self.assertEqual(groups["gemini"], ["gemini/gemini-2.5-flash"])
        self.assertEqual(groups["copilot"], ["auto"])

    def test_classify_http_errors(self):
        self.assertEqual(agents.classify_provider_error(1, "HTTP 401: invalid api key"), "AUTH")
        self.assertEqual(agents.classify_provider_error(1, "HTTP 402: insufficient credit"), "PAYMENT")
        self.assertEqual(agents.classify_provider_error(1, "HTTP 429: too many requests"), "RATE")

    def test_model_audit_and_provider_probe(self):
        parsed = model_audit.parse_models(
            "AGENT_COUNCIL_GEMINI=gemini-2.5-flash\nGEMINI_SKIP_MODELS=gemini/old-model\n"
        )
        names = [m for _k, m in parsed]
        self.assertIn("gemini-2.5-flash", names)
        self.assertIn("gemini/old-model", names)

        class _OkProv:
            json_mode_used = "schema"

            def complete(self, s, u, timeout=10.0):
                return {"text": '{"action":"ALLOW","confidence":0.5,"reasons":["ok"],"risk_flags":[]}'}

        mid, code, _secs, info = provider_probe.probe_gemini("gemini-2.5-flash", provider=_OkProv())
        self.assertEqual((mid, code), ("gemini-2.5-flash", "OK"))
        self.assertIn("parse=ok", info)

        class _AuthFailProv:
            def complete(self, s, u, timeout=10.0):
                raise RuntimeError("HTTP 401: invalid api key AIzaSySecretKey1234567890123456")

        _mid, code2, _secs2, info2 = provider_probe.probe_gemini("gemini-2.5-flash", provider=_AuthFailProv())
        self.assertEqual(code2, "AUTH")
        self.assertNotIn("AIzaSySecret", info2)

    def test_provider_probe_antigravity(self):
        class _OkAgy:
            def complete(self, s, u, timeout=60.0):
                return {"text": '```json\n{"action":"ALLOW","confidence":0.6,"reasons":["ok"],"risk_flags":[]}\n```'}

        mid, code, _secs, info = provider_probe.probe_antigravity(
            "gemini-4-hydrogen-low", provider=_OkAgy()
        )
        self.assertEqual((mid, code), ("gemini-4-hydrogen-low", "OK"))
        self.assertIn("parse=ok", info)

        class _TimeoutAgy:
            def complete(self, s, u, timeout=60.0):
                raise RuntimeError("timed out after 60s")

        _m2, code2, _s2, _i2 = provider_probe.probe_antigravity(
            "gemini-4-hydrogen-low", provider=_TimeoutAgy()
        )
        self.assertEqual(code2, "ERR")


if __name__ == "__main__":
    unittest.main()
