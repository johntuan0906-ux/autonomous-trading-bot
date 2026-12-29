"""B-089 (23/12): cap dang co NGUON KHAC giao dich ⇒ bot de yen va vao cap khac."""
from __future__ import annotations

import contextlib
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import pandas as pd

import turbo_demo as TD
from config import Settings
from exchange import BinanceFutures

A, B = "AAA/USDT:USDT", "BBB/USDT:USDT"


def _ex(positions=(), orders=(), algos=(), boom=None):
    ex = BinanceFutures.__new__(BinanceFutures)
    ex.dry_run, ex.last_error = False, ""

    def _ret(name, rows):
        def fn(*_a, **_k):
            if boom == name:
                raise RuntimeError("-1001 mang loi")
            return list(rows)
        return fn
    ex._client = SimpleNamespace(fetch_positions=_ret("pos", positions),
                                 fetch_open_orders=_ret("ord", orders),
                                 fapiPrivateGetOpenAlgoOrders=_ret("algo", algos))
    return ex


class TestForeignActivity(unittest.TestCase):
    def test_cap_trong(self):
        self.assertEqual(_ex(positions=[{"symbol": A, "contracts": 0}]).foreign_activity(A), "")

    def test_vi_the_cua_nguon_khac(self):
        self.assertIn("vi the", _ex(positions=[{"symbol": A, "contracts": 0.01}]).foreign_activity(A))

    def test_vi_the_cap_khac_khong_lien_quan(self):
        self.assertEqual(_ex(positions=[{"symbol": B, "contracts": 5}]).foreign_activity(A), "")

    def test_lenh_cho_cua_nguon_khac(self):
        self.assertIn("lenh cho", _ex(orders=[{"clientOrderId": "aos_abc"}]).foreign_activity(A))
        self.assertIn("lenh cho", _ex(orders=[{"clientOrderId": None}]).foreign_activity(A))
        self.assertIn("lenh cho", _ex(algos=[{"algoStatus": "NEW", "symbol": "AAAUSDT",
                                              "clientAlgoId": "x1"}]).foreign_activity(A))

    def test_lenh_cua_bot_thi_khong_tinh(self):
        ex = _ex(orders=[{"clientOrderId": "glowentry1"}],
                 algos=[{"algoStatus": "NEW", "symbol": "AAAUSDT", "clientAlgoId": "glowsgsl1"}])
        self.assertEqual(ex.foreign_activity(A), "")

    def test_khong_doc_duoc_thi_khong_vao(self):
        for part in ("pos", "ord", "algo"):
            self.assertIn("khong doc duoc", _ex(boom=part).foreign_activity(A), part)
        self.assertIn("khong doc duoc",
                      _ex(positions=[{"symbol": A, "contracts": "hong"}]).foreign_activity(A))


class TestVongQuet(unittest.TestCase):
    """Chay `turbo_round` THAT: ca 2 cap deu dat tin hieu, chi khac nguon khac dang o AAA."""

    def _run(self, foreign):
        entered: list = []
        ex = SimpleNamespace(
            last_error="", _client=SimpleNamespace(fetch_balance=lambda: {
                "info": {"totalWalletBalance": 1000, "totalInitialMargin": 0}}),
            fetch_positions=lambda *a: [],
            fetch_balance_usdt=lambda: 1000.0, fetch_ohlcv=lambda *a, **k: None,
            quantize_qty=lambda s, q: round(q, 3), set_leverage=lambda *a: None,
            set_margin_mode=lambda *a: True, position_qty=lambda *a, **k: 0.0,
            stop_tp_orders=lambda *a, **k: {}, foreign_activity=lambda s: foreign.get(s, ""),
            market_entry=lambda s, d, q: entered.append(s) or {"id": "1", "average": 100.0})
        cfg = Settings()
        over = dict(dry_run=False, symbols=(A, B), balance_usdt=1000.0, max_positions=4,
                    max_total_risk_pct=2.0, risk_per_trade_pct=0.4, sl_atr_mult=6.0, tp_atr_mult=12.0,
                    max_atr_pct=0.02, scan_batch=0, scan_warmup_sec=0, trend_quality_gate=False,
                    chase_gate=False, strategy_gate=False, econ_event_gate=False, max_fee_ratio=0.0,
                    adopt_external_positions=False, min_alpha_score=0.05, entry_scorecard="off",
                    entries_pause_path=os.path.join(tempfile.mkdtemp(), "none.json"),
                    managed_state_path=os.path.join(tempfile.mkdtemp(), "managed_state.json"))
        for k, v in over.items():
            object.__setattr__(cfg, k, v)
        from trade_mgmt import new_trade
        bot = SimpleNamespace(cfg=cfg, exchange=ex, balance=1000.0, equity=1000.0, managed={},
                              portfolio=SimpleNamespace(positions={}),
                              sentiment=SimpleNamespace(get=lambda *_a: SimpleNamespace(
                                  score=0.0, urgent_bearish=0, headlines=[], n_articles=0, ts=None)))
        bot._managed_for = lambda s, p: bot.managed.setdefault(
            s, new_trade(s, p.direction, p.entry, p.qty, p.sl, p.tp))
        t = {"score": 0.8, "close": 100.0, "atr": 0.5, "atr_pct": 0.005, "rsi": 55.0}
        df = pd.DataFrame({"ts": pd.to_datetime([1, 2], unit="s"), "close": [100.0, 100.0]})
        fetched = lambda args: {"sym": args[1], "df": df, "t": dict(t), "mtf_b": 1,   # noqa: E731
                                "deriv": {}, "liq": {}, "candles_ts": time.time()}
        P = {"_fetch_one": fetched, "heartbeat": lambda *a: None, "tg": lambda *a, **k: None,
             "log_trade": lambda **k: None, "active_symbols": lambda c: (A, B),
             "composite_alpha": lambda *a: 0.6, "structure_score": lambda d: {"struct": 0.5, "bos": "NONE"},
             "market_regime": lambda d: {"regime": "UPTREND"}, "retest_ok": lambda *a: {"ok": True},
             "signal_score_100": lambda *a: {"grade": "A", "total": 80},
             "derivatives_guard": lambda *a: {"halve": False, "warn": ""},
             "lessons_gate": lambda *a, **k: {"block": False}, "agent_veto": lambda *a, **k: {"block": False},
             "agent_vote_setup": lambda *a, **k: None, "_last_close": {}, "_pending_feats": {},
             "_learner": SimpleNamespace(edge=lambda *a: 0.5)}
        with contextlib.ExitStack() as st:
            for k, v in P.items():
                st.enter_context(mock.patch.object(TD, k, v))
            st.enter_context(mock.patch.object(TD.entries_gate, "in_cooldown", lambda *a: (False, "")))
            res = TD.turbo_round(bot)
        return entered, {r["symbol"]: r for r in res}, bot

    def test_khong_trung_thi_vao_ca_hai(self):
        entered, res, _bot = self._run({})
        self.assertEqual(entered, [A, B], res)

    def test_trung_cap_thi_vao_cap_khac(self):
        entered, res, bot = self._run({A: "co vi the cua nguon khac"})
        self.assertEqual(entered, [B], res)
        self.assertEqual((res[A]["status"], res[A]["reason_code"]), ("SKIP_OPEN", "DUP_SYMBOL"))
        self.assertEqual(list(bot.portfolio.positions), [B])      # cap cua ho khong chiem slot


if __name__ == "__main__":
    unittest.main()
