"""Test chot 23/12: phi tinh tren notional (B-085), trip song qua restart (B-086),
bao cao LIVE khong lan lenh demo + `won` theo tien (B-087)."""
from __future__ import annotations

import inspect
import json
import logging
import os
import tempfile
import unittest
from types import SimpleNamespace

import monitor_report as MR
import trade_mgmt as TM
import turbo_demo as TD
from risk import KillSwitch, load_state


class TestPhiTrenNotional(unittest.TestCase):
    def _t(self, direction="LONG", sl=96.0, tp=108.0):
        return TM.new_trade("X/USDT:USDT", direction, 100.0, 10.0, sl, tp)

    def test_phi_bang_0_1_phan_tram_notional_ca_lai_lan_lo(self):
        win = TM.trade_result(self._t(), "TP", 108.0)
        loss = TM.trade_result(self._t(), "SL", 96.0)
        self.assertAlmostEqual(win["pnl"], 80.0 - 1.0, places=6)
        self.assertAlmostEqual(loss["pnl"], -40.0 - 1.0, places=6)   # lo phai LON hon, khong nho di

    def test_hoa_von_theo_gia_la_LO_phi(self):
        self.assertAlmostEqual(TM.trade_result(self._t(), "SL", 100.0)["pnl"], -1.0, places=6)

    def test_short_doi_xung(self):
        r = TM.trade_result(self._t("SHORT", 104.0, 92.0), "TP", 92.0)
        self.assertAlmostEqual(r["pnl"], 79.0, places=6)

    def test_chot_mot_phan_khong_tinh_phi_hai_lan(self):
        t = self._t(tp=120.0)
        mg = TM.manage(t, 104.0, partial_at_r=1.0, partial_pct=0.3, be_at_r=0.0)
        self.assertEqual(mg["action"], "PARTIAL")
        self.assertAlmostEqual(t.booked_pnl, 3 * 4.0 - 0.3, places=6)
        r = TM.trade_result(t, "TP", 120.0)
        # gop: 3x4 + 7x20 = 152; phi 1 vong tren TOAN BO notional 1000 = 1,0
        self.assertAlmostEqual(r["pnl"], 151.0, places=6)
        self.assertAlmostEqual(r["fee"], 1.0, places=6)


class TestTripSongQuaRestart(unittest.TestCase):
    def setUp(self):
        self._tg, TD.tg = TD.tg, lambda *a, **k: None
        d = tempfile.mkdtemp()
        self.cfg = SimpleNamespace(risk_state_path=os.path.join(d, "risk.json"),
                                   managed_state_path=os.path.join(d, "managed.json"))
        self.kill = KillSwitch(max_daily_loss_pct=6.0, start_balance=1000.0)
        self.kill.trip("5 consecutive losses (muc 12)")

    def tearDown(self):
        TD.tg = self._tg

    def _bot(self, flatten):
        return SimpleNamespace(kill=self.kill, managed={}, _flatten=flatten,
                               portfolio=SimpleNamespace(positions={}))

    def _reload(self):
        ks = KillSwitch()
        load_state(self.cfg.risk_state_path, ks)
        return ks

    def test_trip_trong_monitor_duoc_luu(self):
        TD.halt_on_fatal(self._bot(lambda r: None), self.cfg, logging.getLogger("t"), "x")
        self.assertTrue(self._reload().tripped)
        self.assertIn("consecutive losses", self._reload().reason)

    def test_flatten_nem_loi_van_da_luu(self):
        def boom(_r):
            raise RuntimeError("san loi")
        with self.assertRaises(RuntimeError):
            TD.halt_on_fatal(self._bot(boom), self.cfg, logging.getLogger("t"), "x")
        self.assertTrue(self._reload().tripped)

    def test_da_luu_TRUOC_khi_flatten(self):
        seen = []
        TD.halt_on_fatal(self._bot(lambda r: seen.append(self._reload().tripped)),
                         self.cfg, logging.getLogger("t"), "x")
        self.assertEqual(seen, [True])

    def test_vong_lap_chinh_dung_ham_nay(self):
        src = inspect.getsource(TD.main)
        self.assertIn('halt_on_fatal(bot, cfg, log, mng["fatal"])', src)
        self.assertNotIn('_flatten("monitor error")', src)


class TestBaoCaoTrungThuc(unittest.TestCase):
    def _journal(self, recs, split=None):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "journal.jsonl")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in recs))
        if split is not None:
            with open(os.path.join(d, ".split_ts"), "w", encoding="utf-8") as fh:
                fh.write(str(split))
        return p

    @staticmethod
    def _c(ts, pnl, r, won, **kw):
        return {"event": "CLOSE", "pair": "X", "direction": "LONG", "ts": ts, "entry": 100.0,
                "qty": 10.0, "pnl": pnl, "r": r, "won": won, **kw}

    def test_ban_ghi_cu_duoc_tru_phi_va_ban_moi_thi_khong(self):
        old = MR.net_close(self._c(1, 40.0, 1.0, True))
        self.assertAlmostEqual(old["pnl"], 39.0, places=6)
        self.assertAlmostEqual(old["r"], 0.975, places=4)
        new = MR.net_close(self._c(1, 39.0, 0.975, True, fee=1.0))
        self.assertEqual((new["pnl"], new["r"]), (39.0, 0.975))

    def test_lenh_lai_dong_bang_SL_tinh_la_THANG(self):
        self.assertTrue(MR.net_close(self._c(1, 5.0, 0.12, False))["won"])

    def test_lai_nho_hon_phi_tinh_la_THUA(self):
        c = MR.net_close(self._c(1, 0.4, 0.01, True))
        self.assertFalse(c["won"])
        self.assertLess(c["r"], 0.0)

    def test_thieu_so_lieu_thi_khong_doan(self):
        self.assertEqual(MR.net_close({"won": True, "r": 1.0}), {"won": True, "r": 1.0})
        c = self._c(1, 0.0, 0.0, False)
        self.assertEqual(MR.net_close(c), c)

    def test_bo_lenh_demo_truoc_moc_tach(self):
        p = self._journal([self._c(10, 50.0, 1.0, True), self._c(30, -5.0, -1.0, False)], split=20)
        _o, closes = MR.load_journal(p)
        self.assertEqual([c["ts"] for c in closes], [30])

    def test_khong_co_moc_hoac_moc_hong_thi_giu_het(self):
        rec = [self._c(10, 50.0, 1.0, True)]
        self.assertEqual(len(MR.load_journal(self._journal(rec))[1]), 1)
        self.assertEqual(len(MR.load_journal(self._journal(rec, split="hong"))[1]), 1)

    def test_perf_report_dung_cung_luat(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import perf_report as PR
        p = self._journal([self._c(10, 50.0, 1.0, True), self._c(30, 40.0, 1.0, False)], split=20)
        got = PR.closes(PR.rows(p))
        self.assertEqual([(c["ts"], c["pnl"], c["won"]) for c in got], [(30, 39.0, True)])

    def test_raw_doc_dung_nguyen_van_cho_cong_cu_sua_journal(self):
        rec = self._c(10, 50.0, 1.0, False)
        self.assertEqual(MR.load_journal(self._journal([rec], split=20), raw=True)[1], [rec])


if __name__ == "__main__":
    unittest.main()
