"""Regression tests cho B-091: khong dem trung `register_close` 2 lan moi lenh thua."""
from __future__ import annotations

import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot as botmod  # noqa: E402
from risk import KillSwitch  # noqa: E402
from trade_mgmt import new_trade  # noqa: E402
import turbo_demo as TD  # noqa: E402


class _FakePortfolio:
    def __init__(self, positions: dict | None = None):
        self.positions = dict(positions or {})

    def close(self, sym: str):
        return self.positions.pop(sym, None)


class TestKhongDemTrungThua(unittest.TestCase):
    def _make_bot(self, sym: str, mt, ks: KillSwitch):
        b = botmod.TradingBot.__new__(botmod.TradingBot)
        b.cfg = SimpleNamespace(
            timeframe="15m",
            cryptopanic_token="",
            min_notional_usdt=5.0,
            cooldown_sec=60,
        )
        b.portfolio = _FakePortfolio({sym: SimpleNamespace(direction=mt.direction, entry=mt.entry, qty=mt.qty)})
        b.managed = {sym: mt}
        b.last_exits = {}
        b.kill = ks
        b.balance = 1000.0
        b.equity = 1000.0
        b.exchange = SimpleNamespace(close_position=lambda *a, **k: {"already_closed": True}, cancel_symbol_orders=lambda *a, **k: None)
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=0.0))
        b._price = lambda s: mt.sl
        return b

    def test_mot_lenh_sl_chi_tang_consec_losses_mot_lan(self):
        ks = KillSwitch(max_consec_losses=5)
        mt = new_trade("BTC/USDT:USDT", "LONG", 100.0, 1.0, 95.0, 110.0)
        b = self._make_bot("BTC/USDT:USDT", mt, ks)
        with mock.patch.object(botmod, "log_trade", lambda **kw: {"ok": True}):
            err = b._record_exit("BTC/USDT:USDT", mt, 95.0, "SL")
        self.assertIsNone(err)
        self.assertTrue(b.last_exits["BTC/USDT:USDT"]["kill_counted"])
        self.assertEqual(ks.consec_losses, 1)

        def fake_monitor():
            b.portfolio.close("BTC/USDT:USDT")
            return {"BTC/USDT:USDT": "SL"}

        b._monitor = fake_monitor
        # Put symbol back in portfolio before manage_open_positions snapshots `before`
        b.portfolio.positions["BTC/USDT:USDT"] = SimpleNamespace(direction="LONG")
        with mock.patch.object(TD, "agent_vote_review", lambda *a, **k: None), \
             mock.patch.object(TD, "tg", lambda *a, **k: None), \
             mock.patch.object(TD, "strat_bump", lambda *a, **k: {"n": 1, "wins": 0, "sum_r": -1.0}):
            TD.manage_open_positions(b, b.cfg, logging.getLogger("test_b091"))
        self.assertEqual(ks.consec_losses, 1, "manage_open_positions khong duoc dem lai lenh da dem trong _record_exit")

    def test_lenh_sent_hoac_dust_van_duoc_dem_mot_lan(self):
        ks = KillSwitch(max_consec_losses=5)
        mt = new_trade("ETH/USDT:USDT", "LONG", 100.0, 1.0, 95.0, 110.0)
        b = self._make_bot("ETH/USDT:USDT", mt, ks)
        b.last_exits["ETH/USDT:USDT"] = {
            "reason": "DUST", "r": -1.0, "won": False, "pnl": -5.0, "direction": "LONG", "ts": 1.0
        }

        def fake_monitor():
            b.portfolio.close("ETH/USDT:USDT")
            return {"ETH/USDT:USDT": "DUST"}

        b._monitor = fake_monitor
        with mock.patch.object(TD, "agent_vote_review", lambda *a, **k: None), \
             mock.patch.object(TD, "tg", lambda *a, **k: None), \
             mock.patch.object(TD, "strat_bump", lambda *a, **k: {"n": 1, "wins": 0, "sum_r": -1.0}):
            TD.manage_open_positions(b, b.cfg, logging.getLogger("test_b091"))
        self.assertEqual(ks.consec_losses, 1)

    def test_lenh_thu_nam_ghi_dung_reason_sl_truoc_khi_flatten(self):
        ks = KillSwitch(max_consec_losses=5)
        ks.consec_losses = 4
        mt = new_trade("SOL/USDT:USDT", "LONG", 100.0, 1.0, 95.0, 110.0)
        b = self._make_bot("SOL/USDT:USDT", mt, ks)
        b.portfolio.positions["ADA/USDT:USDT"] = SimpleNamespace(direction="LONG", entry=1.0, qty=10.0)
        events = []
        flattened = []
        b._flatten = lambda why: flattened.append((why, list(b.portfolio.positions)))
        with mock.patch.object(botmod, "log_trade", lambda **kw: events.append(kw) or {"ok": True}):
            err = b._record_exit("SOL/USDT:USDT", mt, 95.0, "SL")
        self.assertIsNotNone(err)
        self.assertTrue(ks.tripped)
        self.assertEqual(events[0]["reason"], "SL")
        self.assertEqual(events[0]["pair"], "SOL/USDT:USDT")
        self.assertEqual(len(flattened), 1)
        self.assertNotIn("SOL/USDT:USDT", flattened[0][1], "lenh thu 5 da duoc dong truoc khi flatten")
        self.assertIn("ADA/USDT:USDT", flattened[0][1])


if __name__ == "__main__":
    unittest.main()
