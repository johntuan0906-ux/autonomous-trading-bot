"""B-090 (23/12): gia khop truot > 0,5% ⇒ restart KHONG duoc ghi OPEN lan 2 cho cung vi the."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import journal
import position_sync as ps
import turbo_demo as TD
from trade_mgmt import new_trade

ADA = "ADA/USDT:USDT"


class TestAdoptGiaTruot(unittest.TestCase):
    """So lieu THAT TESTNET 23/12: OPEN ke hoach 0.1322, san khop 0.1334 (0,91%)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "journal.jsonl")
        journal.log_trade(self.path, event="OPEN", pair=ADA, direction="LONG",
                          entry=0.1322, qty=259.0, sl=0.116798, tp=0.15)
        TD._PENDING_CACHE.clear()
        self.addCleanup(TD._PENDING_CACHE.clear)

    def _restart(self, state_entry, qty=259.0, sl=0.116798):
        """Chay adopt() THAT + noi day unclosed_fn y het turbo_demo.adopt_now."""
        mt = new_trade(ADA, "LONG", state_entry, 259.0, sl, 0.15)
        bot = SimpleNamespace(managed={}, portfolio=SimpleNamespace(positions={}),
                              exchange=SimpleNamespace(
                                  fetch_protection=lambda s: {"sl": sl, "tp": 0.15},
                                  stop_tp_orders=lambda *a, **k: {}))
        cfg = SimpleNamespace(journal_path=self.path)
        rows = [{"symbol": ADA, "side": "long", "contracts": qty, "entryPrice": 0.1334}]
        with mock.patch.object(ps, "load_dust_skip", lambda *a, **k: set()):
            rep = ps.adopt(bot, rows, managed={ADA: mt.to_dict() if hasattr(mt, "to_dict") else vars(mt)},
                           journal_fn=lambda **kw: journal.log_trade(self.path, **kw),
                           unclosed_fn=lambda **kw: journal.matches_pending(
                               TD._pending_rows(cfg, with_sl=True), **kw))
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["adopted"], [ADA])
        with open(self.path, encoding="utf-8") as f:
            return sum(1 for ln in f if json.loads(ln)["event"] == "OPEN")

    def test_restart_lan_dau_khong_ghi_lap(self):
        self.assertEqual(self._restart(0.1322), 1)

    def test_restart_lan_hai_khi_state_da_dong_bo_gia_san(self):
        self.assertEqual(self._restart(0.1334), 1)

    def test_da_chot_mot_phan_van_khong_ghi_lap(self):
        self.assertEqual(self._restart(0.1334, qty=129.0), 1)

    def test_vi_the_khac_thi_van_ghi(self):
        """SL goc khac + gia lech > 0,5% ⇒ lenh KHAC, phai co OPEN rieng (B-050)."""
        self.assertEqual(self._restart(0.1334, sl=0.119), 2)

    def test_noi_day_that_co_dung_sl(self):
        import inspect
        self.assertIn("with_sl=True", inspect.getsource(TD.adopt_now))


if __name__ == "__main__":
    unittest.main()
