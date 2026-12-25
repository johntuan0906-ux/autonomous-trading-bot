"""Test chot B-113 (25/12/2026): lenh CO LAI khong duoc ghi hay dem la lenh THUA.

Truoc day `won` gan theo LY DO dong (chi TP/TRAIL/BE la thang) nen lenh DUST/FLATTEN co lai:
- ghi `won=false` vao nhat ky (266/3611 CLOSE cua TESTNET);
- bi cong vao chuoi "5 thua lien tiep" khi vi nho (LIVE 43 USDT: nguong 0,086 USDT);
- lam cap do phai cho 60 phut nhu cap vua thua.
Chieu nguoc lai cung chot: lai vai xu KHONG duoc xoa chuoi thua that (khong noi kill-switch).

Khong goi mang, khong cham state that: san gia, dong ho gia, moi file nam trong thu muc tam.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import council_evals as CE  # noqa: E402
import dashboard_server as DS  # noqa: E402
import entries_gate as EG  # noqa: E402
import journal  # noqa: E402
import reconcile as RC  # noqa: E402
import turbo_demo as TD  # noqa: E402
from risk import KillSwitch, streak_effect  # noqa: E402
from trade_mgmt import new_trade, trade_result  # noqa: E402

try:                                       # `discover -s tests` vs `-m unittest tests.x`
    import test_exchange_exits as X        # noqa: E402
except ImportError:                        # pragma: no cover
    from tests import test_exchange_exits as X  # noqa: E402


class TestNhanTheoTien(unittest.TestCase):
    def _kq(self, ly_do, gia, d="LONG"):
        return trade_result(new_trade("X/USDT:USDT", d, 100.0, 1.0, 95.0 if d == "LONG" else 105.0, 110.0),
                            ly_do, gia)

    def test_dong_co_lai_thi_thang_du_ly_do_la_gi(self):
        for ly_do in ("PARTIAL", "FLATTEN", "SL", "SENT", "CLOSE", "BE", "TP"):
            self.assertIs(self._kq(ly_do, 101.0)["won"], True, ly_do)
        self.assertIs(self._kq("FLATTEN", 99.0, "SHORT")["won"], True)

    def test_dong_bi_lo_thi_thua_ke_ca_lai_khong_du_phi(self):
        for ly_do in ("PARTIAL", "FLATTEN", "SL", "TP"):
            self.assertIs(self._kq(ly_do, 99.0)["won"], False, ly_do)
        kq = self._kq("TP", 100.05)                     # lai 0,05 nhung phi 0,1
        self.assertLess(kq["pnl"], 0)
        self.assertIs(kq["won"], False)

    def test_ghi_bu_tu_san_co_lai_la_thang(self):
        """So lieu that: FARTCOIN 17/12 dong tay lai 7,79 USDT, ly do CLOSE, tung ghi won=false."""
        op = {"pair": X.A, "direction": "LONG", "entry": 100.0, "qty": 1.0, "sl": 95.0, "tp": 120.0}
        leg = {"qty": 1.0, "price": 107.0, "ts": X.NOON * 1000, "pnl_exchange": 7.0}
        rec = RC.build_close(op, [leg])
        self.assertEqual((rec["reason"], rec["won"]), ("CLOSE", True))


class TestChuoiThua(unittest.TestCase):
    def test_bang_quyet_dinh(self):
        for pnl, muon in ((0.24, -1), (0.086, -1), (0.05, 0), (0.0, 0), (-0.05, 0), (-0.086, 1),
                          (-0.24, 1), (float("nan"), 1)):
            self.assertEqual(streak_effect(pnl, 0.086), muon, pnl)
        self.assertEqual(streak_effect(0.0, 0.0), 1, "nguong 0: pnl=0 van la thua nhu truoc")

    def test_nam_lenh_dust_lai_o_43_usdt_khong_trip(self):
        ks = KillSwitch(max_consec_losses=5)
        for pnl in (0.1979, 0.1678, 0.2357, 0.19, 0.2):
            self.assertFalse(ks.register_close(False, 43.0, pnl=pnl))
        self.assertEqual((ks.consec_losses, ks.tripped), (0, False))

    def test_lai_vai_xu_khong_xoa_chuoi_thua_that(self):
        ks = KillSwitch(max_consec_losses=5)
        for _ in range(4):
            ks.register_close(False, 1000.0, pnl=-4.0)
        ks.register_close(True, 1000.0, pnl=0.003)
        self.assertEqual(ks.consec_losses, 4)
        self.assertTrue(ks.register_close(False, 1000.0, pnl=-4.0))

    def test_nhan_thang_nhung_mat_tien_thi_van_dem(self):
        ks = KillSwitch(max_consec_losses=5)
        ks.register_close(True, 1000.0, pnl=-4.0)
        self.assertEqual(ks.consec_losses, 1)


class TestCaDuongDong(X._Base):
    """Chay that `manage_open_positions` / `_flatten` / `count_recovered` tren san gia."""

    def setUp(self):
        super().setUp()
        self.san.fetch_balance_usdt = lambda: 43.0
        self.cfg = dataclasses.replace(self.cfg, min_notional_usdt=5.0)

    def bot43(self):
        b = self.bot()
        b.equity = b.balance = 43.0
        return b

    def test_dust_co_lai_ghi_thang_va_khong_vao_chuoi_thua(self):
        b = self.bot43()
        b.kill.consec_losses = 4
        self.mo_lenh(b, X.A, qty=0.04, px=106.0)          # 4,24 USDT < 5 = bui, lai ~0,24
        self.vong(b)
        c, = self.closes()
        self.assertEqual((c["reason"], c["won"]), ("DUST", True))
        self.assertGreater(c["pnl"], 0.2)
        self.assertEqual((b.kill.consec_losses, b.kill.tripped), (0, False))

    def test_dust_bi_lo_van_dem_la_thua(self):
        b = self.bot43()
        self.mo_lenh(b, X.A, qty=0.04, sl=90.0, px=95.5)  # lo ~0,18 > 0,086
        self.vong(b)
        c, = self.closes()
        self.assertEqual((c["reason"], c["won"]), ("DUST", False))
        self.assertEqual(b.kill.consec_losses, 1)

    def test_kill_switch_dong_het_ghi_dung_lenh_lai_lenh_lo(self):
        b = self.bot43()
        self.mo_lenh(b, X.A, px=103.0)
        self.mo_lenh(b, X.B, px=98.0)
        b._flatten("kill-switch")
        self.assertEqual({c["pair"]: (c["reason"], c["won"]) for c in self.closes()},
                         {X.A: ("FLATTEN", True), X.B: ("FLATTEN", False)})

    def _row(self, phut, pnl, won, sym):
        return {"event": "CLOSE", "pair": sym, "direction": "LONG", "qty": 1.0, "reason": "DUST",
                "ts": X.NOON - 60.0 * phut, "pnl": pnl, "won": won}

    def _dem(self, rows, co_san=(), consec=0):
        for r in list(co_san) + list(rows):
            journal.log_trade(self.journal, **r)
        b = self.bot43()
        b.kill.consec_losses = consec
        TD.count_recovered(b, self.cfg, X.LOG, rows)
        return b.kill.consec_losses

    def test_ghi_bu_doc_ban_ghi_cu_theo_tien(self):
        lo = self._row(30, -0.3, False, X.A)
        lai_nhan_sai = self._row(20, 0.24, False, X.B)    # ban ghi truoc 25/12
        self.assertEqual(self._dem([lo], co_san=[lai_nhan_sai]), 0, "lo TRUOC mot lenh lai")
        os.remove(self.journal)
        self.assertEqual(self._dem([self._row(40, 0.5, True, X.C)], co_san=[lai_nhan_sai], consec=3), 0,
                         "lenh lai nhan sai khong duoc tinh la lan thua con lai")

    def test_ghi_bu_lai_vai_xu_khong_xoa_chuoi(self):
        self.assertEqual(self._dem([self._row(20, 0.003, True, X.A)], consec=3), 3)


class TestNoiDocNhatKyCu(unittest.TestCase):
    """Ban ghi truoc 25/12 van mang nhan sai trong file: noi doc phai xet theo tien."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.goc = Path(tmp.name)
        self.jp = self.goc / "logs" / "journal.jsonl"
        self.jp.parent.mkdir()
        EG._LOSS_CACHE.clear()
        self.addCleanup(EG._LOSS_CACHE.clear)

    def _ghi(self, *rows):
        self.jp.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def _close(self, **kw):
        return {"ts": X.NOON - 60, "event": "CLOSE", "pair": X.A, "direction": "LONG", **kw}

    def test_close_sign(self):
        for rec, muon in (({"pnl": 0.2, "r": 0.4, "won": False}, 1), ({"pnl": -0.2, "won": True}, -1),
                          ({"pnl": 0.0, "r": -1.0}, -1), ({"r": 1.2}, 1), ({"won": False}, -1),
                          ({"pnl": 0.0, "r": 0.0, "won": True}, 1), ({"pnl": "hong"}, 0), ({}, 0)):
            self.assertEqual(journal.close_sign(rec), muon, rec)

    def test_cap_vua_dong_co_lai_khong_phai_cho_60_phut(self):
        """So lieu that TESTNET 23/12 05:23: CAKE FLATTEN +0,38R, `won=false` -> tung bi chan."""
        cfg = SimpleNamespace(pair_cooldown_min=60.0)
        self._ghi(self._close(r=0.3808, pnl=1.499, won=False, reason="FLATTEN"))
        self.assertFalse(EG.in_cooldown(X.A, cfg=cfg, journal=self.jp, now=X.NOON)[0])
        self._ghi(self._close(r=-1.05, pnl=-4.2, won=False, reason="SL"))
        EG._LOSS_CACHE.clear()
        self.assertTrue(EG.in_cooldown(X.A, cfg=cfg, journal=self.jp, now=X.NOON)[0])

    def test_bang_diem_hoi_dong_xet_theo_tien(self):
        self._ghi({"event": "AGENT", "ts": X.NOON - 300, "role": "arbiter", "status": "COUNCIL",
                   "symbol": X.A, "direction": "LONG", "action": "VETO", "confidence": 0.8,
                   "provider": "p", "model": "m"},
                  self._close(r=0.5, pnl=2.0, won=False, reason="FLATTEN"))
        c, = CE.pair_cases(str(self.jp))
        self.assertIs(c["outcome"]["won"], True)

    def test_bang_dieu_khien_xet_theo_tien(self):
        self._ghi({"ts": X.NOON - 600, "event": "OPEN", "pair": X.A, "direction": "LONG", "entry": 100.0},
                  self._close(r=0.5, pnl=2.0, won=False, reason="DUST"))
        srv = DS.DataStore(testnet_root=self.goc, live_root=self.goc / "khong_co")
        self.assertEqual([t["won"] for t in srv.get_trades("testnet", outcome="win")["items"]], [True])
        self.assertEqual(srv.get_trades("testnet", outcome="loss")["items"], [])


if __name__ == "__main__":
    unittest.main()
