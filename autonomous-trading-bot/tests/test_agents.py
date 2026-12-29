# -*- coding: utf-8 -*-
"""test_agents.py — tang multi-AI agent Phase 1: co van, offline, fail-open.

Vi sao test nay quan trong:
  1) Agent KHONG duoc co kha nang doi hanh vi trading -> kiem tra module khong
     import risk/portfolio/bot va khong chua lenh dat/huy lenh.
  2) Test suite KHONG duoc cham mang -> dung StubProvider / provider gia lap.
  3) Moi loi (provider, JSON sai, het ngan sach) phai FAIL-OPEN: tra NO_OPINION,
     khong bao gio nem loi ra ngoai (neu nem, vong lap trading se chet).
  4) Guardrail phai hoat dong: cache, tran cuoc goi/ngay, tran tien/ngay,
     circuit breaker khi loi lien tiep, state luu qua file + reset theo ngay.

Chay: python -m unittest tests.test_agents -v
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agents as A  # noqa: E402


class _FixedProvider:
    """Provider gia lap tra ve dung 1 chuoi (khong mang)."""

    name = "fixed"

    def __init__(self, text: str, model: str = "fixed-1"):
        self.text = text
        self.model = model
        self.calls = 0

    def complete(self, system: str, user: str, *, timeout: float = 5.0) -> dict:
        self.calls += 1
        return {"text": self.text, "tokens_in": 100, "tokens_out": 20}


class _BoomProvider:
    """Provider luon loi -> de kiem tra fail-open + circuit breaker."""

    name = "boom"

    def __init__(self, model: str = "boom-1"):
        self.model = model
        self.calls = 0

    def complete(self, system: str, user: str, *, timeout: float = 5.0) -> dict:
        self.calls += 1
        raise RuntimeError("simulated provider error")


def _cfg(**kw):
    base = dict(agents_enabled=True, agents_shadow=True, agent_cache_sec=900,
                agent_timeout_sec=5, agent_max_prompt_tokens=1200,
                agent_daily_calls=50, agent_daily_budget_usd=1.0,
                agent_max_errors=3, agent_provider="stub", agent_model="")
    base.update(kw)
    return SimpleNamespace(**base)


def _layer(provider=None, tmp=None, **kw):
    d = tmp or tempfile.mkdtemp()
    return A.AgentLayer(_cfg(**kw), provider=provider,
                        journal=os.path.join(d, "journal.jsonl"),
                        state_path=os.path.join(d, "state.json"))


class TestRoleProviderRouting(unittest.TestCase):
    def test_roles_use_configured_providers_and_keep_default_for_others(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_provider="stub", agent_model="base-model",
                   agent_role_arbiter_provider="copilot_cli",
                   agent_role_arbiter_model="",
                   agent_role_reflect_provider="antigravity",
                   agent_role_reflect_model="gemini-4-hydrogen-high")
        primary = _FixedProvider('{"action":"ALLOW","confidence":0.8}',
                                 model="base-model")
        built = []
        original = A.build_provider

        def fake_build_provider(role_cfg, log=None):
            built.append((role_cfg.agent_provider, role_cfg.agent_model))
            provider = _FixedProvider('{"action":"ALLOW","confidence":0.8}',
                                      model=role_cfg.agent_model)
            provider.name = role_cfg.agent_provider
            return provider

        A.build_provider = fake_build_provider
        try:
            layer = A.AgentLayer(cfg, provider=primary,
                                 journal=os.path.join(tmp, "journal.jsonl"),
                                 state_path=os.path.join(tmp, "state.json"))
            arbiter = layer.vote("arbiter", {"case": "arbiter"})
            reflect = layer.vote("reflect", {"case": "reflect"})
            critic = layer.vote("critic", {"case": "critic"})
        finally:
            A.build_provider = original

        self.assertEqual(built, [("copilot_cli", ""),
                                 ("antigravity", "gemini-4-hydrogen-high")])
        self.assertEqual((arbiter.provider, arbiter.model), ("copilot_cli", ""))
        self.assertEqual((reflect.provider, reflect.model),
                         ("antigravity", "gemini-4-hydrogen-high"))
        self.assertEqual((critic.provider, critic.model), ("fixed", "base-model"))

    def test_antigravity_provider_can_be_built(self):
        provider = A.build_provider(SimpleNamespace(
            agent_provider="antigravity", agent_model="gemini-4-hydrogen-high",
            agent_antigravity_bin="agy"))
        self.assertIsInstance(provider, A.AntigravityCliProvider)
        self.assertEqual(provider.model, "gemini-4-hydrogen-high")

    def test_role_provider_pause_fails_open_without_call(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_role_arbiter_provider="copilot_cli")
        built = []
        original_build = A.build_provider
        original_blocked = A._provider_blocked

        def fake_build_provider(role_cfg, log=None):
            provider = _FixedProvider('{"action":"VETO","confidence":1.0}',
                                      model=role_cfg.agent_model)
            provider.name = role_cfg.agent_provider
            built.append(provider)
            return provider

        A.build_provider = fake_build_provider
        A._provider_blocked = lambda provider, cfg: "paused"
        try:
            layer = A.AgentLayer(cfg, provider=_FixedProvider("{}"),
                                 journal=os.path.join(tmp, "journal.jsonl"),
                                 state_path=os.path.join(tmp, "state.json"))
            decision = layer.vote("arbiter", {"case": "paused"})
        finally:
            A.build_provider = original_build
            A._provider_blocked = original_blocked

        self.assertEqual(decision.action, "NO_OPINION")
        self.assertIn("paused", decision.note)
        self.assertEqual(built[0].calls, 0)


class TestParseDecision(unittest.TestCase):
    def test_json_hop_le(self):
        out = A.parse_decision(json.dumps({"action": "VETO", "confidence": 0.8,
                                           "reasons": ["x"], "risk_flags": ["y"]}))
        self.assertEqual(out["action"], "VETO")
        self.assertAlmostEqual(out["confidence"], 0.8)
        self.assertEqual(out["parse"], "ok")

    def test_json_lan_trong_van_ban(self):
        out = A.parse_decision('Day la ket qua:\n{"action":"ALLOW","confidence":1.5}\nhet')
        self.assertEqual(out["action"], "ALLOW")
        self.assertAlmostEqual(out["confidence"], 1.0)   # kep ve 0..1

    def test_rac_fail_open(self):
        self.assertEqual(A.parse_decision("khong phai json")["action"], "NO_OPINION")
        self.assertEqual(A.parse_decision("")["action"], "NO_OPINION")
        self.assertEqual(A.parse_decision(None)["action"], "NO_OPINION")

    def test_dong_nghia_action(self):
        self.assertEqual(A.parse_decision('{"action":"BLOCK"}')["action"], "VETO")
        self.assertEqual(A.parse_decision('{"verdict":"yes"}')["action"], "ALLOW")
        self.assertEqual(A.parse_decision('{"action":"???"}')["action"], "NO_OPINION")


class TestStubProvider(unittest.TestCase):
    def test_tat_dinh_va_dung_rule(self):
        p = A.StubProvider()
        sysp, user = A.build_prompt("critic", {
            "role": "critic", "direction": "SHORT", "rsi": 20.0, "alpha": 0.2,
            "atr_pct": 0.01, "news_score": 0.0, "urgent_bearish": 0})
        d1 = A.parse_decision(p.complete(sysp, user)["text"])
        d2 = A.parse_decision(p.complete(sysp, user)["text"])
        self.assertEqual(d1["action"], "VETO")          # SHORT khi RSI 20
        self.assertEqual(d1, d2)                        # tat dinh
        self.assertEqual(p.calls, 2)

    def test_stub_bat_vi_mo_xau(self):
        p = A.StubProvider()
        sysp, user = A.build_prompt("macro", {
            "role": "macro", "direction": "LONG", "rsi": 55.0, "alpha": 0.3,
            "news_score": -0.7, "urgent_bearish": 25})
        self.assertEqual(A.parse_decision(p.complete(sysp, user)["text"])["action"],
                         "VETO")

    def test_stub_allow_khi_thuan(self):
        p = A.StubProvider()
        sysp, user = A.build_prompt("critic", {
            "role": "critic", "direction": "LONG", "rsi": 60.0, "alpha": 0.30,
            "atr_pct": 0.009, "news_score": 0.4, "urgent_bearish": 0})
        self.assertEqual(A.parse_decision(p.complete(sysp, user)["text"])["action"],
                         "ALLOW")

    def test_stub_review_rut_bai_hoc(self):
        p = A.StubProvider()
        win = A.build_prompt("review", {"role": "review", "r_multiple": 0.74,
                                        "won": True})
        loss = A.build_prompt("review", {"role": "review", "r_multiple": -1.0,
                                         "won": False})
        d_win = A.parse_decision(p.complete(*win)["text"])
        d_loss = A.parse_decision(p.complete(*loss)["text"])
        self.assertEqual(d_win["action"], "ALLOW")
        self.assertEqual(d_loss["action"], "VETO")
        self.assertIn("SL day du", d_loss["reasons"][0])


class TestGuardrails(unittest.TestCase):
    def test_cache_khong_goi_lai_provider(self):
        p = _FixedProvider('{"action":"ALLOW","confidence":0.5}')
        lyr = _layer(provider=p)
        pay = A.setup_payload("BTC/USDT:USDT", "LONG", 0.3, "B_BREAKOUT_RETEST",
                              {"rsi": 60.0}, {"score": 0.2})
        d1 = lyr.vote("critic", pay)
        d2 = lyr.vote("critic", pay)
        self.assertFalse(d1.cache_hit)
        self.assertTrue(d2.cache_hit)
        self.assertEqual(p.calls, 1)              # chi goi 1 lan
        self.assertEqual(d2.action, "ALLOW")

    def test_tran_cuoc_goi_ngay(self):
        p = _FixedProvider('{"action":"ALLOW","confidence":0.5}')
        lyr = _layer(provider=p, agent_daily_calls=1)
        lyr.vote("critic", {"a": 1})
        d2 = lyr.vote("critic", {"a": 2})
        self.assertEqual(p.calls, 1)              # khong goi them
        self.assertEqual(d2.action, "NO_OPINION")
        self.assertIn("tran cuoc goi", d2.note)

    def test_tran_ngan_sach_ngay(self):
        p = _FixedProvider('{"action":"ALLOW","confidence":0.5}')
        lyr = _layer(provider=p, agent_daily_budget_usd=0.0)
        d = lyr.vote("critic", {"a": 1})
        self.assertEqual(p.calls, 0)
        self.assertEqual(d.action, "NO_OPINION")
        self.assertIn("ngan sach", d.note)

    def test_fail_open_khi_provider_loi(self):
        p = _BoomProvider()
        lyr = _layer(provider=p)
        d = lyr.vote("critic", {"a": 1})
        self.assertEqual(d.action, "NO_OPINION")   # khong nem loi
        self.assertIn("loi provider", d.note)
        self.assertEqual(d.confidence, 0.0)

    def test_circuit_breaker_tat_sau_n_lan_loi(self):
        """(13/10) Cau dao theo TUNG provider: provider loi bi tat, KHONG keo ca hoi dong.

        Loi that: 5 loi lien tiep tu Copilot (het quota thang) da tat CA file state ->
        moi provider (Qwen, local) bi chan suot ngay => hoi dong im lang
        (do 48h: 328 ban ghi AGENT, 0 VETO/0 ALLOW).
        """
        p = _BoomProvider()
        lyr = _layer(provider=p, agent_max_errors=2)
        lyr.vote("critic", {"a": 1})
        lyr.vote("critic", {"a": 2})
        self.assertTrue(lyr.budget.provider_disabled(p.name), "provider loi phai bi tat")
        self.assertEqual(lyr.budget.disabled(), "",
                         "KHONG duoc tat toan cuc vi loi cua 1 provider")
        before = p.calls
        d = lyr.vote("critic", {"a": 3})
        self.assertEqual(p.calls, before)          # khong goi nua
        self.assertIn("TAT", d.note)

    def test_json_rac_tu_provider_van_an_toan(self):
        lyr = _layer(provider=_FixedProvider("day khong phai json"))
        d = lyr.vote("critic", {"a": 1})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(d.risk_flags, [])

    def test_state_luu_file_va_reset_theo_ngay(self):
        tmp = tempfile.mkdtemp()
        st = os.path.join(tmp, "state.json")
        now = [1_700_000_000.0]
        b = A.AgentBudget(st, daily_calls=5, now_fn=lambda: now[0])
        b.note(cost=0.25, ok=True)
        self.assertEqual(b.calls(), 1)
        self.assertAlmostEqual(b.cost(), 0.25)
        b2 = A.AgentBudget(st, daily_calls=5, now_fn=lambda: now[0])
        self.assertEqual(b2.calls(), 1)            # khong reset cung ngay
        now[0] += 86400.0                          # sang ngay moi (UTC)
        b3 = A.AgentBudget(st, daily_calls=5, now_fn=lambda: now[0])
        self.assertEqual(b3.calls(), 0)
        self.assertAlmostEqual(b3.cost(), 0.0)
        self.assertEqual(b3.disabled(), "")

    def test_tat_mac_dinh_khi_cfg_khong_bat(self):
        lyr = _layer(provider=_FixedProvider("{}"), agents_enabled=False)
        self.assertFalse(lyr.enabled())
        d = lyr.vote("critic", {"a": 1})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(d.note, "agents_enabled=false")


class TestShadowIsolation(unittest.TestCase):
    """Agent chi CO VAN: khong the doi hanh vi trading, khong lo bi mat."""

    def test_shadow_mac_dinh_true(self):
        lyr = _layer(provider=_FixedProvider('{"action":"VETO"}'))  # cfg bat san trong _cfg()
        self.assertTrue(lyr.shadow)
        d = lyr.vote("critic", {"a": 1})
        self.assertTrue(d.shadow)                  # nguoi goi biet la chi tham khao

    def test_module_khong_the_doi_hanh_vi_trading(self):
        """Khong co IMPORT that su toi risk/portfolio/bot + khong lenh dat/huy lenh.

        Chi xet dong import thuc (docstring co the nhac ten module de giai thich).
        """
        import re
        src = inspect.getsource(A)
        import_lines = [ln.strip() for ln in src.splitlines()
                        if re.match(r"\s*(import|from)\s+\w", ln)]
        for ln in import_lines:
            for bad_mod in ("risk", "portfolio", "bot", "turbo_demo"):
                self.assertFalse(
                    re.match(r"(import|from)\s+%s\b" % bad_mod, ln),
                    f"agents.py khong duoc import {bad_mod}: {ln}")
        for bad in ("create_order", "create_market_order", "close_position",
                    "stop_tp_orders", "_flatten", "kill.tripped"):
            self.assertNotIn(bad, src, f"agents.py khong duoc chua {bad}")

    def test_journal_ghi_event_agent_va_dem_duoc(self):
        tmp = tempfile.mkdtemp()
        jp = os.path.join(tmp, "journal.jsonl")
        lyr = A.AgentLayer(_cfg(), provider=_FixedProvider('{"action":"VETO"}'),
                           journal=jp, state_path=os.path.join(tmp, "st.json"))
        dec = lyr.vote("critic", {"a": 1})
        rec = lyr.log_decision(dec, extra={"symbol": "BTC/USDT:USDT", "status": "SETUP"})
        self.assertEqual(rec.get("event"), "AGENT")
        self.assertEqual(rec.get("action"), "VETO")
        self.assertEqual(A.count_agent_events(jp), {"critic:VETO": 1})
        # khong lan vao du lieu lenh: khong co truong entry/order
        self.assertNotIn("entry", rec)

    def test_log_decision_nhan_ca_dict_tu_hoi_dong(self):
        """(14/10) `multi_model_council` tra `votes` dang DICT; truoc day `log_decision`
        goi `dec.to_dict()` -> AttributeError bi nuot im lang => MOI phieu VETO/ALLOW cua
        hoi dong khong vao journal (health tool chi thay model treo, bang chung cap quyen
        veto khong bao gio tang)."""
        tmp = tempfile.mkdtemp()
        jp = os.path.join(tmp, "journal.jsonl")
        lyr = A.AgentLayer(_cfg(), provider=_FixedProvider('{"action":"ALLOW"}'),
                           journal=jp, state_path=os.path.join(tmp, "st.json"))
        as_dict = {"role": "critic", "agent": "qwen/mimo-v2.6-pro",
                   "action": "VETO", "confidence": 0.8, "reasons": ["nguoc xu huong"],
                   "risk_flags": [], "shadow": True}
        rec = lyr.log_decision(as_dict, extra={"symbol": "ETH/USDT:USDT",
                                               "status": "COUNCIL",
                                               "model": "qwen/mimo-v2.6-pro"})
        self.assertEqual(rec.get("event"), "AGENT", "phieu dang dict phai duoc ghi")
        self.assertEqual(rec.get("action"), "VETO")
        self.assertEqual(A.count_agent_events(jp), {"critic:VETO": 1})
        # dau vao rac -> tra {} chu KHONG nem loi (fail-open)
        self.assertEqual(lyr.log_decision(object()), {})

    def test_payload_khong_chua_bi_mat_va_on_dinh_cache(self):
        p = A.setup_payload("SOL/USDT:USDT", "SHORT", 0.123456, "A_TREND_PULLBACK",
                            {"rsi": 47.777, "atr_pct": 0.01234567}, {"score": 0.2})
        self.assertEqual(p["alpha"], 0.123)        # lam tron -> cache hit
        self.assertEqual(p["rsi"], 47.8)
        body = json.dumps(p).lower()
        self.assertNotIn("api", body)
        self.assertNotIn("key", body)
        self.assertNotIn("balance", body)

    def test_build_prompt_cat_theo_ngan_sach(self):
        """Ngân sách token vẫn cắt được body khi payload gồm NHIỀU trường.

        (14/10) Một trường đơn dài 50.000 ký tự giờ bị `prompt_guard` cắt còn 120 ký tự
        TRƯỚC khi tới bước cắt theo ngân sách — nên để kiểm tra ngân sách, dùng nhiều
        trường (mỗi trường đều hợp lệ).
        """
        payload = {"f%03d" % i: "y" * 100 for i in range(120)}
        _sys, user = A.build_prompt("critic", payload, max_tokens=200)
        self.assertLessEqual(len(user), 200 * 4 + 200)
        self.assertIn("cat bot", user)

    def test_cost_usd_theo_bang_gia(self):
        self.assertGreater(A.cost_usd("gpt-4o-mini", 1_000_000, 0), 0)
        self.assertAlmostEqual(A.cost_usd("stub-rules", 10 ** 6, 10 ** 6), 0.0)
        # model la -> tinh gia cao cho an toan (khong the vuot tran ngan sach)
        self.assertGreater(A.cost_usd("model-la-hoac", 10 ** 6, 0), 0)

    def test_provider_factory_fallback_stub(self):
        # (09/12) Cach ly khoi moi truong THAT: may nay co OPENAI_API_KEY trong OS env
        # nen `build_provider('openai')` tra 'openai' chu khong 'stub' — test doi thanh
        # phu thuoc may chu khong phai loi code. Tien de cua test la "thieu key".
        old = os.environ.pop("OPENAI_API_KEY", None)
        try:
            p = A.build_provider(SimpleNamespace(agent_provider="openai", agent_model=""))
            self.assertEqual(p.name, "stub")           # thieu key -> stub, khong crash
            p2 = A.build_provider(SimpleNamespace(agent_provider="khong-ton-tai"))
            self.assertEqual(p2.name, "stub")
            p3 = A.build_provider(None)
            self.assertEqual(p3.name, "stub")
        finally:
            if old is not None:
                os.environ["OPENAI_API_KEY"] = old

class _FakeRunner:
    """Runner gia lap cho CopilotCliProvider (khong chay subprocess that)."""

    def __init__(self, rc=0, out="", err=""):
        self.rc, self.out, self.err = rc, out, err
        self.calls: list = []

    def __call__(self, cmd, timeout, cwd=None, env=None):
        self.calls.append({"cmd": cmd, "timeout": timeout, "cwd": cwd})
        return self.rc, self.out, self.err

class TestReviewPayload(unittest.TestCase):
    """01/10: review phai gui DU ngu canh, neu khong agent luon tra NO_OPINION."""

    def test_extra_duoc_gui_kem(self):
        p = A.review_payload("SOL/USDT:USDT", "SHORT", -1.02, False, "SL", "NONE",
                             extra={"entry": 117.9, "mfe_r": 0.4, "partial": True,
                                    "pnl": -10.5, "had_feats": True})
        for k in ("entry", "mfe_r", "partial", "pnl", "had_feats"):
            self.assertIn(k, p)
        self.assertEqual(p["strategy"], "NONE")
        self.assertEqual(p["direction"], "SHORT")
        self.assertEqual(p["exit_reason"], "SL")

    def test_khong_extra_van_chay(self):
        p = A.review_payload("BTC/USDT:USDT", "long", 0.5, True, "TP", "NONE")
        self.assertEqual(p["direction"], "LONG")
        self.assertTrue(p["won"])


class _RoleProvider:
    """Provider gia lap tra JSON khac nhau theo VAI TRO (doc tu user message)."""

    name = "rolebot"
    model = "role-1"

    def __init__(self, by_role: dict, default: dict | None = None):
        self.by_role = dict(by_role or {})
        self.default = dict(default or {"action": "NO_OPINION", "confidence": 0.0})
        self.calls = 0
        self.seen = []

    def complete(self, system: str, user: str, *, timeout: float = 5.0) -> dict:
        self.calls += 1
        role = "?"
        for r in ("arbiter", "critic", "macro", "review", "reflect"):
            if f'"role": "{r}"' in user or f'"role":"{r}"' in user:
                role = r
                break
        self.seen.append((role, user))
        payload = {**self.default, **self.by_role.get(role, {})}
        return {"text": json.dumps(payload), "tokens_in": 100, "tokens_out": 20}


class TestCouncil(unittest.TestCase):
    """Hoi dong 2 vong + chu toa (01/10): quy tac quorum TAT DINH + tom tat Telegram."""

    def test_ca_hai_allow_thi_allow_du_arbiter_muon_veto(self):
        p = _RoleProvider({"macro": {"action": "ALLOW", "confidence": 0.6},
                           "critic": {"action": "ALLOW", "confidence": 0.5},
                           "arbiter": {"action": "VETO", "confidence": 0.9}})
        res = A.council_decision(_layer(p), {"symbol": "SOL/USDT:USDT", "direction": "SHORT"})
        self.assertEqual(res["action"], "ALLOW", "dong thuan ALLOW khong bi ghi de")
        self.assertEqual(res["consensus"], "unanimous_allow")
        self.assertEqual(p.calls, 3, "phai goi du 3 vai (macro/critic/arbiter)")

    def test_ca_hai_veto_thi_veto_du_arbiter_allow(self):
        p = _RoleProvider({"macro": {"action": "VETO", "confidence": 0.8},
                           "critic": {"action": "VETO", "confidence": 0.7},
                           "arbiter": {"action": "ALLOW", "confidence": 0.9}})
        res = A.council_decision(_layer(p), {"symbol": "BTC/USDT:USDT", "direction": "LONG"})
        self.assertEqual(res["action"], "VETO", "dong thuan VETO khong the bi ghi de")
        self.assertEqual(res["consensus"], "unanimous_veto")
        # (09/11, B-045) Quorum GIU NGUYEN, nhung confidence bi HA TRAN khi payload
        # khong co bang chung (n=0 < 20): do that `brier 0.341` = hoi dong qua tu tin.
        self.assertAlmostEqual(res["confidence"], A.CALIB_CAP, places=6)

    def test_co_bang_chung_du_thi_khong_ha_tran(self):
        """n >= 20 mau (lessons_hint) => confidence giu nguyen 0.8 (khong ha vo co)."""
        p = _RoleProvider({"macro": {"action": "VETO", "confidence": 0.8},
                           "critic": {"action": "VETO", "confidence": 0.7},
                           "arbiter": {"action": "ALLOW", "confidence": 0.9}})
        pay = {"symbol": "BTC/USDT:USDT", "direction": "LONG",
               "lessons_hint": ["A|B|UP|LONG n=40 avgR=-0.2 WR=40%"]}
        res = A.council_decision(_layer(p), pay)
        self.assertEqual(res["action"], "VETO")
        self.assertAlmostEqual(res["confidence"], 0.8, places=6)

    def test_chia_phieu_thi_chu_toa_quyet(self):
        p = _RoleProvider({"macro": {"action": "ALLOW", "confidence": 0.6},
                           "critic": {"action": "VETO", "confidence": 0.75},
                           "arbiter": {"action": "ALLOW", "confidence": 0.65}})
        res = A.council_decision(_layer(p), {"symbol": "XRP/USDT:USDT", "direction": "SHORT"})
        self.assertEqual(res["action"], "ALLOW", "chia phieu -> theo chu toa")
        self.assertEqual(res["consensus"], "split")
        p2 = _RoleProvider({"macro": {"action": "ALLOW", "confidence": 0.6},
                            "critic": {"action": "VETO", "confidence": 0.75},
                            "arbiter": {"action": "VETO", "confidence": 0.8}})
        res2 = A.council_decision(_layer(p2), {"symbol": "XRP/USDT:USDT", "direction": "SHORT"})
        self.assertEqual(res2["action"], "VETO")
        self.assertEqual(res2["consensus"], "split")

    def test_critic_nhan_duoc_y_kien_macro(self):
        """Vong 2: critic PHAI doc duoc y kien cua macro (peer)."""
        p = _RoleProvider({"macro": {"action": "VETO", "confidence": 0.9},
                           "critic": {"action": "ALLOW", "confidence": 0.4},
                           "arbiter": {"action": "ALLOW", "confidence": 0.4}})
        A.council_decision(_layer(p), {"symbol": "ADA/USDT:USDT", "direction": "LONG"})
        critic_msgs = [u for r, u in p.seen if r == "critic"]
        self.assertTrue(critic_msgs, "critic phai duoc goi")
        self.assertIn('"peer"', critic_msgs[0], "critic phai nhan y kien macro")
        arb_msgs = [u for r, u in p.seen if r == "arbiter"]
        self.assertIn('"council"', arb_msgs[0], "chu toa phai nhan ca 2 y kien")

    def test_provider_loi_thi_khong_crash(self):
        res = A.council_decision(_layer(_BoomProvider()),
                                 {"symbol": "SOL/USDT:USDT", "direction": "SHORT"})
        self.assertEqual(res["action"], "NO_OPINION")

    def test_quorum_khi_thieu_phieu(self):
        m = SimpleNamespace(action="NO_OPINION", confidence=0.0)
        c = SimpleNamespace(action="NO_OPINION", confidence=0.0)
        a = SimpleNamespace(action="VETO", confidence=0.8)
        act, conf, _why = A._final_from_council(m, c, a)
        self.assertEqual((act, conf), ("VETO", 0.8))
        self.assertEqual(A.consensus_of("NO_OPINION", "NO_OPINION", act, "VETO"),
                         "arbiter_only")

    def test_tom_tat_telegram_ngan_va_du_vai(self):
        p = _RoleProvider({"macro": {"action": "ALLOW", "confidence": 0.6,
                                     "reasons": ["tin trung tinh"]},
                           "critic": {"action": "VETO", "confidence": 0.8,
                                      "reasons": ["RSI qua ban"]},
                           "arbiter": {"action": "VETO", "confidence": 0.8,
                                       "reasons": ["uu tien von"]}})
        res = A.council_decision(_layer(p), {"symbol": "SOL/USDT:USDT", "direction": "SHORT"})
        txt = A.council_summary_text("SOL/USDT:USDT", "SHORT", res)
        self.assertIn("COUNCIL SOL SHORT", txt)
        for role in ("macro", "critic", "arbiter"):
            self.assertIn(role, txt)
        self.assertLessEqual(len(txt), 400)


class _FixedModelProvider:
    """Provider gia lap 1 model that CO THE "treo" (loi) de kiem tra bo qua phieu."""

    name = "fixed_model"

    def __init__(self, model: str, response: dict | None = None, boom: bool = False):
        self.model = model
        self.response = dict(response or {"action": "NO_OPINION", "confidence": 0.0})
        self.boom = boom
        self.calls = 0

    def complete(self, system: str, user: str, *, timeout: float = 5.0) -> dict:
        self.calls += 1
        if self.boom:
            raise RuntimeError("treo/loi mo phong")
        return {"text": json.dumps(self.response), "tokens_in": 50, "tokens_out": 10}


class TestMultiModelCouncil(unittest.TestCase):
    """Hoi dong NHIEU MODEL THAT song song: khong chon 1 model, chi loai phieu trang."""

    def _cfg_mm(self, tmp):
        return _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                    agent_journal_path=os.path.join(tmp, "journal.jsonl"))

    def _factory(self, responses: dict, hung: tuple = ()):
        def make(model: str):
            return _FixedModelProvider(model, response=responses.get(model),
                                       boom=model in hung)
        return make

    def test_chay_het_cac_model_va_bo_qua_model_treo(self):
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b", "model-c"]
        factory = self._factory({
            "model-a": {"action": "ALLOW", "confidence": 0.6},
            "model-b": {"action": "ALLOW", "confidence": 0.8},
        }, hung=("model-c",))
        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "BTC/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertEqual(res["action"], "ALLOW")
        self.assertEqual(res["abstained"], ["model-c"], "model treo phai bi loai, khong tinh phieu")
        self.assertEqual(set(res["votes"]), {"model-a", "model-b"})
        self.assertEqual(list(res["abstain_why"]), ["model-c"], "(B-111) chi model im lang moi co ly do")
        self.assertIn("treo/loi mo phong", res["abstain_why"]["model-c"])

    def test_model_bi_danh_sach_skip_hien_dien_trong_abstained(self):
        """(15/10) Model bi `QWEN_SKIP_MODELS` loai phai HIEN DIEN trong `abstained` kem ly do."""
        import unittest.mock as _mock
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_council_qwen="good,bad")
        factory = self._factory({"qwen/good": {"action": "ALLOW", "confidence": 0.7}})
        with _mock.patch.dict(os.environ, {"QWEN_SKIP_MODELS": "qwen/bad"}):
            res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                                        provider_factory=factory)
        self.assertEqual(set(res["votes"]), {"qwen/good"})
        self.assertIn("qwen/bad", res["abstained"])
        self.assertEqual(res["skipped"], {"qwen/bad": "QWEN_SKIP_MODELS"})

    def test_liet_ke_model_bi_skip(self):
        import unittest.mock as _mock
        cfg = _cfg(agent_council_qwen="qwen3.8-max,glm-5.3")
        with _mock.patch.dict(os.environ, {"QWEN_SKIP_MODELS": "qwen/glm-5.3"}):
            self.assertEqual(A._skipped_council_models(cfg),
                             [("qwen/glm-5.3", "QWEN_SKIP_MODELS")])

    def test_tier_lite_khong_tra_ve_model_bi_ignore(self):
        """(16/10) Tier `lite` KHONG duoc tra ve model nam trong `AGENT_COUNCIL_IGNORE`.

        Do that o LIVE: model pro/max/plus deu bi xep tier `hard`
        (ten chua pro/max/plus) => tier lite chi con model local (bi IGNORE) => `_tally`
        loc di => **0 phieu** ("hoi dong 1 model: 0A / 0V") => hoi dong im lang tren
        duong vao lenh.
        """
        cfg = _cfg(agent_council_models="mimo-v2.6-pro,qwen3.7-max",
                   agent_council_local="llama3.2-3b-local",
                   agent_local_base_url="http://127.0.0.1:11434/v1",
                   agent_council_ignore="local/llama3.2-3b-local")
        names = A._council_models_by_tier(cfg, "lite")
        self.assertIn("mimo-v2.6-pro", names)
        self.assertNotIn("local/llama3.2-3b-local", names)
        self.assertGreaterEqual(len(names), 2)

    def test_tier_lite_van_tra_du_model_khi_khong_co_ignore(self):
        cfg = _cfg(agent_council_models="mimo-v2.6-pro,qwen3.7-max")
        names = A._council_models_by_tier(cfg, "lite")
        self.assertEqual(set(names), {"mimo-v2.6-pro", "qwen3.7-max"})

    def test_khong_co_model_nao_duoc_chon_dai_dien_quorum_quyet_dinh(self):
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b", "model-c"]
        factory = self._factory({
            "model-a": {"action": "VETO", "confidence": 0.7},
            "model-b": {"action": "VETO", "confidence": 0.9},
            "model-c": {"action": "ALLOW", "confidence": 0.5},
        })
        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "ETH/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertEqual(res["action"], "VETO", "2 VETO > 1 ALLOW -> VETO (khong phai 1 model quyet)")
        self.assertEqual(len(res["votes"]), 3, "ca 3 model deu duoc hoi, khong ai bi bo qua khi tra loi")

    def test_hoa_phieu_thi_no_opinion_khong_chan_lenh(self):
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b"]
        factory = self._factory({
            "model-a": {"action": "VETO", "confidence": 0.7},
            "model-b": {"action": "ALLOW", "confidence": 0.7},
        })
        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "SOL/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertEqual(res["action"], "NO_OPINION")

    def test_tat_ca_model_treo_thi_no_opinion_khong_crash(self):
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b"]
        factory = self._factory({}, hung=("model-a", "model-b"))
        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "XRP/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertEqual(res["action"], "NO_OPINION")
        self.assertEqual(set(res["abstained"]), {"model-a", "model-b"})
        self.assertEqual(res["votes"], {})

    def test_van_de_de_khong_ton_them_ngan_sach(self):
        """Dong thuan ro rang, khong model nao treo -> KHONG escalate (giam nhe chi phi)."""
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b", "model-c"]
        factory = self._factory({
            "model-a": {"action": "ALLOW", "confidence": 0.6},
            "model-b": {"action": "ALLOW", "confidence": 0.7},
            "model-c": {"action": "ALLOW", "confidence": 0.8},
        })
        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "BTC/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertFalse(res["escalated"])
        self.assertEqual(res["action"], "ALLOW")

    def test_van_de_kho_tu_hoi_lai_model_treo_voi_ngan_sach_hard(self):
        """Vong 1 hoa phieu (1 ALLOW/1 VETO) + 1 model treo -> tu dong hoi lai model
        treo voi timeout/ngan sach 'hard'; neu lan nay model tra loi -> het hoa phieu."""
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b", "model-c"]
        attempts = {"model-c": 0}

        def factory(model: str):
            if model == "model-a":
                return _FixedModelProvider(model, response={"action": "ALLOW", "confidence": 0.6})
            if model == "model-b":
                return _FixedModelProvider(model, response={"action": "VETO", "confidence": 0.7})
            attempts["model-c"] += 1
            return _FixedModelProvider(model, response={"action": "ALLOW", "confidence": 0.5},
                                       boom=(attempts["model-c"] == 1))

        res = A.multi_model_council(self._cfg_mm(tmp), {"symbol": "XRP/USDT:USDT"},
                                    role="critic", models=models, provider_factory=factory)
        self.assertTrue(res["escalated"], "vong 1 hoa phieu -> phai tu hoi lai model treo")
        self.assertEqual(res["action"], "ALLOW", "model-c tra loi o lan hoi lai -> het hoa phieu")
        self.assertNotIn("model-c", res["abstained"])
        self.assertIn("ngan sach", res["why"])
        self.assertEqual(attempts["model-c"], 2, "model treo phai duoc hoi LAI, khong bi bo luon")

    def test_tat_adaptive_thi_khong_tu_hoi_lai(self):
        tmp = tempfile.mkdtemp()
        models = ["model-a", "model-b", "model-c"]
        cfg = self._cfg_mm(tmp)
        cfg.agent_budget_adaptive = False
        factory = self._factory({
            "model-a": {"action": "ALLOW", "confidence": 0.6},
            "model-b": {"action": "VETO", "confidence": 0.7},
        }, hung=("model-c",))
        res = A.multi_model_council(cfg, {"symbol": "XRP/USDT:USDT"}, role="critic",
                                    models=models, provider_factory=factory)
        self.assertFalse(res["escalated"])
        self.assertEqual(res["action"], "NO_OPINION")
        self.assertIn("model-c", res["abstained"])

    def test_agents_enabled_false_thi_khong_goi_model_nao(self):
        tmp = tempfile.mkdtemp()
        cfg = self._cfg_mm(tmp)
        cfg.agents_enabled = False
        called = []
        res = A.multi_model_council(cfg, {}, models=["model-a"],
                                    provider_factory=lambda m: called.append(m))
        self.assertEqual(res["action"], "NO_OPINION")
        self.assertEqual(called, [])

    def test_veto_decision_dung_hoi_dong_nhieu_model_khi_bat_co(self):
        tmp = tempfile.mkdtemp()
        cfg = self._cfg_mm(tmp)
        cfg.agents_council_multi_model = True
        cfg.agent_veto_min_conf = 0.5
        models = ["model-a", "model-b"]
        factory = self._factory({
            "model-a": {"action": "VETO", "confidence": 0.9},
            "model-b": {"action": "VETO", "confidence": 0.8},
        })
        import unittest.mock as _mock
        with _mock.patch.object(A, "_council_models", return_value=models), \
             _mock.patch.object(A, "CopilotCliProvider",
                                side_effect=lambda model=None, **kw: factory(model)):
            res = A.veto_decision(cfg, _layer(A.StubProvider(), tmp=tmp), {"symbol": "BTC/USDT:USDT"})
        self.assertTrue(res["block"], "2 VETO that -> chan lenh")
        self.assertEqual(res["decision"]["action"], "VETO")
        self.assertTrue(res["decision"].get("multi_model"))
        self.assertEqual(set(res["decision"]["votes"]), {"model-a", "model-b"})


class TestCouncilAuthority(unittest.TestCase):
    """Do bang chung RIENG cho hoi dong: status=COUNCIL tach khoi SETUP."""


    def _journal(self, d: str, status: str) -> str:
        jp = os.path.join(d, "j.jsonl")
        rows = []
        now = time.time()
        for i in range(12):
            rows.append({"ts": now - 3600 + i, "event": "AGENT", "role": "arbiter",
                         "status": status, "action": "VETO", "confidence": 0.8,
                         "symbol": "SOL/USDT:USDT", "direction": "SHORT"})
            rows.append({"ts": now - 1800 + i, "event": "CLOSE", "pair": "SOL/USDT:USDT",
                         "direction": "SHORT", "r": -1.0, "won": False})
            rows.append({"ts": now + i, "event": "AGENT", "role": "arbiter",
                         "status": status, "action": "ALLOW", "confidence": 0.6,
                         "symbol": "BTC/USDT:USDT", "direction": "LONG"})
            rows.append({"ts": now + 60 + i, "event": "CLOSE", "pair": "BTC/USDT:USDT",
                         "direction": "LONG", "r": 1.0, "won": True})
        with open(jp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        return jp

    def test_cohort_tach_theo_status(self):
        jp = self._journal(tempfile.mkdtemp(), "COUNCIL")
        council = A.agent_authority(jp, min_n=10, status="COUNCIL")
        setup = A.agent_authority(jp, min_n=10, status="SETUP")
        default = A.agent_authority(jp, min_n=10)          # mac dinh = SETUP
        self.assertEqual(council["veto_n"], 12)
        self.assertTrue(council["granted"], "VETO -1R vs ALLOW +1R -> du bang chung")
        self.assertEqual(setup["veto_n"], 0, "khong duoc lan sang cohort SETUP")
        self.assertEqual(default["status"], "SETUP", "mac dinh van la SETUP (tuong thich cu)")
        self.assertEqual(default["veto_n"], 0)


class TestSplitCmd(unittest.TestCase):
    """AGENT_COPILOT_BIN: duong dan Windows co khoang trang phai duoc cat dung.

    Thuc te 01/10: pythonw (do supervisor spawn) khong co `node` trong PATH ->
    "[WinError 2] The system cannot find the file specified" moi vong, agent luon
    NO_OPINION. Sua bang duong dan tuyet doi -> phai co nhay kep + cat dung.
    """

    def test_chuoi_thuong(self):
        self.assertEqual(A._split_cmd("node C:\\x\\npm-loader.js"),
                         ["node", "C:\\x\\npm-loader.js"])

    def test_duong_dan_co_khoang_trang(self):
        s = '"C:\\Program Files\\nodejs\\node.exe" C:\\Users\\u\\npm-loader.js'
        self.assertEqual(A._split_cmd(s),
                         ["C:\\Program Files\\nodejs\\node.exe",
                          "C:\\Users\\u\\npm-loader.js"])

    def test_rong_va_khoang_trang_thua(self):
        self.assertEqual(A._split_cmd(""), [])
        self.assertEqual(A._split_cmd("  a   b "), ["a", "b"])

    def test_provider_dung_dung_bin(self):
        p = A.CopilotCliProvider(bin_path='"C:\\Program Files\\nodejs\\node.exe" x.js')
        self.assertEqual(p.bin, "C:\\Program Files\\nodejs\\node.exe")
        self.assertEqual(p._base, ["C:\\Program Files\\nodejs\\node.exe", "x.js"])

    def test_resolve_exe_duong_dan_thi_giu_nguyen(self):
        self.assertEqual(A._resolve_exe(r"C:\x\node.exe"), r"C:\x\node.exe")
        self.assertEqual(A._resolve_exe(""), "")

    def test_resolve_exe_tim_qua_PATH(self):
        """pythonw (supervisor spawn) khong co node trong PATH -> phai tu resolve,
        neu khong moi lan goi agent deu WinError 2 -> NO_OPINION mai mai."""
        import os
        import tempfile
        d = tempfile.mkdtemp()
        exe = os.path.join(d, "fakenode.exe")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("x")
        old = os.environ.get("PATH", "")
        os.environ["PATH"] = d + os.pathsep + old
        try:
            # Windows: shutil.which tra ve 'fakenode.EXE' (chu hoa phan mo rong)
            self.assertEqual(os.path.normcase(A._resolve_exe("fakenode")),
                             os.path.normcase(exe))
            self.assertEqual(A._resolve_exe("khong-ton-tai-xyz"), "khong-ton-tai-xyz")
        finally:
            os.environ["PATH"] = old




class TestCopilotCliProvider(unittest.TestCase):
    """Phase 2 duong 'copilot_cli' — dung subscription Copilot, khong can API key."""

    def test_parse_output_va_prompt_duoc_truyen(self):
        r = _FakeRunner(out='{"response":"{\\"action\\":\\"VETO\\",\\"confidence\\":0.7}"}')
        p = A.CopilotCliProvider(model="gpt-5", runner=r)
        res = p.complete("SYS", "USER")
        self.assertIn("-p", r.calls[0]["cmd"])
        self.assertTrue(any("SYS" in str(x) and "USER" in str(x)
                            for x in r.calls[0]["cmd"]))
        self.assertEqual(A.parse_decision(res["text"])["action"], "VETO")
        self.assertIn("--model", r.calls[0]["cmd"])          # model duoc them

    def test_output_text_thuan_van_hoat_dong(self):
        r = _FakeRunner(out='{"action":"ALLOW","confidence":0.9}')
        p = A.CopilotCliProvider(runner=r)
        self.assertEqual(A.parse_decision(p.complete("s", "u")["text"])["action"],
                         "ALLOW")

    def test_shim_bao_loi_ro_khong_treo(self):
        """Truong hop may hien tai: chi co shim hoi 'Install ...? (y/N)'."""
        r = _FakeRunner(rc=1,
                        out="Cannot find GitHub Copilot CLI (https://docs.github.com/)")
        p = A.CopilotCliProvider(runner=r)
        with self.assertRaises(RuntimeError) as ctx:
            p.complete("s", "u")
        self.assertIn("npm install -g @github/copilot", str(ctx.exception))

    def test_rc_khac_0_va_stderr_bao_loi(self):
        r = _FakeRunner(rc=2, out="", err="not authenticated")
        p = A.CopilotCliProvider(runner=r)
        with self.assertRaises(RuntimeError):
            p.complete("s", "u")

    def test_loi_nay_duoc_fail_open_o_tang_layer(self):
        class _Cli:
            name = "copilot_cli"
            model = "gpt-5"

            def complete(self, system, user, *, timeout=20.0):
                raise RuntimeError("chua dang nhap")

        lyr = _layer(provider=_Cli(), agent_provider="copilot_cli")
        d = lyr.vote("critic", {"a": 1})
        self.assertEqual(d.action, "NO_OPINION")            # khong nem ra ngoai
        self.assertIn("loi provider", d.note)

    def test_args_tuy_chinh_chan_tool(self):
        r = _FakeRunner(out='{"action":"ALLOW"}')
        p = A.CopilotCliProvider(
            model="gpt-5", runner=r,
            args=["-p", "{prompt}", "--deny-tool", "write", "--model", "{model}"])
        p.complete("s", "u")
        cmd = " ".join(r.calls[0]["cmd"])
        self.assertIn("--deny-tool write", cmd)
        self.assertEqual(cmd.count("--model"), 1)            # khong them trung

class TestVscodeLmProvider(unittest.TestCase):
    """Phase 2 duong 'vscode_lm' — bridge localhost toi extension dung vscode.lm."""

    def test_post_toi_bridge_va_parse(self):
        import http.server
        import json as _json
        import threading

        seen: dict = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length", 0))
                seen.update(_json.loads(self.rfile.read(n) or b"{}"))
                seen["auth"] = self.headers.get("Authorization", "")
                body = _json.dumps(
                    {"text": '{"action":"VETO","confidence":0.8}'}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):  # im lang
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = "http://127.0.0.1:%d/complete" % srv.server_port
            p = A.VscodeLmProvider(url=url, token="tok", model="gpt-5")
            res = p.complete("SYS", "USER", timeout=3.0)
            self.assertEqual(A.parse_decision(res["text"])["action"], "VETO")
            self.assertEqual(seen.get("system"), "SYS")
            self.assertEqual(seen.get("prompt"), "USER")
            self.assertEqual(seen.get("auth"), "Bearer tok")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_bridge_tra_rong_thi_loi(self):
        p = A.VscodeLmProvider(http_fn=lambda url, payload, headers, timeout: {})
        with self.assertRaises(RuntimeError):
            p.complete("s", "u")


class TestProviderFactoryPhase2(unittest.TestCase):
    def test_copilot_cli_duoc_tao_tu_cfg(self):
        cfg = SimpleNamespace(agent_provider="copilot_cli", agent_model="gpt-5",
                              agent_copilot_bin="copilot",
                              agent_copilot_args="-p {prompt} --model {model}")
        p = A.build_provider(cfg)
        self.assertEqual(p.name, "copilot_cli")
        self.assertEqual(p.model, "gpt-5")

    def test_vscode_lm_duoc_tao_tu_cfg(self):
        cfg = SimpleNamespace(agent_provider="vscode_lm", agent_model="",
                              agent_vscode_lm_url="http://127.0.0.1:9/complete",
                              agent_vscode_lm_token="")
        p = A.build_provider(cfg)
        self.assertEqual(p.name, "vscode_lm")
        self.assertEqual(p.url, "http://127.0.0.1:9/complete")

    def test_openai_compatible_thieu_cau_hinh_thi_ve_stub(self):
        cfg = SimpleNamespace(agent_provider="openai_compatible", agent_model="")
        self.assertEqual(A.build_provider(cfg).name, "stub")

    def test_stub_khong_cham_mang(self):
        """StubProvider khong duoc goi requests/urlopen (test suite phai offline)."""
        src = inspect.getsource(A.StubProvider)
        self.assertNotIn("requests", src)
        self.assertNotIn("urlopen", src)

    def test_tai_lieu_noi_ro_copilot_khong_can_key(self):
        src = inspect.getsource(A)
        self.assertIn("khong can API key", src)
        self.assertIn("Copilot Requests", src)     # huong dan PAT v2 dung

class TestExtractTextJsonl(unittest.TestCase):
    """Copilot CLI co `--output-format json` = JSONL (moi dong 1 JSON)."""

    def test_jsonl_lay_dong_cuoi_co_van_ban(self):
        raw = ('{"type":"start"}\n'
               '{"type":"delta","text":"phan dau"}\n'
               '{"type":"message","text":"{\\"action\\":\\"VETO\\",\\"confidence\\":0.8}"}\n')
        out = A._extract_text(raw)
        self.assertEqual(A.parse_decision(out)["action"], "VETO")

    def test_jsonl_khong_co_van_ban_thi_rong(self):
        self.assertEqual(A._extract_text('{"type":"start"}\n{"type":"done"}\n'), "")

    def test_van_ban_nhieu_dong_giu_nguyen(self):
        raw = "dong 1\nkhong phai json\ndong 3"
        self.assertEqual(A._extract_text(raw), raw)

    def test_json_quyet_dinh_tra_nguyen_chuoi(self):
        raw = '{"action":"ALLOW","confidence":0.9}'
        self.assertEqual(A._extract_text(raw), raw)

    def test_json_rong_tra_empty(self):
        self.assertEqual(A._extract_text("{}"), "")

    def test_json_de_xuat_phase3_duoc_coi_la_van_ban(self):
        """JSON {"proposals":...} phai duoc tra ve (loi that: bi coi la rong)."""
        raw = ('{"proposals":[{"type":"none","target":"A_TREND_PULLBACK",'
               '"reason":"n=3 qua nho"}],"confidence":0.35}')
        self.assertEqual(A._extract_text(raw), raw)
        parsed = A.parse_proposals(A._extract_text(raw))
        self.assertEqual(parsed["parse"], "ok")
        self.assertEqual(parsed["proposals"][0]["type"], "none")

    def test_jsonl_co_de_xuat_lay_dong_cuoi(self):
        raw = ('{"type":"start"}\n'
               '{"proposals":[{"type":"block_strategy","target":"D_RANGE_REVERSAL"}]}\n')
        parsed = A.parse_proposals(A._extract_text(raw))
        self.assertEqual(parsed["proposals"][0]["target"], "D_RANGE_REVERSAL")


class TestEnableFlag(unittest.TestCase):
    """`agents.py --enable` phai xoa duoc circuit breaker (sau khi da login)."""

    def test_enable_xoa_disabled(self):
        tmp = tempfile.mkdtemp()
        st = os.path.join(tmp, "state.json")
        b = A.AgentBudget(st, max_errors=1)
        b.note(cost=0.0, ok=False, reason="chua dang nhap")
        b.note(cost=0.0, ok=False, reason="chua dang nhap")
        self.assertTrue(b.disabled())
        b2 = A.AgentBudget(st, max_errors=1)
        self.assertTrue(b2.disabled())          # state luu qua file
        b2.enable()
        self.assertEqual(b2.disabled(), "")
        self.assertEqual(A.AgentBudget(st, max_errors=1).disabled(), "")







class TestNhanProviderTheoTienTo(unittest.TestCase):
    """(14/10) Truoc day moi model khong phai provider-prefixed deu bi ghi la `copilot`
    (ke ca `qwen/`, `local/`) -> journal/bao cao nhom sai provider."""

    def test_nhan_dung_theo_tien_to(self):
        import turbo_demo as T
        cases = {"qwen/qwen3.7-plus": "qwen",
                 "local/llama3.2-3b-local": "local",
                 "muse/muse-spark-1.2": "muse",
                 "muse-cli/muse-spark-1.2": "muse_cli",
                 "antigravity/gemini-4-hydrogen-low": "antigravity",
                 "gemini/gemini-2.5-flash": "gemini", "qwencloud/qwen4-max": "qwencloud",
                 "claude-sonnet-5.5": "copilot"}
        for model, want in cases.items():
            self.assertEqual(T._provider_label(model), want, model)



class TestProviderLoiThanhToan(unittest.TestCase):
    """(18/10) Loi THANH TOAN/HET CREDIT phai chan DAI + bao nguoi van hanh.

    Do that o LIVE: gateway tra `402 Payment Required` cho moi model => hoi dong goi
    5 model moi vong roi tat ca abstain; `pause` 30 phut vo nghia vi loi thanh toan khong
    tu het (agent_state ghi provider bi pause sau loi thanh toan).
    """

    def _dec(self, note: str):
        return A.Decision(role="critic", agent="m", action="NO_OPINION", note=note)

    def test_nhan_dien_loi_thanh_toan(self):
        self.assertEqual(A._billing_error({"m1": self._dec("loi provider: 402 Client Error: "
                                                           "Payment Required")}, ["m1"]), "402")
        self.assertEqual(A._billing_error({"m1": self._dec("quota exceeded")}, ["m1"]),
                         "quota exceeded")
        self.assertEqual(A._billing_error({"m1": self._dec("treo/loi/het gio")}, ["m1"]), "")

    def test_chan_dai_khi_loi_thanh_toan(self):
        from types import SimpleNamespace
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_PAUSED_BEFORE.clear()
        try:
            cfg = SimpleNamespace(agent_provider_pause_sec=1800.0,
                                  agent_provider_billing_pause_sec=43200.0)
            decs = {"qwen/a": self._dec("402 Payment Required"),
                    "qwen/b": self._dec("402 Payment Required")}
            A._mark_provider_exhausted(decs, log=None, cfg=cfg)
            blk = A._PROVIDER_BLOCKED.get("qwen")
            self.assertTrue(str(blk).startswith("pause:"), "phai la pause co thoi han")
            until = float(str(blk).split(":", 1)[1])
            self.assertGreater(until - __import__("time").time(), 11 * 3600,
                               "loi thanh toan phai chan >= 11 gio (khong phai 30 phut)")
        finally:
            A._PROVIDER_BLOCKED.clear()
            A._PROVIDER_PAUSED_BEFORE.clear()

    def test_loi_thuong_van_pause_ngan(self):
        from types import SimpleNamespace
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_PAUSED_BEFORE.clear()
        try:
            cfg = SimpleNamespace(agent_provider_pause_sec=1800.0,
                                  agent_provider_billing_pause_sec=43200.0)
            decs = {"qwen/a": self._dec("treo/loi/het gio"),
                    "qwen/b": self._dec("treo/loi/het gio")}
            A._mark_provider_exhausted(decs, log=None, cfg=cfg)
            until = float(str(A._PROVIDER_BLOCKED["qwen"]).split(":", 1)[1])
            self.assertLess(until - __import__("time").time(), 3600,
                            "loi thuong chi pause ngan (mac dinh 30 phut)")
        finally:
            A._PROVIDER_BLOCKED.clear()
            A._PROVIDER_PAUSED_BEFORE.clear()


if __name__ == "__main__":
    unittest.main()



class TestTurboAgentWiring(unittest.TestCase):
    """Glue turbo_demo: vote agent phai CHAY NEN (khong lam cham vong lap trading)."""

    def setUp(self):
        import turbo_demo as T
        self.T = T

    def tearDown(self):
        self.T._AGENTS["layer"] = None

    def test_vote_khong_chan_vong_lap(self):
        import json as _json
        import tempfile as _tf
        import time as _time

        tmp = _tf.mkdtemp()
        jp = os.path.join(tmp, "journal.jsonl")

        class _SlowLayer:
            shadow = True

            def __init__(self):
                self.calls = 0

            def vote(self, role, payload):
                self.calls += 1
                _time.sleep(0.4)                      # gia lap CLI cham
                return A.Decision(role=role, agent=role + "_agent", action="VETO",
                                  confidence=0.5, reasons=["test"], shadow=True)

            def log_decision(self, dec, extra=None):
                with open(jp, "a", encoding="utf-8") as f:
                    f.write(_json.dumps({"event": "AGENT", **dec.to_dict(),
                                         **(extra or {})}) + "\n")
                return dec.to_dict()

        layer = _SlowLayer()
        self.T._AGENTS["layer"] = layer
        cfg = SimpleNamespace(agents_enabled=True, agents_shadow=True)

        t0 = _time.time()
        self.T.agent_vote_setup(cfg, "BTC/USDT:USDT", "LONG", 0.3, "B_BREAKOUT_RETEST",
                                {"rsi": 60.0},
                                SimpleNamespace(score=0.2, urgent_bearish=0), "UPTREND")
        elapsed = _time.time() - t0
        # 2 luot vote x 0.4s neu chay dong bo -> phai tra ve NGAY vi da chay nen
        self.assertLess(elapsed, 0.25, "agent_vote_setup phai tra ve NGAY")

        deadline = _time.time() + 3.0
        while _time.time() < deadline and self.T._AGENTS["pending"] > 0:
            _time.sleep(0.05)
        self.assertEqual(self.T._AGENTS["pending"], 0, "job nen phai chay xong")
        self.assertEqual(layer.calls, 2)               # macro + critic
        events = A.count_agent_events(jp)
        self.assertEqual(events.get("macro:VETO"), 1)
        self.assertEqual(events.get("critic:VETO"), 1)

    def test_phieu_dict_cua_hoi_dong_duoc_ghi_vao_journal(self):
        """(14/10) Loi THAT: `multi_model_council` tra `votes` dang DICT, `log_decision`
        goi `dec.to_dict()` -> AttributeError bi nuot im lang => phieu VETO/ALLOW khong
        bao gio vao journal (health tool mù, bang chung cap quyen veto khong tang).
        Test nay di DUNG duong turbo_demo voi layer THAT."""
        import json as _json
        import tempfile as _tf
        import time as _time
        from unittest import mock as _mock

        tmp = _tf.mkdtemp()
        jp = os.path.join(tmp, "journal.jsonl")
        layer = A.AgentLayer(_cfg(), provider=_FixedProvider('{"action":"ALLOW"}'),
                             journal=jp, state_path=os.path.join(tmp, "st.json"))
        self.T._AGENTS["layer"] = layer
        fake = {
            "votes": {"qwen/mimo-v2.6-pro": {
                "role": "critic", "agent": "qwen/mimo-v2.6-pro", "action": "VETO",
                "confidence": 0.8, "reasons": ["nguoc regime"], "risk_flags": [],
                "shadow": True, "cache_hit": False}},
            "abstained": ["qwen/minimax-m3"], "action": "VETO", "confidence": 0.8,
            "why": "test hoi dong", "escalated": False, "debated": False}
        cfg = _cfg(agents_council=True, agents_council_multi_model=True)
        with _mock.patch.object(self.T, "multi_model_council", lambda *a, **k: fake):
            self.T.agent_vote_setup(cfg, "ETH/USDT:USDT", "SHORT", 0.42, "NONE",
                                    {"rsi": 58.0},
                                    SimpleNamespace(score=0.1, urgent_bearish=0), "UPTREND")
            deadline = _time.time() + 3.0
            while _time.time() < deadline and self.T._AGENTS["pending"] > 0:
                _time.sleep(0.05)
        with open(jp, encoding="utf-8") as f:
            rows = [_json.loads(l) for l in f if l.strip()]
        votes = [r for r in rows if r.get("action") == "VETO" and not r.get("abstained")]
        self.assertTrue(votes, "phieu VETO cua hoi dong PHAI duoc ghi vao journal")
        self.assertEqual(votes[-1].get("model"), "qwen/mimo-v2.6-pro")
        self.assertEqual(votes[-1].get("provider"), "qwen", "nhan provider dung tien to")
        self.assertEqual(votes[-1].get("status"), "COUNCIL")
        # model treo van duoc ghi de co so lieu day du
        self.assertTrue([r for r in rows if r.get("abstained")])


    def test_hang_doi_day_thi_bo_khong_nghen(self):
        """pending vuot tran -> bo job (dropped), khong xep hang vo han."""
        self.T._AGENTS["layer"] = object()
        self.T._AGENTS["pending"] = self.T._AGENT_MAX_PENDING
        before = self.T._AGENTS["dropped"]
        ok = self.T._agent_submit(lambda: None)
        self.assertFalse(ok)
        self.assertEqual(self.T._AGENTS["dropped"], before + 1)
        self.T._AGENTS["pending"] = 0
        self.T._AGENTS["layer"] = None


class TestSubprocessRunnerEncoding(unittest.TestCase):
    """Runner phai doc duoc UTF-8 (Copilot CLI tra tieng Viet) tren Windows.

    Loi that 01/10/2026: subprocess text=True dung cp1252 -> UnicodeDecodeError
    lam hong 1 luot vote (review). Dung \\u escape de test khong phu thuoc
    encoding cua file nguon.
    """

    def test_doc_utf8_khong_loi(self):
        """CLI that ghi BYTES utf-8 ra stdout -> runner phai decode dung.

        Con ghi thang vao stdout.buffer (khong qua console cp1252) de test dung
        ban chat "CLI tra UTF-8", khong phu thuoc code page cua Windows.
        Dung chr() de file test khong phu thuoc encoding nguon.
        """
        import sys as _sys
        check = chr(0x2713)                        # dau check ✓
        text = "Ki" + chr(0x1ec3) + "m tra " + check
        tmp = tempfile.mkdtemp()
        fp = os.path.join(tmp, "utf8.txt")
        with open(fp, "w", encoding="utf-8") as f:
            f.write(text)
        rc, out, err = A._subprocess_runner(
            [_sys.executable, "-c",
             "import sys; d=open(sys.argv[1],'rb').read(); "
             "sys.stdout.buffer.write(d)", fp], 30)
        self.assertEqual(rc, 0, err)
        self.assertIn(check, out)              # doc dung UTF-8
        self.assertNotIn(chr(0xfffd), out)     # khong bi thay the
        self.assertEqual(err, "")


class TestPhase3Proposals(unittest.TestCase):
    """Phase 3: de xuat PHAI qua gate tat dinh; khong bao gio tu ap dung."""

    def _digest(self, a_avg=-0.12, a_n=30, blocked=("A_TREND_PULLBACK",)):
        return {"n": 100, "by_strategy": {
            "A_TREND_PULLBACK": {"n": a_n, "wr": 45.0, "avg_r": a_avg,
                                 "sum_r": a_avg * a_n},
            "B_BREAKOUT_RETEST": {"n": 20, "wr": 60.0, "avg_r": 0.12, "sum_r": 2.4}},
            "current_block": list(blocked)}

    def test_parse_proposals_json_va_rac(self):
        ok = A.parse_proposals('{"proposals":[{"type":"block_strategy",'
                               '"target":"c_liq_sweep_reclaim","reason":"x"}],'
                               '"confidence":0.7}')
        self.assertEqual(ok["parse"], "ok")
        self.assertEqual(ok["proposals"][0]["type"], "block_strategy")
        self.assertEqual(ok["proposals"][0]["target"], "C_LIQ_SWEEP_RECLAIM")
        bad = A.parse_proposals("khong phai json")
        self.assertEqual(bad["proposals"], [])
        self.assertEqual(bad["parse"], "fail")

    def test_gate_chap_nhan_khi_du_bang_chung(self):
        props = [{"type": "block_strategy", "target": "B_BREAKOUT_RETEST",
                  "reason": "x"}]
        out = A.validate_proposals(props, self._digest(blocked=()), min_n=20)
        self.assertEqual(out[0]["status"], "REJECTED")   # B dang duong -> khong am
        props2 = [{"type": "block_strategy", "target": "C_LIQ_SWEEP_RECLAIM"}]
        dig = {"n": 40, "by_strategy": {"C_LIQ_SWEEP_RECLAIM": {"n": 25,
                                                               "avg_r": -0.2}},
               "current_block": []}
        out2 = A.validate_proposals(props2, dig, min_n=20)
        self.assertEqual(out2[0]["status"], "ACCEPTED")

    def test_gate_tu_choi_khi_thieu_mau(self):
        props = [{"type": "block_strategy", "target": "A_TREND_PULLBACK"}]
        out = A.validate_proposals(props, self._digest(a_n=5, blocked=()), min_n=20)
        self.assertEqual(out[0]["status"], "REJECTED")
        self.assertIn("chua du mau", out[0]["why"])

    def test_gate_tu_choi_risk_size_sl_tp(self):
        for bad in ("giam risk_per_trade xuong 0.5%", "dat leverage 20",
                    "doi sl_atr_mult thanh 1.5"):
            props = [{"type": "block_strategy", "target": "A_TREND_PULLBACK",
                      "reason": bad}]
            out = A.validate_proposals(props, self._digest(blocked=()), min_n=1)
            self.assertEqual(out[0]["status"], "REJECTED", bad)
            self.assertIn("ngoai pham vi", out[0]["why"])

    def test_gate_tu_choi_type_la(self):
        props = [{"type": "set_leverage", "target": "A_TREND_PULLBACK", "reason": "x"}]
        out = A.validate_proposals(props, self._digest(), min_n=1)
        self.assertEqual(out[0]["status"], "REJECTED")
        self.assertIn("allowlist", out[0]["why"])

    def test_gate_unblock_can_avgR_duong(self):
        good = [{"type": "unblock_strategy", "target": "A_TREND_PULLBACK"}]
        self.assertEqual(A.validate_proposals(good, self._digest(a_avg=0.20),
                                              min_n=20)[0]["status"], "ACCEPTED")
        bad = [{"type": "unblock_strategy", "target": "A_TREND_PULLBACK"}]
        self.assertEqual(A.validate_proposals(bad, self._digest(a_avg=-0.30),
                                              min_n=20)[0]["status"], "REJECTED")

    def test_gate_tran_so_de_xuat(self):
        props = [{"type": "block_strategy", "target": "B_BREAKOUT_RETEST"},
                 {"type": "block_strategy", "target": "D_RANGE_REVERSAL"}]
        dig = {"n": 60, "by_strategy": {
            "B_BREAKOUT_RETEST": {"n": 30, "avg_r": -0.2},
            "D_RANGE_REVERSAL": {"n": 30, "avg_r": -0.2}}, "current_block": []}
        out = A.validate_proposals(props, dig, min_n=20, max_accept=1)
        self.assertEqual([p["status"] for p in out], ["ACCEPTED", "REJECTED"])
        self.assertIn("vuot tran", out[1]["why"])


    def test_stdin_dong_cli_khong_treo(self):
        """stdin=DEVNULL: lenh hoi input se nhan EOF thay vi treo."""
        import sys as _sys
        rc, out, err = A._subprocess_runner(
            [_sys.executable, "-c",
             "import sys; d=sys.stdin.read(); print('EOF_OK' if d=='' else d)"], 30)
        self.assertEqual(rc, 0)
        self.assertIn("EOF_OK", out)




    def test_apply_proposal_dry_run_khong_ghi(self):
        tmp = tempfile.mkdtemp()
        env = os.path.join(tmp, ".env")
        with open(env, "w", encoding="utf-8", newline="") as f:
            f.write("A=1\r\nSTRATEGY_BLOCK=A_TREND_PULLBACK\r\nB=2\r\n")
        before = open(env, "rb").read()
        res = A.apply_proposal({"type": "block_strategy",
                                "target": "D_RANGE_REVERSAL"},
                               env_path=env, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["after"], ["A_TREND_PULLBACK", "D_RANGE_REVERSAL"])
        self.assertEqual(open(env, "rb").read(), before)      # khong doi file

    def test_apply_proposal_ghi_that_giu_crlf_va_backup(self):
        tmp = tempfile.mkdtemp()
        env = os.path.join(tmp, ".env")
        with open(env, "w", encoding="utf-8", newline="") as f:
            f.write("A=1\r\nSTRATEGY_BLOCK=A_TREND_PULLBACK\r\nB=2\r\n")
        res = A.apply_proposal({"type": "unblock_strategy",
                                "target": "A_TREND_PULLBACK"}, env_path=env,
                               dry_run=False)
        self.assertTrue(res["ok"] and res["changed"])
        txt = open(env, "rb").read().decode("utf-8")
        self.assertIn("STRATEGY_BLOCK=\r\n", txt)             # giu nguyen CRLF
        self.assertTrue(res["backup"] and os.path.exists(res["backup"]))

    def test_apply_proposal_tu_choi_type_ngoai_pham_vi(self):
        tmp = tempfile.mkdtemp()
        env = os.path.join(tmp, ".env")
        with open(env, "w", encoding="utf-8") as f:
            f.write("STRATEGY_BLOCK=\n")
        res = A.apply_proposal({"type": "set_leverage",
                                "target": "A_TREND_PULLBACK"},
                               env_path=env, dry_run=False)
        self.assertFalse(res["ok"])
        self.assertIn("khong duoc phep", res["error"])

    def test_reflection_chi_ghi_file_khong_sua_env(self):
        """Chay reflection: ghi proposals file, KHONG dong den .env."""
        tmp = tempfile.mkdtemp()
        env = os.path.join(tmp, ".env")
        with open(env, "w", encoding="utf-8") as f:
            f.write("STRATEGY_BLOCK=\n")
        env_before = open(env, "rb").read()
        props_path = os.path.join(tmp, "proposals.jsonl")
        prov = _FixedProvider(
            '{"proposals":[{"type":"block_strategy","target":"C_LIQ_SWEEP_RECLAIM",'
            '"reason":"n=25 avgR=-0.20 am ro"}],"confidence":0.8}')
        cfg = _cfg(strategy_block=(), reflect_min_n=20)
        layer = A.AgentLayer(cfg, provider=prov,
                             journal=os.path.join(tmp, "j.jsonl"),
                             state_path=os.path.join(tmp, "s.json"))
        orig = A.build_digest
        A.build_digest = lambda *a, **k: {
            "n": 60, "current_block": [],
            "by_strategy": {"C_LIQ_SWEEP_RECLAIM": {"n": 25, "wr": 30.0,
                                                    "avg_r": -0.20}}}
        try:
            rep = A.run_reflection(cfg, layer=layer, proposals_path=props_path)
        finally:
            A.build_digest = orig
        self.assertEqual(len(rep["accepted"]), 1)
        self.assertTrue(os.path.exists(props_path))           # da ghi de xuat
        self.assertEqual(open(env, "rb").read(), env_before)   # .env KHONG sua
        recs = A.list_proposals(props_path, limit=1)
        self.assertEqual(recs[0]["accepted"][0]["target"], "C_LIQ_SWEEP_RECLAIM")





class TestPhase4Authority(unittest.TestCase):
    """Phase 4: quyen veto CHI duoc cap khi shadow chung minh VETO te hon ALLOW."""

    def _journal(self, tmp, n_veto=12, r_veto=-1.0, n_allow=12, r_allow=0.2):
        jp = os.path.join(tmp, "journal.jsonl")
        t0 = 1_700_000_000.0
        with open(jp, "w", encoding="utf-8") as f:
            for i in range(n_veto):
                f.write(json.dumps({"event": "AGENT", "status": "SETUP",
                                    "symbol": "BTC/USDT:USDT", "direction": "LONG",
                                    "action": "VETO", "role": "critic",
                                    "confidence": 0.8, "ts": t0 + i * 100}) + "\n")
                f.write(json.dumps({"event": "CLOSE", "pair": "BTC/USDT:USDT",
                                    "direction": "LONG", "r": r_veto,
                                    "won": r_veto > 0, "pnl": r_veto * 10,
                                    "ts": t0 + i * 100 + 50}) + "\n")
            for i in range(n_allow):
                f.write(json.dumps({"event": "AGENT", "status": "SETUP",
                                    "symbol": "ETH/USDT:USDT", "direction": "SHORT",
                                    "action": "ALLOW", "role": "critic",
                                    "confidence": 0.5, "ts": t0 + i * 100}) + "\n")
                f.write(json.dumps({"event": "CLOSE", "pair": "ETH/USDT:USDT",
                                    "direction": "SHORT", "r": r_allow, "won": True,
                                    "pnl": r_allow * 10, "ts": t0 + i * 100 + 50}) + "\n")
        return jp

    def test_cap_quyen_khi_veto_te_hon_ro(self):
        jp = self._journal(tempfile.mkdtemp())
        auth = A.agent_authority(jp, min_n=10, min_gap=0.15)
        self.assertTrue(auth["granted"], auth)
        self.assertEqual(auth["veto_n"], 12)
        self.assertAlmostEqual(auth["veto_avg_r"], -1.0, places=3)
        self.assertAlmostEqual(auth["allow_avg_r"], 0.2, places=3)

    def test_khong_cap_quyen_khi_gap_nho(self):
        jp = self._journal(tempfile.mkdtemp(), r_allow=-0.5)
        self.assertFalse(A.agent_authority(jp, min_n=10, min_gap=0.8)["granted"])

    def test_khong_cap_quyen_khi_thieu_mau(self):
        jp = self._journal(tempfile.mkdtemp(), n_veto=3)
        self.assertFalse(A.agent_authority(jp, min_n=10, min_gap=0.15)["granted"])

    def test_bo_qua_close_ngoai_horizon(self):
        tmp = tempfile.mkdtemp()
        jp = os.path.join(tmp, "journal.jsonl")
        t0 = 1_700_000_000.0
        with open(jp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"event": "AGENT", "status": "SETUP",
                                "symbol": "BTC/USDT:USDT", "direction": "LONG",
                                "action": "VETO", "ts": t0}) + "\n")
            f.write(json.dumps({"event": "CLOSE", "pair": "BTC/USDT:USDT",
                                "direction": "LONG", "r": -1.0, "won": False,
                                "ts": t0 + 72 * 3600}) + "\n")   # 72h > horizon 48h
        self.assertEqual(A.agent_authority(jp, min_n=1, min_gap=0.1)["veto_n"], 0)

    def test_khong_cap_quyen_khi_thieu_mau_ALLOW(self):
        """(08/10) n_allow=1 (du gap, du n_veto) VAN khong duoc cap quyen.

        Truoc day chi doi n_veto >= min_n nen 1 lenh ALLOW la du de "chung minh" ->
        cap quyen veto tren mau vo nghia. Kiem tra ca tham so moi co tac dung.
        """
        jp = self._journal(tempfile.mkdtemp(), n_veto=33, n_allow=1,
                           r_veto=0.075, r_allow=0.25)
        auth = A.agent_authority(jp, min_n=10, min_gap=0.15)
        self.assertFalse(auth["granted"], auth)
        self.assertEqual(auth["allow_n"], 1)
        self.assertEqual(auth["min_n_allow"], 10)
        self.assertIn("n_allow=1/10", auth["reason"])
        # ha nguong n_allow xuong 1 -> duoc cap quyen (chung minh tham so co tac dung)
        lax = A.agent_authority(jp, min_n=10, min_n_allow=1, min_gap=0.15)
        self.assertTrue(lax["granted"], lax)

    def test_journal_khong_ton_tai_khong_crash(self):
        auth = A.agent_authority(os.path.join(tempfile.mkdtemp(), "khong-co.jsonl"))


class TestPhase4Veto(unittest.TestCase):
    def test_veto_decision_chan_khi_conf_du(self):
        prov = _FixedProvider('{"action":"VETO","confidence":0.9,"reasons":["xau"]}')
        cfg = _cfg(agent_veto_min_conf=0.7)
        out = A.veto_decision(cfg, _layer(provider=prov), {"a": 1})
        self.assertTrue(out["block"])
        self.assertEqual(out["decision"]["action"], "VETO")

    def test_veto_decision_khong_chan_khi_conf_thap(self):
        prov = _FixedProvider('{"action":"VETO","confidence":0.4}')
        out = A.veto_decision(_cfg(agent_veto_min_conf=0.7), _layer(provider=prov),
                              {"a": 1})
        self.assertFalse(out["block"])

    def test_veto_decision_fail_open_khi_loi(self):
        out = A.veto_decision(_cfg(), _layer(provider=_BoomProvider()), {"a": 1})
        self.assertFalse(out["block"])          # loi -> KHONG chan lenh

    def test_turbo_agent_veto_tat_mac_dinh(self):
        import turbo_demo as T
        cfg = SimpleNamespace(agents_veto_enabled=False)
        out = T.agent_veto(cfg, "BTC/USDT:USDT", "LONG", 0.3, "B_BREAKOUT_RETEST",
                           {}, SimpleNamespace(score=0.0, urgent_bearish=0), "UPTREND")
        self.assertFalse(out["block"])
        self.assertIn("TAT", out["reason"])

    def test_turbo_agent_veto_chua_cap_quyen_thi_khong_chan(self):
        import turbo_demo as T
        T._AGENTS["layer"] = _layer(provider=_FixedProvider(
            '{"action":"VETO","confidence":0.99}'))
        T._AGENT_AUTH["ts"] = time.time()
        T._AGENT_AUTH["res"] = {"granted": False, "reason": "chua du bang chung"}
        try:
            cfg = SimpleNamespace(agents_veto_enabled=True, agents_enabled=True,
                                  agent_veto_min_conf=0.7)
            out = T.agent_veto(cfg, "BTC/USDT:USDT", "LONG", 0.3, "B_BREAKOUT_RETEST",
                               {}, SimpleNamespace(score=0.0, urgent_bearish=0),
                               "UPTREND")
            self.assertFalse(out["block"])
            self.assertIn("chua duoc cap quyen", out["reason"])
        finally:
            T._AGENTS["layer"] = None
            T._AGENT_AUTH["res"] = None

    def test_turbo_agent_veto_da_cap_quyen_thi_chan_va_ghi_journal(self):
        """Duong nguy hiem nhat: da cap quyen + agent VETO -> BO QUA lenh + ghi journal."""
        import turbo_demo as T
        tmp = tempfile.mkdtemp()
        jp = os.path.join(tmp, "j.jsonl")
        lyr = _layer(provider=_FixedProvider(
            '{"action":"VETO","confidence":0.99,"reasons":["tin vi mo xau"]}'))
        lyr.journal = jp
        T._AGENTS["layer"] = lyr
        T._AGENT_AUTH["ts"] = time.time()          # cache con hieu luc (TTL 3600s)
        T._AGENT_AUTH["res"] = {"granted": True, "reason": "du bang chung (test)"}
        try:
            cfg = SimpleNamespace(agents_veto_enabled=True, agents_enabled=True,
                                  agent_veto_min_conf=0.7, agent_cache_sec=0)
            out = T.agent_veto(cfg, "SOL/USDT:USDT", "LONG", 0.3, "B_BREAKOUT_RETEST",
                               {"rsi": 60.0},
                               SimpleNamespace(score=0.1, urgent_bearish=0), "UPTREND")
            self.assertTrue(out["block"])
            self.assertIn("tin vi mo xau", out["reason"])
            events = A.count_agent_events(jp)
            self.assertEqual(events.get("critic:VETO"), 1)
            rec = json.loads(open(jp, encoding="utf-8").read().strip())
            self.assertEqual(rec["status"], "VETO_ENFORCED")   # dau vet de do luong
        finally:
            T._AGENTS["layer"] = None
            T._AGENT_AUTH["res"] = None

    def test_auto_apply_tat_mac_dinh(self):
        self.assertEqual(A.main(["--auto-apply"]), 1)   # can AGENT_AUTO_APPLY=true
        self.assertFalse(bool(getattr(cfg_auto(), "agent_auto_apply", False)))


def cfg_auto():
    """Helper: doc .env hien tai (chi de kiem tra mac dinh AGENT_AUTO_APPLY)."""
    from config import Settings
    return Settings()


class TestTierDifficulty(unittest.TestCase):
    """(05/10) Do kho + tier motel: de -> lite, kho -> pro/max, nang tier khi chia re."""

    def setUp(self):
        import agents as A2
        self.A = A2
        self.A._PROVIDER_BLOCKED.clear()

    def tearDown(self):
        self.A._PROVIDER_BLOCKED.clear()

    def test_lite_flash(self):
        self.assertEqual(self.A.model_tier("qwen/qwen3-coder-flash"), "lite")
        self.assertEqual(self.A.model_tier("claude-haiku-4.5"), "lite")

    def test_hard_pro_max(self):
        self.assertEqual(self.A.model_tier("qwen/deepseek-v4-pro"), "hard")
        self.assertEqual(self.A.model_tier("qwen/qwen3.8-max"), "hard")
        self.assertEqual(self.A.model_tier("claude-sonnet-5.5"), "hard")

    def test_core_con_lai(self):
        self.assertEqual(self.A.model_tier("qwen/glm-5.3"), "core")

    def test_do_kho_de(self):
        s, _ = self.A.council_difficulty({"rsi": 55, "atr_pct": 0.01,
                                          "news_score": 0.1, "alpha": 0.2})
        self.assertLess(s, 0.34, "thong so la -> de")
        self.assertEqual(self.A._tier_for(s), "lite")

    def test_do_kho_cao(self):
        s, _ = self.A.council_difficulty({"rsi": 78, "atr_pct": 0.06,
                                          "news_score": -0.5, "urgent_bearish": 15})
        self.assertGreater(s, 0.66, "bien dong + tin xau + khan cap -> kho")
        self.assertEqual(self.A._tier_for(s), "hard")

    def test_muse_spark_hard(self):
        """muse-spark-* duoc xep hard vi la frontier model."""
        self.assertEqual(self.A.model_tier("muse/muse-spark-1.3"), "hard")
        self.assertEqual(self.A.model_tier("muse/muse-spark-1.3-contributor"), "hard")
        self.assertEqual(self.A.model_tier("muse-spark-1.2"), "hard")

    def test_muse_glimmer_core(self):
        self.assertEqual(self.A.model_tier("muse/muse-glimmer-30b"), "core")

    def test_is_muse_model(self):
        self.assertTrue(self.A._is_muse_model("muse/muse-spark-1.3"))
        self.assertTrue(self.A._is_muse_model("muse/muse-glimmer-30b"))
        self.assertFalse(self.A._is_muse_model("qwen/deepseek-v4-pro"))
        self.assertFalse(self.A._is_muse_model("claude-sonnet-5.5"))


class TestMuseProvider(unittest.TestCase):
    """(05/10) Muse: Meta Model API - OpenAI-compatible, MUSE_API_KEY."""

    def setUp(self):
        import agents as A2
        self.A = A2
        self.A._PROVIDER_BLOCKED.clear()

    def tearDown(self):
        self.A._PROVIDER_BLOCKED.clear()

    def test_muse_endpoint_default(self):
        self.assertIn("api.meta.ai", self.A.MUSE_ENDPOINT)

    def test_muse_prefix(self):
        self.assertEqual(self.A.MUSE_PREFIX, "muse/")

    def test_no_key_returns_empty_council(self):
        import os as _os
        from unittest.mock import patch
        with patch.dict(_os.environ, {"MUSE_API_KEY": ""}):
            models = self.A._muse_council_models(_FakeCfg(agent_council_muse="muse-spark-1.3"))
            self.assertEqual(models, [], "khong co key -> rong")

    def test_has_key_returns_prefixed_models(self):
        import os as _os
        from unittest.mock import patch
        with patch.dict(_os.environ, {"MUSE_API_KEY": "sk-test", "MUSE_SKIP_MODELS": ""}):
            models = self.A._muse_council_models(_FakeCfg(agent_council_muse="muse-spark-1.3,muse-spark-1.2"))
            self.assertEqual(models, ["muse/muse-spark-1.3", "muse/muse-spark-1.2"])

    def test_skip_models_respected(self):
        import os as _os
        from unittest.mock import patch
        with patch.dict(_os.environ, {"MUSE_API_KEY": "sk-test",
                                       "MUSE_SKIP_MODELS": "muse-spark-1.2"}):
            models = self.A._muse_council_models(_FakeCfg(agent_council_muse="muse-spark-1.3,muse-spark-1.2"))
            self.assertEqual(models, ["muse/muse-spark-1.3"])

    def test_settings_co_truong_muse(self):
        """(08/10) Regression: config.py PHAI co truong Muse, neu khong council that
        se khong bao gio co model muse (chi test FakeCfg moi chay)."""
        from config import Settings
        s = Settings()
        self.assertTrue(hasattr(s, "agent_council_muse"))
        self.assertTrue(hasattr(s, "agent_council_muse_until"))
        self.assertTrue(hasattr(s, "agent_council_qwen"))
        self.assertTrue(hasattr(s, "agent_council_qwencloud"))
        self.assertTrue(hasattr(s, "agent_qwencloud_api_key"))
        self.assertTrue(hasattr(s, "agent_retry_attempts"))
        self.assertTrue(hasattr(s, "agent_round_budget_usd"))
        self.assertTrue(hasattr(s, "agent_provider_pause_sec"))
        self.assertTrue(hasattr(s, "agent_council_fallbacks"))


class _FakeCfg:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class TestCouncilProviderFallback(unittest.TestCase):
    """(05/10) Hoi dong het quota 1 ben -> ben con lai tu lam 100%, khong treo."""

    def setUp(self):
        import agents as A2
        self.A = A2
        self.A._PROVIDER_BLOCKED.clear()

    def tearDown(self):
        self.A._PROVIDER_BLOCKED.clear()

    def _cfg(self, **kw):
        from config import Settings
        c = Settings()
        # (08/10) Pin muse/muse_cli/qwen/local = "" de cac test nay chi kiem tra Copilot vs
        # Copilot vs Muse (truoc day .env chua co cac provider nay nen khong can).
        object.__setattr__(c, "agent_council_muse", "")
        object.__setattr__(c, "agent_council_muse_cli", "")
        object.__setattr__(c, "agent_council_qwen", "")
        object.__setattr__(c, "agent_council_local", "")
        object.__setattr__(c, "agent_council_antigravity", "")
        object.__setattr__(c, "agent_council_antigravity_until", "")
        for k, v in kw.items():
            object.__setattr__(c, k, v)
        return c

    def test_ca_hai_deu_chan_van_khong_crash(self):
        cfg = self._cfg(agent_council_copilot_until="2999-01-01",
                        agent_council_muse_until="2999-01-01")
        models = self.A._council_models(cfg)
        self.assertTrue(models, "ca 2 chan van tra danh sach de khong crash")

    def test_session_block_khi_toan_bo_model_cung_provider_abstain(self):
        cfg = self._cfg(agent_council_models="m1,m2,m3")
        decs = {
            "m1": self.A.Decision(role="critic", agent="m1", action="NO_OPINION",
                                   provider="copilot_cli"),
            "m2": self.A.Decision(role="critic", agent="m2", action="NO_OPINION",
                                   provider="copilot_cli"),
            "m3": self.A.Decision(role="critic", agent="m3", action="NO_OPINION",
                                   provider="copilot_cli"),
        }
        self.A._mark_provider_exhausted(decs)
        self.assertIn("copilot", self.A._PROVIDER_BLOCKED,
                      "toan bo copilot abstain -> phai danh dau")

    def test_khong_block_khi_van_con_model_hoạt_dong(self):
        decs = {
            "m1": self.A.Decision(role="critic", agent="m1", action="NO_OPINION"),
            "m2": self.A.Decision(role="critic", agent="m2", action="VETO"),
        }
        self.A._mark_provider_exhausted(decs)
        self.assertNotIn("copilot", self.A._PROVIDER_BLOCKED)

    def test_khong_block_khi_chi_1_model(self):
        decs = {
            "m1": self.A.Decision(role="critic", agent="m1", action="NO_OPINION"),
        }
        self.A._mark_provider_exhausted(decs)
        self.assertNotIn("copilot", self.A._PROVIDER_BLOCKED,
                         "1 model abstain la false positive, khong block")



class TestRetryTransient(unittest.TestCase):
    """(08/10) Retry loi tam thoi 429/5xx/timeout truoc khi NO_OPINION."""

    class _FlakyProvider:
        name = "flaky"

        def __init__(self, fail_times=1, msg="HTTP 429 Too Many Requests", model="flaky-1"):
            self.fail_times = fail_times
            self.msg = msg
            self.model = model
            self.calls = 0

        def complete(self, system, user, *, timeout=5.0):
            self.calls += 1
            if self.calls <= self.fail_times:
                raise RuntimeError(self.msg)
            return {"text": '{"action":"ALLOW","confidence":0.7}',
                    "tokens_in": 10, "tokens_out": 5}

    def test_429_duoc_thu_lai_va_thanh_cong(self):
        p = self._FlakyProvider(fail_times=1)
        d = _layer(p, agent_retry_attempts=2).vote("critic", {"role": "critic", "alpha": 0.2})
        self.assertEqual(d.action, "ALLOW")
        self.assertEqual(p.calls, 2, "429 la loi tam thoi -> phai thu lai 1 lan")
        self.assertIn("retry x1", d.note)

    def test_het_lan_thu_lai_thi_no_opinion(self):
        p = self._FlakyProvider(fail_times=9, msg="HTTP 503 Service Unavailable")
        d = _layer(p, agent_retry_attempts=3).vote("critic", {"role": "critic", "alpha": 0.2})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(p.calls, 3, "toi da attempts lan tong cong")

    def test_401_khong_thu_lai_fail_ngay(self):
        p = self._FlakyProvider(fail_times=9, msg="401 invalid_api_key")
        d = _layer(p, agent_retry_attempts=3).vote("critic", {"role": "critic", "alpha": 0.2})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(p.calls, 1, "401 la loi vinh vien, khong duoc dot them cuoc goi")

    def test_phan_loai_loi_tam_thoi(self):
        self.assertTrue(A._is_transient_error(RuntimeError("HTTP 429 Too Many Requests")))
        self.assertTrue(A._is_transient_error(RuntimeError("timeout xay ra")))
        self.assertTrue(A._is_transient_error(RuntimeError("connection reset")))
        self.assertFalse(A._is_transient_error(RuntimeError("401 invalid_api_key")))
        self.assertFalse(A._is_transient_error(RuntimeError("400 bad request")))


class TestProviderPause(unittest.TestCase):
    """(08/10) Provider exhausted lan 1 -> PAUSE co thoi han; lan 2 -> block han."""

    def setUp(self):
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_PAUSED_BEFORE.clear()

    def tearDown(self):
        A._PROVIDER_BLOCKED.clear()
        A._PROVIDER_PAUSED_BEFORE.clear()

    def _decs(self):
        return {"m1": A.Decision(role="critic", agent="m1", action="NO_OPINION",
                                 provider="copilot_cli"),
                "m2": A.Decision(role="critic", agent="m2", action="NO_OPINION",
                                 provider="copilot_cli")}

    def test_lan_dau_pause_thay_vi_block_han(self):
        A._mark_provider_exhausted(self._decs(),
                                   cfg=SimpleNamespace(agent_provider_pause_sec=3600.0))
        self.assertNotEqual(A._PROVIDER_BLOCKED.get("copilot"), True)
        self.assertTrue(str(A._PROVIDER_BLOCKED.get("copilot")).startswith("pause:"))
        self.assertNotEqual(A._provider_blocked("copilot"), "", "dang pause -> van bi chan")

    def test_pause_het_han_tu_mo_lai(self):
        A._PROVIDER_BLOCKED["copilot"] = "pause:%f" % (time.time() - 5)
        self.assertEqual(A._provider_blocked("copilot"), "")
        self.assertNotIn("copilot", A._PROVIDER_BLOCKED)

    def test_lan_hai_trong_session_block_han(self):
        A._mark_provider_exhausted(self._decs(),
                                   cfg=SimpleNamespace(agent_provider_pause_sec=60.0))
        A._PROVIDER_BLOCKED["copilot"] = "pause:%f" % (time.time() - 5)  # da het han
        A._provider_blocked("copilot")
        A._mark_provider_exhausted(self._decs(),
                                   cfg=SimpleNamespace(agent_provider_pause_sec=60.0))
        self.assertIs(A._PROVIDER_BLOCKED["copilot"], True)

    def test_recovering_xoa_dau_pause(self):
        A._PROVIDER_PAUSED_BEFORE["copilot"] = True
        decs = {"m1": A.Decision(role="critic", agent="m1", action="ALLOW",
                                 provider="copilot_cli")}
        A._provider_recovering(decs)
        self.assertNotIn("copilot", A._PROVIDER_PAUSED_BEFORE)


class TestDedupAlias(unittest.TestCase):
    """(08/10) Dedup alias model - 2 ten cung 1 model that chi tinh 1 phieu."""

    def setUp(self):
        self._old = os.environ.get("AGENT_COUNCIL_ALIASES")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("AGENT_COUNCIL_ALIASES", None)
        else:
            os.environ["AGENT_COUNCIL_ALIASES"] = self._old

    def test_dedup_khong_phan_biet_hoa_thuong(self):
        self.assertEqual(A._dedup_models(["claude-sonnet-5.5", "Claude-Sonnet-5.5",
                                          "claude-sonnet-5"]),
                         ["claude-sonnet-5.5", "claude-sonnet-5"])

    def test_dedup_alias_env(self):
        os.environ["AGENT_COUNCIL_ALIASES"] = "muse-spark-1.3=muse/muse-spark-1.3"
        self.assertEqual(A._dedup_models(["muse-spark-1.3", "muse/muse-spark-1.3"]),
                         ["muse-spark-1.3"])

    def test_giu_thu_tu_xuat_hien(self):
        self.assertEqual(A._dedup_models(["b", "a", "b", "c", "a"]), ["b", "a", "c"])


class TestRoundBudget(unittest.TestCase):
    """(08/10) Tran chi phi theo vong council: cap USD > 0 -> chi hoi model re nhat."""

    def test_cap_nho_chi_hoi_subset(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_round_budget_usd=0.0001)
        models = ["gpt-4o-mini", "claude-3-5-sonnet"]  # mini re hon sonnet
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                                    models=models,
                                    provider_factory=lambda m: _FixedModelProvider(
                                        m, response={"action": "ALLOW", "confidence": 0.6}))
        self.assertTrue(res["round_budget"]["trimmed"])
        self.assertEqual(set(res["votes"]), {"gpt-4o-mini"})
        self.assertGreater(res["round_budget"]["cap_usd"], 0)

    def test_cap_0_thi_giu_nguyen_hanh_vi(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"))
        models = ["model-a", "model-b"]
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                                    models=models,
                                    provider_factory=lambda m: _FixedModelProvider(
                                        m, response={"action": "ALLOW", "confidence": 0.6}))
        self.assertFalse(res["round_budget"]["trimmed"])
        self.assertEqual(set(res["votes"]), {"model-a", "model-b"})


class TestFallbackChain(unittest.TestCase):
    """(08/10) Per-role fallback: model chinh abstain/loi -> model ke tiep cung provider."""

    def test_muse_spark_abstain_thi_glimmer_tra_loi(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_retry_attempts=1)
        def make(model):
            if model.endswith("muse-spark-1.3"):
                return _FixedModelProvider(model,
                                           response={"action": "NO_OPINION", "confidence": 0.0})
            return _FixedModelProvider(model, response={"action": "ALLOW", "confidence": 0.7})
        models = ["muse/muse-spark-1.3", "muse/muse-glimmer-30b"]
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                                    models=models, provider_factory=make)
        d = res["votes"]["muse/muse-spark-1.3"]
        self.assertEqual(d["action"], "ALLOW", "spark abstain -> glimmer tra loi")
        self.assertIn("fallback", d["note"])
        self.assertEqual(res["fallback_chains"]["muse/muse-spark-1.3"],
                         ["muse/muse-glimmer-30b"])

    def test_env_fallback_ghi_de(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"),
                   agent_council_fallbacks="qwen/a>qwen/c")
        models = ["qwen/a", "qwen/b", "qwen/c"]
        chains = A._fallback_chains(models, cfg)
        self.assertIn("qwen/c", chains["qwen/a"])
        self.assertIn("qwen/b", chains["qwen/a"], "chain tu dong van duoc gop")

    def test_model_khong_tien_to_khong_tu_dong_co_chain(self):
        chains = A._fallback_chains(["model-a", "model-b"])
        self.assertEqual(chains, {})


class TestQwenProvider(unittest.TestCase):
    """(08/10) Qwen Code CLI headless - provider thu 4 cua hoi dong (khong can API key)."""

    def test_qwen_prefix(self):
        self.assertEqual(A.QWEN_PREFIX, "qwen/")

    def test_build_cmd_co_model_flag(self):
        p = A.QwenCliProvider(model="qwen3-coder-plus", args=["-p", "{prompt}"])
        cmd = p._build_cmd("xin chao")
        # (08/10) bin co the resolve thanh duong dan qwen.cmd (npm) hoac exe -> kiem tra ten
        self.assertIn("qwen", os.path.basename(cmd[0]).lower())
        self.assertEqual(cmd[1], "-p")
        self.assertIn("xin chao", cmd)
        self.assertIn("--model", cmd)
        self.assertIn("qwen3-coder-plus", cmd)

    def test_complete_doi_runner(self):
        def runner(cmd, timeout, cwd=None, env=None):
            return 0, '{"action":"ALLOW","confidence":0.6}', ""
        p = A.QwenCliProvider(runner=runner)
        res = p.complete("sys", "user")
        self.assertIn("ALLOW", res["text"])
        self.assertGreater(res["tokens_in"], 0)

    def test_complete_rc_khac_0_va_khong_co_out_thi_loi(self):
        def runner(cmd, timeout, cwd=None, env=None):
            return 1, "", "loi cli"
        p = A.QwenCliProvider(runner=runner)
        with self.assertRaises(RuntimeError):
            p.complete("sys", "user")

    def test_qwen_council_models(self):
        import unittest.mock as _mock
        with _mock.patch.dict(os.environ, {"QWEN_SKIP_MODELS": ""}):
            models = A._qwen_council_models(_FakeCfg(agent_council_qwen="qwen3-coder-plus,qwen3-coder-flash"))
        self.assertEqual(models, ["qwen/qwen3-coder-plus", "qwen/qwen3-coder-flash"])

    def test_is_qwen_model(self):
        self.assertTrue(A._is_qwen_model("qwen/qwen3-coder-plus"))
        self.assertFalse(A._is_qwen_model("copilot/kimi-k3"))

    def test_tier_qwen(self):
        self.assertEqual(A.model_tier("qwen/qwen3-coder-plus"), "hard")   # 'plus'
        self.assertEqual(A.model_tier("qwen/qwen3-coder-flash"), "lite")  # 'flash'
        self.assertEqual(A.model_tier("qwen/qwen3-coder"), "core")

    def test_qwen_co_mat_trong_providers(self):
        self.assertIn("qwen_cli", A._PROVIDERS)

    def test_build_provider_qwen_cli(self):
        cfg = _cfg(agent_provider="qwen_cli", agent_model="qwen3-coder-plus",
                   agent_qwen_bin="qwen", agent_qwen_args="-p {prompt}")
        p = A.build_provider(cfg)
        self.assertEqual(p.name, "qwen_cli")
        self.assertEqual(p.model, "qwen3-coder-plus")


class TestMuseCliProvider(unittest.TestCase):
    """(08/10) Muse Code CLI headless (muse exec) - cach dung APP Muse trong hoi dong."""

    def test_prefix_muse_cli(self):
        self.assertEqual(A.MUSE_CLI_PREFIX, "muse-cli/")

    def test_strip_prefix_khi_tao_provider(self):
        p = A.MuseCliProvider(model="muse-cli/muse-spark-1.2")
        self.assertEqual(p.model, "muse-spark-1.2")

    def test_build_cmd_co_model_flag(self):
        p = A.MuseCliProvider(model="muse-spark-1.2",
                              args=["exec", "{prompt}", "--disable-approval"])
        cmd = p._build_cmd("xin chao")
        # (08/10) bin co the resolve thanh muse.CMD (shim) hoac exe -> kiem tra ten
        self.assertIn("muse", os.path.basename(cmd[0]).lower())
        self.assertEqual(cmd[1], "exec")
        self.assertIn("xin chao", cmd)
        self.assertIn("--model", cmd)
        self.assertIn("muse-spark-1.2", cmd)

    def test_complete_doi_runner(self):
        def runner(cmd, timeout, cwd=None, env=None):
            return 0, '{"action":"ALLOW","confidence":0.6}', ""
        p = A.MuseCliProvider(runner=runner)
        res = p.complete("sys", "user")
        self.assertIn("ALLOW", res["text"])

    def test_chua_dang_nhap_thi_loi_ro_rang(self):
        def runner(cmd, timeout, cwd=None, env=None):
            return 1, "", "missing meta credentials: run `muse login` or set META_API_KEY"
        p = A.MuseCliProvider(runner=runner)
        with self.assertRaises(RuntimeError) as ctx:
            p.complete("sys", "user")
        self.assertIn("muse login", str(ctx.exception))

    def test_muse_cli_council_models(self):
        import unittest.mock as _mock
        with _mock.patch.dict(os.environ, {"MUSE_CLI_SKIP_MODELS": ""}):
            models = A._muse_cli_council_models(_FakeCfg(agent_council_muse_cli="muse-spark-1.2"))
        self.assertEqual(models, ["muse-cli/muse-spark-1.2"])

    def test_is_muse_cli_model(self):
        self.assertTrue(A._is_muse_cli_model("muse-cli/muse-spark-1.2"))
        self.assertFalse(A._is_muse_cli_model("muse/muse-spark-1.2"))

    def test_muse_cli_co_mat_trong_providers(self):
        self.assertIn("muse_cli", A._PROVIDERS)

    def test_build_provider_muse_cli(self):
        cfg = _cfg(agent_provider="muse_cli", agent_model="muse-cli/muse-spark-1.2",
                   agent_muse_cli_bin="muse", agent_muse_cli_args="exec {prompt}")
        p = A.build_provider(cfg)
        self.assertEqual(p.name, "muse_cli")
        self.assertEqual(p.model, "muse-spark-1.2")

    def test_muse_rest_strip_prefix(self):
        """(08/10) Fix: MuseProvider REST phai goi API voi ten model KHONG tien to."""
        p = A.MuseProvider(model="muse/muse-spark-1.3", api_key="k")
        self.assertEqual(p.model, "muse-spark-1.3")


class TestJsonRepair(unittest.TestCase):
    """(08/10) JSON repair: model tra van ban -> hoi lai 1 lan voi chi dan cuc chat."""

    class _TextThenJson:
        name = "text_then_json"

        def __init__(self, model="tr-1"):
            self.model = model
            self.calls = 0

        def complete(self, system, user, *, timeout=5.0):
            self.calls += 1
            if self.calls == 1:
                return {"text": "Toi nghi nen ALLOW lenh nay vi RSI trung tinh.",
                        "tokens_in": 10, "tokens_out": 8}
            return {"text": '{"action":"ALLOW","confidence":0.6,'
                            '"reasons":["rsi trung tinh"],"risk_flags":[]}',
                    "tokens_in": 12, "tokens_out": 9}

    def test_repair_lan_hai_thanh_cong(self):
        p = self._TextThenJson()
        d = _layer(p, agent_json_repair=True).vote("critic",
                                                   {"role": "critic", "alpha": 0.2})
        self.assertEqual(d.action, "ALLOW")
        self.assertEqual(p.calls, 2, "phai hoi lai 1 lan voi chi dan JSON")
        self.assertIn("repair x1", d.note)

    def test_tat_repair_thi_chi_goi_1_lan(self):
        p = self._TextThenJson()
        d = _layer(p, agent_json_repair=False).vote("critic",
                                                    {"role": "critic", "alpha": 0.2})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(p.calls, 1)

    def test_repair_van_fail_thi_no_opinion(self):
        class _AlwaysText:
            name = "always_text"
            model = "at-1"

            def __init__(self):
                self.calls = 0

            def complete(self, system, user, *, timeout=5.0):
                self.calls += 1
                return {"text": "khong phai json", "tokens_in": 5, "tokens_out": 5}

        p = _AlwaysText()
        d = _layer(p, agent_json_repair=True).vote("critic", {"role": "critic"})
        self.assertEqual(d.action, "NO_OPINION")
        self.assertEqual(p.calls, 2)
        self.assertIn("repair x1", d.note)


class TestRoutingSingleUrgent(unittest.TestCase):
    """(08/10) Bang quyet dinh: viec de -> 1 model; tin khan -> model do tre thap."""

    def _factory(self, seen):
        def make(model):
            seen.append(model)
            return _FixedModelProvider(model,
                                       response={"action": "ALLOW", "confidence": 0.6})
        return make

    def test_viec_de_chi_hoi_1_model(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "s.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_council_single_below=1.0)
        seen = []
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT", "rsi": 55,
                                          "atr_pct": 0.01, "news_score": 0.1,
                                          "alpha": 0.3},
                                    role="critic", provider_factory=self._factory(seen))
        self.assertEqual(res["start_tier"], "single")
        self.assertEqual(len(seen), 1, "viec de -> chi hoi 1 model")
        self.assertEqual(len(res["votes"]), 1)

    def test_tin_khan_cap_dung_model_urgent(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "s.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_council_urgent="model-urgent-1,model-urgent-2",
                   agent_urgent_min=10)
        seen = []
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT", "rsi": 55,
                                          "urgent_bearish": 15},
                                    role="critic", provider_factory=self._factory(seen))
        self.assertEqual(res["start_tier"], "urgent")
        self.assertEqual(set(res["votes"]), {"model-urgent-1", "model-urgent-2"})

    def test_duoi_nguong_urgent_thi_khong_dung(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "s.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_council_urgent="model-urgent-1", agent_urgent_min=10)
        seen = []
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT", "rsi": 55,
                                          "urgent_bearish": 3},
                                    role="critic", provider_factory=self._factory(seen))
        self.assertNotEqual(res["start_tier"], "urgent")

    def test_mac_dinh_tat_thi_giu_hanh_vi_cu(self):
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "s.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"))
        seen = []
        res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT", "rsi": 55,
                                          "atr_pct": 0.01, "news_score": 0.1,
                                          "alpha": 0.3},
                                    role="critic", provider_factory=self._factory(seen))
        self.assertNotIn(res["start_tier"], ("single", "urgent"))
        self.assertGreater(len(seen), 1)


class TestLocalProvider(unittest.TestCase):
    """(08/10) Model LOCAL mien phi (kieu NPU: $0, private) qua OpenAICompatProvider san co."""

    def test_prefix_local(self):
        self.assertEqual(A.LOCAL_PREFIX, "local/")

    def test_is_local_model(self):
        self.assertTrue(A._is_local_model("local/llama3.2:3b"))
        self.assertFalse(A._is_local_model("qwen/llama3"))

    def test_can_base_url_moi_bat(self):
        cfg = _FakeCfg(agent_council_local="llama3.2:3b", agent_local_base_url="")
        self.assertEqual(A._local_council_models(cfg), [],
                         "khong co base_url -> tat (an toan)")
        cfg2 = _FakeCfg(agent_council_local="llama3.2:3b",
                        agent_local_base_url="http://127.0.0.1:11434/v1")
        self.assertEqual(A._local_council_models(cfg2), ["local/llama3.2:3b"])

    def test_skip_models(self):
        import unittest.mock as _mock
        with _mock.patch.dict(os.environ, {"LOCAL_SKIP_MODELS": "llama3.2:3b"}):
            cfg = _FakeCfg(agent_council_local="llama3.2:3b,phi3:mini",
                           agent_local_base_url="http://127.0.0.1:11434/v1")
            self.assertEqual(A._local_council_models(cfg), ["local/phi3:mini"])

    def test_dinh_tuyen_local_sang_openai_compat(self):
        import unittest.mock as _mock
        tmp = tempfile.mkdtemp()
        cfg = _cfg(agent_state_path=os.path.join(tmp, "s.json"),
                   agent_journal_path=os.path.join(tmp, "journal.jsonl"),
                   agent_local_base_url="http://127.0.0.1:11434/v1")
        made: dict = {}

        class _FakeCompat:
            name = "openai_compatible"

            def __init__(self, model="", api_key="", base_url="", json_mode=False):
                made["model"] = model
                made["base_url"] = base_url
                made["json_mode"] = json_mode
                self.model = model

            def complete(self, system, user, *, timeout=8.0):
                return {"text": '{"action":"ALLOW","confidence":0.5}',
                        "tokens_in": 1, "tokens_out": 1}

        with _mock.patch.object(A, "OpenAICompatProvider", _FakeCompat):
            res = A.multi_model_council(cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                                        models=["local/llama3.2:3b"])
        self.assertEqual(made["model"], "llama3.2:3b", "phai strip tien to local/")
        self.assertEqual(made["base_url"], "http://127.0.0.1:11434/v1")
        self.assertTrue(made["json_mode"],
                        "(15/10) model local phai bat rang buoc JSON: do duoc raw_text la "
                        "vi du JSON lap lai => phieu rong thong tin")
        self.assertEqual(set(res["votes"]), {"local/llama3.2:3b"})

    def test_timeout_rieng_cho_model_local(self):
        """(08/10) Local chay CPU ~10-30s/cau -> phai dung AGENT_LOCAL_TIMEOUT_SEC."""
        cfg = SimpleNamespace(agent_timeout_sec=6, agent_local_timeout_sec=180)
        self.assertEqual(A._timeout_for_model(cfg, "local/llama3.2:3b"), 180)
        self.assertEqual(A._timeout_for_model(cfg, "copilot/kimi-k3"), 6)

    def test_timeout_mac_dinh_khi_thieu_cau_hinh(self):
        cfg = SimpleNamespace()
        self.assertEqual(A._timeout_for_model(cfg, "local/x"), 180.0)
        self.assertEqual(A._timeout_for_model(cfg, "model-a"), 6.0)


class TestQwenCloudProviderRouting(unittest.TestCase):
    def test_chua_co_key_thi_tat_route(self):
        cfg = _FakeCfg(agent_council_qwencloud="qwen3.8-27b",
                       agent_qwencloud_base_url="https://region.example/v1",
                       agent_qwencloud_api_key="")
        self.assertEqual(A._qwencloud_council_models(cfg), [])

    def test_prefix_timeout_cost_va_json_mode(self):
        cfg = _FakeCfg(agent_timeout_sec=5, agent_qwencloud_timeout_sec=45)
        self.assertEqual(A._qwencloud_council_models(_FakeCfg(
            agent_council_qwencloud="qwen3.8-27b",
            agent_qwencloud_base_url="https://region.example/v1",
            agent_qwencloud_api_key="test-key")),
            ["qwencloud/qwen3.8-27b"])
        self.assertEqual(A._timeout_for_model(cfg, "qwencloud/qwen3.8-27b"), 45)
        self.assertEqual(A._output_token_cap(
            _FakeCfg(agent_qwencloud_max_tokens=512), "qwencloud/qwen3.8-27b"), 512)
        self.assertEqual(A.cost_usd("qwencloud/qwen3.8-27b", 1_000_000, 1_000_000), 3.5)
        groups = dict((tag, models) for models, tag in A._provider_groups({
            "qwencloud/qwen3.8-27b": object(), "copilot-model": object()}))
        self.assertEqual(groups["qwencloud"], ["qwencloud/qwen3.8-27b"])
        self.assertEqual(groups["copilot"], ["copilot-model"])
        provider = A.QwenCloudProvider(
            model="qwen3.8-27b", api_key="test-key",
            base_url="https://region.example/v1", max_tokens=512,
            reasoning_effort="medium")
        self.assertEqual(provider.name, "qwencloud")
        self.assertEqual(provider.model, "qwen3.8-27b")
        self.assertTrue(provider.json_mode)
        self.assertEqual(provider.max_tokens, 512)
        self.assertEqual(provider.extra_body, {"reasoning": {"effort": "medium"}})

    def test_council_factory_uses_dedicated_qwencloud_config(self):
        import unittest.mock as _mock
        tmp = tempfile.mkdtemp()
        cfg = _FakeCfg(
            agents_enabled=True, agents_shadow=True,
            agent_state_path=os.path.join(tmp, "state.json"),
            agent_journal_path=os.path.join(tmp, "journal.jsonl"),
            agent_council_fallbacks="", agent_timeout_sec=5,
            agent_qwencloud_timeout_sec=45, agent_qwencloud_max_tokens=512,
            agent_qwencloud_reasoning_effort="medium",
            agent_qwencloud_api_key="test-key",
            agent_qwencloud_base_url="https://region.example/v1")
        made = {}

        class _FakeQwenCloud:
            name = "qwencloud"

            def __init__(self, model, api_key, base_url, max_tokens, reasoning_effort):
                made.update(model=model, api_key=api_key, base_url=base_url,
                            max_tokens=max_tokens, reasoning_effort=reasoning_effort)
                self.model = model

            def complete(self, system, user, *, timeout=8.0):
                made["timeout"] = timeout
                return {"text": '{"action":"ALLOW","confidence":0.5}',
                        "tokens_in": 20, "tokens_out": 12}

        with _mock.patch.object(A, "QwenCloudProvider", _FakeQwenCloud):
            result = A.multi_model_council(
                cfg, {"symbol": "BTC/USDT:USDT"}, role="critic",
                models=["qwencloud/qwen3.8-27b"])

        self.assertIn("qwencloud/qwen3.8-27b", result["votes"])
        self.assertEqual(made["model"], "qwen3.8-27b")
        self.assertEqual(made["api_key"], "test-key")
        self.assertEqual(made["base_url"], "https://region.example/v1")
        self.assertEqual(made["max_tokens"], 512)
        self.assertEqual(made["reasoning_effort"], "medium")
        self.assertEqual(made["timeout"], 45)


class TestProviderAgentDon(unittest.TestCase):
    """(15/10) Tang agent DON (review/macro/reflect) phai doi duoc provider.

    Do that o LIVE: `.env` ghim `AGENT_PROVIDER=copilot_cli` + Copilot het quota thang
    (`AGENT_COUNCIL_COPILOT_UNTIL`) => review sau khi dong lenh chet 100% (7/7 ban ghi
    "loi provider: copilot CLI rc=1: You have exceeded your monthly quota") => khong rut
    duoc bai hoc nao tu lenh LIVE.
    """

    def test_provider_la_van_tra_stub(self):
        cfg = _cfg(agent_provider="khong_ton_tai", agent_model="x")
        self.assertEqual(type(A.build_provider(cfg)).__name__, "StubProvider")


class TestAntigravityCliProvider(unittest.TestCase):
    def test_complete_uses_sandbox_and_extracts_response(self):
        captured = {}
        response = '{"action":"ALLOW","confidence":0.5}'

        def runner(cmd, timeout, cwd=None, env=None):
            captured.update(cmd=cmd, timeout=timeout, cwd=cwd, env=env)
            return 0, json.dumps({"response": response}), ""

        provider = A.AntigravityCliProvider(
            model="antigravity/gemini-3.8-flash-medium",
            bin_path=r"C:\tools\agy.exe", runner=runner, cwd=r"C:\temp")
        result = provider.complete("system", "user", timeout=17)

        self.assertEqual(provider.model, "gemini-3.8-flash-medium")
        self.assertEqual(result["text"], response)
        self.assertEqual(captured["cwd"], r"C:\temp")
        self.assertIn("--sandbox", captured["cmd"])
        self.assertIn("--mode", captured["cmd"])
        self.assertIn("plan", captured["cmd"])
        self.assertIn("17s", captured["cmd"])

    def test_council_selects_antigravity_model(self):
        from unittest import mock

        cfg = SimpleNamespace(
            agent_council_models="auto", agent_council_models_candidates="",
                   agent_council_antigravity="gemini-3.8-flash-medium",
            agent_council_muse="", agent_council_muse_cli="", agent_council_qwen="",
            agent_council_local="")
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_SKIP_MODELS": ""}), \
             mock.patch.dict(A._PROVIDER_BLOCKED, {}, clear=True):
            models = A._council_models(cfg)

        self.assertIn("antigravity/gemini-3.8-flash-medium", models)
        self.assertEqual(A._timeout_for_model(SimpleNamespace(), models[-1]), 30.0)


class TestRunnerAnCuaSo(unittest.TestCase):
    """(05/10) Bot chay duoi pythonw -> moi lan goi CLI (node/copilot) phai chay NGAM.

    Khong co CREATE_NO_WINDOW: Windows tu mo 1 cua so console cho con -> nguoi dung
    thay "pop-up node" khong noi dung nhay len moi lan co vote hoi dong / review.
    """

    def test_windows_thi_phai_co_creationflags(self):
        from unittest import mock
        import subprocess
        fake_proc = mock.Mock(returncode=0, pid=1234)
        fake_proc.communicate.return_value = ("ok", "")
        with mock.patch.object(subprocess, "Popen", return_value=fake_proc) as m:
            A._subprocess_runner(["cmd"], 10)
        kw = m.call_args.kwargs
        if sys.platform == "win32":
            self.assertEqual(kw.get("creationflags"), subprocess.CREATE_NO_WINDOW,
                             "phai an cua so console cua CLI con")
        else:
            self.assertNotIn("creationflags", kw, "flag nay chi co tren Windows")




class TestBypassWrapperNpm(unittest.TestCase):
    """(06/11, B-040) Wrapper `.cmd` cua npm chuyen tiep tham so qua cmd.exe ⇒ DAU
    NHay KEP trong prompt bi pha. Do that: `copilot -p '...{"action":"VETO"}...'` tra
    `rc=255: 'VETO' is not recognized as an internal or external command` ⇒ MOI cuoc
    goi that bai ⇒ 5 loi lien tiep ⇒ cau dao TAT provider `copilot` ⇒ hoi dong mat
    1 giong (nguoi van hanh tuong "Copilot het quota").
    """

    @classmethod
    def setUpClass(cls):
        cls.A = A

    def _layout(self, name="copilot", pkg="@github/copilot"):
        d = tempfile.mkdtemp()
        npm = os.path.join(d, "npm")
        os.makedirs(npm)
        cmd = os.path.join(npm, name + ".cmd")
        with open(cmd, "w", encoding="utf-8") as f:
            f.write("@echo off\n")
        loader_dir = os.path.join(npm, "node_modules", *pkg.split("/"))
        os.makedirs(loader_dir)
        loader = os.path.join(loader_dir, "npm-loader.js")
        with open(loader, "w", encoding="utf-8") as f:
            f.write("// loader\n")
        return cmd, loader

    def test_wrapper_cmd_duoc_thay_bang_node_loader(self):
        cmd, loader = self._layout()
        out = self.A._npm_loader_cmd([cmd, "-p", "{prompt}"])
        self.assertEqual(out[0], self.A._resolve_exe("node"))
        self.assertEqual(out[1], loader)
        self.assertEqual(out[2:], ["-p", "{prompt}"], "tham so phai giu nguyen")

    def test_qwen_cung_duoc_bypass(self):
        cmd, loader = self._layout("qwen", "@qwen-code/qwen-code")
        out = self.A._npm_loader_cmd([cmd])
        self.assertEqual(out[1], loader)

    def test_khong_tim_thay_loader_thi_giu_nguyen(self):
        cmd = os.path.join(tempfile.mkdtemp(), "copilot.cmd")
        with open(cmd, "w", encoding="utf-8") as f:
            f.write("@echo off\n")
        self.assertEqual(self.A._npm_loader_cmd([cmd, "-p", "x"]), [cmd, "-p", "x"])

    def test_khong_phai_cmd_thi_giu_nguyen(self):
        self.assertEqual(self.A._npm_loader_cmd(["node", "x.js"]), ["node", "x.js"])
        self.assertEqual(self.A._npm_loader_cmd([]), [])

    def test_provider_copilot_dung_loader_khi_build_lenh(self):
        cmd, loader = self._layout()
        prov = self.A.CopilotCliProvider(bin_path=cmd)
        built = prov._build_cmd("noi dung prompt")
        self.assertEqual(built[0], self.A._resolve_exe("node"))
        self.assertEqual(built[1], loader)
        self.assertEqual(built[-1], "noi dung prompt")


class TestConfigurableGatesAndJournalIsolation(unittest.TestCase):
    """MIN_SCORE_100, LEARN_MIN_EDGE/refit_min_edge, and stub-rules journal isolation."""

    def test_config_min_score_100_and_learn_min_edge(self):
        from unittest import mock as _mock
        from config import Settings

        clean = {k: v for k, v in os.environ.items() if k not in ("MIN_SCORE_100", "LEARN_MIN_EDGE")}
        with _mock.patch.dict(os.environ, clean, clear=True):
            s_def = Settings()
            self.assertAlmostEqual(s_def.min_score_100, 60.0)
            self.assertAlmostEqual(s_def.learn_min_edge, -0.30)

        with _mock.patch.dict(os.environ, {"MIN_SCORE_100": "72.5", "LEARN_MIN_EDGE": "-0.12"}):
            s_env = Settings()
            self.assertAlmostEqual(s_env.min_score_100, 72.5)
            self.assertAlmostEqual(s_env.learn_min_edge, -0.12)

    def test_online_learner_refit_min_edge_requires_edge_calibrated(self):
        from learner import OnlineLearner

        with tempfile.TemporaryDirectory() as tmp:
            lp = os.path.join(tmp, "learner.json")
            self.assertIsNone(OnlineLearner(path=lp).refit_min_edge)

            with open(lp, "w", encoding="utf-8") as f:
                json.dump({"w": {}, "b": 0.0, "n": 10,
                           "refit": {"edge_calibrated": False, "min_edge": -0.15}}, f)
            self.assertIsNone(OnlineLearner(path=lp).refit_min_edge)

            with open(lp, "w", encoding="utf-8") as f:
                json.dump({"w": {}, "b": 0.0, "n": 10,
                           "refit": {"edge_calibrated": True, "min_edge": -0.18}}, f)
            lrn = OnlineLearner(path=lp)
            self.assertAlmostEqual(lrn.refit_min_edge, -0.18)
            lrn.update({"tech": 0.5}, "LONG", True)
            self.assertAlmostEqual(OnlineLearner(path=lp).refit_min_edge, -0.18)

            with open(lp, "w", encoding="utf-8") as f:
                json.dump({"w": {}, "b": 0.0, "n": 10,
                           "refit": {"edge_calibrated": True, "min_edge": None}}, f)
            self.assertIsNone(OnlineLearner(path=lp).refit_min_edge)

    def test_effective_learn_min_edge_precedence(self):
        from unittest import mock as _mock
        import turbo_demo as TD

        cfg = SimpleNamespace(learn_min_edge=-0.30)
        lrn_cal = SimpleNamespace(refit_min_edge=-0.18)
        lrn_none = SimpleNamespace(refit_min_edge=None)

        clean = {k: v for k, v in os.environ.items() if k != "LEARN_MIN_EDGE"}
        with _mock.patch.dict(os.environ, clean, clear=True):
            self.assertAlmostEqual(TD._effective_learn_min_edge(cfg, lrn_cal), -0.18)
            self.assertAlmostEqual(TD._effective_learn_min_edge(cfg, lrn_none), -0.30)
            self.assertAlmostEqual(
                TD._effective_learn_min_edge(SimpleNamespace(learn_min_edge=-0.22), lrn_none), -0.22
            )

        with _mock.patch.dict(os.environ, {"LEARN_MIN_EDGE": "-0.05"}):
            self.assertAlmostEqual(TD._effective_learn_min_edge(cfg, lrn_cal), -0.05)

    def test_turbo_round_min_score_100_and_learn_min_edge_gates(self):
        import contextlib
        from unittest import mock as _mock
        import numpy as np
        import turbo_demo as TD
        from config import Settings

        sym = "AAA/USDT:USDT"
        btc = "BTC/USDT:USDT"
        n = 60
        ts = np.arange(n, dtype=float) * 900_000.0
        kl = {
            "ts": ts,
            "open": np.full(n, 100.0),
            "high": np.full(n, 101.0),
            "low": np.full(n, 99.0),
            "close": np.full(n, 100.5),
            "volume": np.full(n, 1000.0),
        }

        def _run_one(*, min_score_100: float, learn_edge_val: float,
                     refit_min_edge, env_learn_min_edge: str | None = None,
                     score100_total: float = 55.0):
            cfg = Settings()
            for k, v in dict(
                dry_run=False, symbols=(sym,), extra_symbols=(), balance_usdt=1000.0,
                max_positions=4, timeframe="15m", max_total_risk_pct=5.0,
                risk_per_trade_pct=0.4, sl_atr_mult=6.0, tp_atr_mult=12.0, ohlcv_limit=60,
                max_atr_pct=0.05, scan_batch=0, scan_warmup_sec=0,
                trend_quality_gate=False, chase_gate=False, strategy_gate=False,
                econ_event_gate=False, lessons_enforce=False, max_fee_ratio=0.0,
                adopt_external_positions=False, min_alpha_score=0.05, min_notional_usdt=1.0,
                signal_candles="real", signal_max_dev_pct=1.0, entry_scorecard="off",
                min_score_100=min_score_100, learn_min_edge=-0.30,
                entries_pause_path=os.path.join(tempfile.mkdtemp(), "none.json"),
                managed_state_path=os.path.join(tempfile.mkdtemp(), "managed_state.json"),
            ).items():
                object.__setattr__(cfg, k, v)
            ex = SimpleNamespace(
                testnet=True, last_error="", fetch_positions=lambda *a: [],
                signal_klines=lambda s: kl, klines_cached=lambda: {sym: kl, btc: kl},
                _client=SimpleNamespace(fetch_balance=lambda: {
                    "info": {"totalWalletBalance": 1000, "totalInitialMargin": 0}}),
                fetch_balance_usdt=lambda: 1000.0, quantize_qty=lambda s, q: round(q, 6),
                set_leverage=lambda *a: None, set_margin_mode=lambda *a: True,
                position_qty=lambda *a, **k: 0.0, foreign_activity=lambda s: "",
                stop_tp_orders=lambda *a, **k: {}, last_price=lambda s: 100.5,
                market_entry=lambda s, d, q: {"id": "1"},
            )
            from trade_mgmt import new_trade
            bot = SimpleNamespace(
                cfg=cfg, exchange=ex, balance=1000.0, equity=1000.0, managed={},
                portfolio=SimpleNamespace(positions={}),
                sentiment=SimpleNamespace(get=lambda *_a: SimpleNamespace(
                    score=0.0, urgent_bearish=0, headlines=[], n_articles=0, ts=None)),
            )
            bot._managed_for = lambda s, p: bot.managed.setdefault(
                s, new_trade(s, p.direction, p.entry, p.qty, p.sl, p.tp)
            )
            patches = {
                "heartbeat": lambda *a: None,
                "tg": lambda *a, **k: None,
                "log_trade": lambda **k: None,
                "technical_score": lambda *a: {
                    "score": 0.1, "rsi": 50.0, "ema50": 101.0, "ema200": 100.0,
                    "macd_hist": 0.1, "atr": 0.5, "atr_pct": 0.005, "close": 100.5,
                    "vol_ratio": 1.0, "vol_confirm": False, "pattern_bias": 0.0,
                    "near_sr": None, "bb_pctb": 0.5, "above_vwap": True, "sweep_bias": 0.0,
                },
                "composite_alpha": lambda *a: 0.10,
                "active_symbols": lambda c: (sym,),
                "fetch_oi_funding": lambda s: {"oi": 0.0, "oi_chg_24h": 0.0, "funding": 0.0, "ls_ratio": 0.0},
                "fetch_liquidations": lambda s: {"dominance": 0.0},
                "_DERIV_CACHE": {}, "_LIQ_CACHE": {},
                "signal_score_100": lambda *a, **k: {
                    "total": score100_total,
                    "grade": "B" if score100_total >= 60 else "NO",
                    "parts": {},
                },
                "agent_veto": lambda *a, **k: {"block": False},
                "agent_vote_setup": lambda *a, **k: None,
                "_last_close": {}, "_pending_feats": {},
                "_btc_cache": {"ts": 0.0, "df": None},
                "_learner": SimpleNamespace(
                    edge=lambda *a: learn_edge_val,
                    refit_min_edge=refit_min_edge,
                ),
            }
            env_dict = {k: v for k, v in os.environ.items() if k != "LEARN_MIN_EDGE"}
            if env_learn_min_edge is not None:
                env_dict["LEARN_MIN_EDGE"] = env_learn_min_edge
            with contextlib.ExitStack() as st:
                st.enter_context(_mock.patch.dict(os.environ, env_dict, clear=True))
                for k, v in patches.items():
                    st.enter_context(_mock.patch.object(TD, k, v))
                st.enter_context(_mock.patch.object(TD.entries_gate, "in_cooldown", lambda *a: (False, "")))
                res = TD.turbo_round(bot)
            return {r["symbol"]: r for r in res}[sym]

        # MIN_SCORE_100 gate: 55 < 60 -> NO_TRADE; 55 >= 50 -> passes
        self.assertEqual(
            _run_one(min_score_100=60.0, learn_edge_val=0.2, refit_min_edge=None)["status"],
            "NO_TRADE",
        )
        self.assertEqual(
            _run_one(min_score_100=50.0, learn_edge_val=0.2, refit_min_edge=None)["status"],
            "OPENED",
        )
        # LEARN_MIN_EDGE: refit_min_edge=-0.15 blocks -0.20; env override -0.25 allows -0.20
        self.assertEqual(
            _run_one(min_score_100=50.0, learn_edge_val=-0.20, refit_min_edge=-0.15)["status"],
            "BLOCKED_LEARN",
        )
        self.assertEqual(
            _run_one(min_score_100=50.0, learn_edge_val=-0.20, refit_min_edge=-0.15,
                     env_learn_min_edge="-0.25")["status"],
            "OPENED",
        )

    def test_multi_model_council_and_agent_layer_do_not_leak_to_default_journal(self):
        prod_journal = Path(A.JOURNAL_PATH)
        before_stat = (prod_journal.stat().st_size, prod_journal.stat().st_mtime_ns) if prod_journal.exists() else None
        with tempfile.TemporaryDirectory() as tmp:
            jp = os.path.join(tmp, "journal.jsonl")
            cfg = _cfg(agent_state_path=os.path.join(tmp, "state.json"), agent_journal_path=jp)
            A.multi_model_council(
                cfg,
                {"symbol": "BTC/USDT:USDT"},
                role="critic",
                models=["m1", "m2"],
                provider_factory=lambda m: _FixedModelProvider(m, response={"action": "ALLOW", "confidence": 0.6}),
            )
            lyr = A.AgentLayer(cfg, provider=A.StubProvider(), journal=jp,
                               state_path=os.path.join(tmp, "layer_state.json"))
            dec = lyr.vote("critic", {"symbol": "BTC/USDT:USDT", "direction": "LONG"})
            lyr.log_decision(dec, extra={"status": "COUNCIL"})
            self.assertTrue(os.path.isfile(jp))
        after_stat = (prod_journal.stat().st_size, prod_journal.stat().st_mtime_ns) if prod_journal.exists() else None
        self.assertEqual(after_stat, before_stat)


class TestDateTriggeredCouncilHooks2027(unittest.TestCase):
    """01/01/2027 self-activating hooks: local enable_at, role switch, antigravity isolation."""

    def test_local_enable_at_pre_and_post_2027(self):
        from datetime import datetime, timezone
        from unittest import mock
        cfg = _cfg(agent_council_local="llama3.2:3b",
                   agent_council_local_enable_at="2027-01-01",
                   agent_local_base_url="http://127.0.0.1:11434/v1")
        with mock.patch.dict(A._PROVIDER_BLOCKED, {}, clear=True):
            pre = A._provider_blocked("local", cfg, now_utc=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc))
            post = A._provider_blocked("local", cfg, now_utc=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc))
        self.assertIn("2027-01-01", pre)
        self.assertEqual(post, "")

    def test_role_switch_at_macro_to_local_and_fail_open_offline(self):
        from datetime import datetime, timezone
        from unittest import mock
        import urllib.error
        cfg = _cfg(
            agents_enabled=True,
            agent_provider="stub",
            agent_model="stub-rules",
            agent_role_switch_at="2027-01-01",
            agent_role_macro_provider_after="local",
            agent_role_macro_model_after="llama3.2:3b",
            agent_role_macro_base_url_after="http://127.0.0.1:11434/v1",
        )
        r_pre = A._effective_role_route(cfg, "macro", now_utc=datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc))
        self.assertEqual(r_pre, ("", "", "", False))
        r_post = A._effective_role_route(cfg, "macro", now_utc=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(r_post, ("local", "llama3.2:3b", "http://127.0.0.1:11434/v1", True))

        with tempfile.TemporaryDirectory() as tmp:
            class _FakeDT(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime(2027, 1, 1, 0, 5, tzinfo=timezone.utc)

            with mock.patch.object(A, "datetime", _FakeDT), \
                 mock.patch.dict(A._PROVIDER_BLOCKED, {}, clear=True):
                layer = A.AgentLayer(
                    cfg,
                    provider=A.StubProvider(),
                    journal=os.path.join(tmp, "j.jsonl"),
                    state_path=os.path.join(tmp, "s.json"),
                )
                prov, model, _to = layer._provider_for_role("macro")
                self.assertEqual(prov.name, "local")
                self.assertEqual(model, "llama3.2:3b")
                self.assertEqual(prov.base_url, "http://127.0.0.1:11434/v1")
                with mock.patch.object(prov, "complete", side_effect=urllib.error.URLError("connection refused")):
                    dec = layer.vote("macro", {"symbol": "BTC/USDT:USDT", "direction": "LONG"})
                self.assertEqual(dec.action, "NO_OPINION")
                self.assertIn("loi provider", dec.note)

    def test_provider_groups_antigravity_isolation_by_copilot_until(self):
        from datetime import datetime, timezone
        from unittest import mock
        cfg = _cfg(agent_council_copilot_until="2027-01-01")
        decs = {"antigravity/gemini-4-hydrogen-low": object(), "gpt-6.1-terra": object()}

        class _PreDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)

        class _PostDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)

        with mock.patch.dict(A._PROVIDER_BLOCKED, {}, clear=True):
            with mock.patch.object(A, "datetime", _PreDT):
                g_pre = dict((tag, ms) for ms, tag in A._provider_groups(decs, cfg=cfg))
                self.assertNotIn("antigravity", g_pre)
                self.assertEqual(g_pre["copilot"], ["antigravity/gemini-4-hydrogen-low", "gpt-6.1-terra"])
            with mock.patch.object(A, "datetime", _PostDT):
                g_post = dict((tag, ms) for ms, tag in A._provider_groups(decs, cfg=cfg))
                self.assertEqual(g_post["antigravity"], ["antigravity/gemini-4-hydrogen-low"])
                self.assertEqual(g_post["copilot"], ["gpt-6.1-terra"])


