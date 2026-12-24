"""Unit tests cho prompt_hash, elide_middle_ex telemetry, va council_probe --trade-cases (ATB-P0-02, ATB-P1-01)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import agents as AG  # noqa: E402
import council_evals as CE  # noqa: E402
import council_probe as CP  # noqa: E402
import hermes_guards as HG  # noqa: E402


class TestElideMiddleExAndPromptHash(unittest.TestCase):
    def test_elide_middle_ex_no_truncation_returns_zero(self):
        text, dropped = HG.elide_middle_ex("short", 100)
        self.assertEqual(text, "short")
        self.assertEqual(dropped, 0)
        self.assertEqual(HG.elide_middle("short", 100), "short")

    def test_elide_middle_ex_matches_elide_middle_and_counts_dropped(self):
        raw = "A" * 200 + "B" * 200
        out_ex, dropped = HG.elide_middle_ex(raw, 100, marker="...(cat bot)...")
        out_old = HG.elide_middle(raw, 100, marker="...(cat bot)...")
        self.assertEqual(out_ex, out_old)
        self.assertGreater(dropped, 0)
        marker_len = len("...(cat bot)...")
        self.assertEqual(dropped, len(raw) - (len(out_ex) - marker_len))

    def test_prompt_version_id_changes_when_system_prompt_changes(self):
        h1 = AG.prompt_version_id("critic")
        with mock.patch.dict(AG._SYSTEM_V2, {"critic": AG._SYSTEM_V2["critic"] + "\nEXTRA"}):
            h2 = AG.prompt_version_id("critic")
        self.assertEqual(len(h1), 12)
        self.assertNotEqual(h1, h2)

    def test_build_prompt_with_meta_strips_internal_keys_and_reports_elision(self):
        payload = {"symbol": "SOL/USDT:USDT", "_peer_elided_chars": 99}
        for i in range(40):
            payload[f"k{i:02d}"] = f"val_{i}_" + ("X" * 40)
        _sys_p, user_p, _findings, meta = AG.build_prompt_with_meta("critic", payload, max_tokens=250)
        self.assertNotIn("_peer_elided_chars", user_p)
        self.assertEqual(meta["prompt_hash"], AG.prompt_version_id("critic"))
        self.assertEqual(meta["ctx_schema_ver"], AG.CTX_SCHEMA_VER)
        self.assertGreater(meta["ctx_elided_chars"], 0)

    def test_agent_layer_vote_records_prompt_meta_and_peer_elision(self):
        prod_journal = Path(AG.JOURNAL_PATH)
        before_stat = (prod_journal.stat().st_size, prod_journal.stat().st_mtime_ns) if prod_journal.exists() else None
        with tempfile.TemporaryDirectory() as tmp:
            temp_journal = Path(tmp) / "journal.jsonl"
            cfg = SimpleNamespace(
                agents_enabled=True,
                agents_shadow=True,
                agent_provider="stub",
                agent_model="stub-rules",
                agent_timeout_sec=5.0,
                agent_cache_sec=0,
                agent_max_prompt_tokens=220,
                agent_daily_calls=50,
                agent_daily_budget_usd=10.0,
                agent_max_errors=5,
                agent_state_path=str(Path(tmp) / "state.json"),
                agent_max_loops=2,
                agent_retry_attempts=1,
                agent_json_repair=False,
                agent_calib_cap=True,
            )
            layer = AG.AgentLayer(cfg, provider=AG.StubProvider(), journal=str(temp_journal),
                                  state_path=str(Path(tmp) / "state.json"))
            big_payload = {"symbol": "ETH/USDT:USDT", "direction": "LONG", "alpha": 0.3,
                           "_peer_elided_chars": 77}
            for i in range(40):
                big_payload[f"f{i:02d}"] = f"item_{i}_" + ("Z" * 40)
            dec = layer.vote("critic", big_payload)
            self.assertEqual(dec.prompt_hash, AG.prompt_version_id("critic"))
            self.assertEqual(dec.ctx_schema_ver, AG.CTX_SCHEMA_VER)
            self.assertGreater(dec.ctx_elided_chars, 77)
            rec = layer.log_decision(dec, extra={"status": "COUNCIL"})
            self.assertEqual(rec.get("prompt_hash"), dec.prompt_hash)
            self.assertEqual(rec.get("ctx_elided_chars"), dec.ctx_elided_chars)
            self.assertTrue(temp_journal.is_file())
        after_stat = (prod_journal.stat().st_size, prod_journal.stat().st_mtime_ns) if prod_journal.exists() else None
        self.assertEqual(after_stat, before_stat)


class TestCouncilEvalsByPromptHash(unittest.TestCase):
    def test_by_prompt_hash_handles_legacy_and_separates_cohorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            jp = Path(tmp) / "journal.jsonl"
            rows = [
                {"ts": 1000, "event": "AGENT", "status": "COUNCIL", "role": "critic", "model": "m1",
                 "symbol": "BTC/USDT:USDT", "direction": "LONG", "action": "ALLOW", "confidence": 0.7},
                {"ts": 1050, "event": "CLOSE", "pair": "BTC/USDT:USDT", "direction": "LONG",
                 "won": True, "r": 1.0, "pnl": 10.0},
                {"ts": 2000, "event": "AGENT", "status": "COUNCIL", "role": "critic", "model": "m1",
                 "symbol": "SOL/USDT:USDT", "direction": "LONG", "action": "ALLOW", "confidence": 0.6,
                 "prompt_hash": "abc123def456", "ctx_schema_ver": "v1", "ctx_elided_chars": 120},
                {"ts": 2050, "event": "CLOSE", "pair": "SOL/USDT:USDT", "direction": "LONG",
                 "won": True, "r": 1.5, "pnl": 15.0},
                {"ts": 2100, "event": "AGENT", "status": "COUNCIL", "role": "critic", "model": "m1",
                 "symbol": "ETH/USDT:USDT", "direction": "SHORT", "action": "VETO", "confidence": 0.8,
                 "prompt_hash": "abc123def456", "ctx_schema_ver": "v1", "ctx_elided_chars": 0},
                {"ts": 2150, "event": "CLOSE", "pair": "ETH/USDT:USDT", "direction": "SHORT",
                 "won": False, "r": -1.0, "pnl": -10.0},
            ]
            jp.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            rep = CE.model_leaderboard(str(jp), window_sec=3600, min_n=1, now=3000)
            self.assertIn("legacy", rep["by_prompt_hash"])
            self.assertIn("abc123def456", rep["by_prompt_hash"])
            c_new = rep["by_prompt_hash"]["abc123def456"]
            self.assertEqual(c_new["matched"], 2)
            self.assertAlmostEqual(c_new["value_r"], 2.5)
            self.assertAlmostEqual(c_new["elided_pct"], 0.5)
            self.assertAlmostEqual(rep["per_model"]["m1"]["mean_elided_chars"], 40.0)


class TestCouncilProbeTradeCases(unittest.TestCase):
    def test_assertions_and_paired_trade_probe_with_stub(self):
        cases = [
            {
                "payload": {
                    "symbol": "BTC/USDT:USDT",
                    "direction": "LONG",
                    "alpha": 0.3,
                    "lessons_hint": "TREND|UP|LONG n=25 avgR=0.2",
                    "data_stale": True,
                },
                "outcome": {"won": True, "r": 1.2},
            },
            {
                "payload": {"symbol": "ETH/USDT:USDT", "direction": "SHORT", "alpha": -0.3},
                "outcome": {"won": False, "r": -1.0},
            },
        ]
        ck_bad = CP.check_trade_assertions(
            {"action": "ALLOW", "reasons": ["looks good"], "risk_flags": []},
            cases[0]["payload"],
        )
        self.assertTrue(ck_bad["parse_ok"])
        self.assertFalse(ck_bad["lessons_cited"])
        self.assertFalse(ck_bad["stale_acknowledged"])

        ck_ok = CP.check_trade_assertions(
            {"action": "ALLOW", "reasons": ["bucket n=25; data cu/stale"], "risk_flags": []},
            cases[0]["payload"],
        )
        self.assertTrue(ck_ok["lessons_cited"])
        self.assertTrue(ck_ok["stale_acknowledged"])

        fn_a = lambda pl: {"action": "ALLOW", "confidence": 0.7, "reasons": ["n=25 stale"]}
        fn_b = lambda pl: (
            {"action": "ALLOW", "confidence": 0.8, "reasons": ["n=25 stale"]}
            if pl.get("direction") == "LONG"
            else {"action": "VETO", "confidence": 0.8, "reasons": ["risk"]}
        )
        rep = CP.probe_trade_cases(cases, fn_a, fn_b)
        self.assertEqual(rep["delta"]["flips"], 1)
        self.assertIsNotNone(rep["delta"]["brier_delta"])
        self.assertEqual(rep["b"]["value_r"], 2.2)


if __name__ == "__main__":
    unittest.main()
