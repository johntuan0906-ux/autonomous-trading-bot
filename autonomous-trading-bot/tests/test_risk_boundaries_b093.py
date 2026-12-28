"""Test chot B-093 / B-094 / B-095 (23/12/2026): ranh gioi rui ro cua kill-switch.

- B-093: `risk.py --reset` luc bot dang MONITOR-ONLY phai xoa SACH bo dem (consec/errors/
  bot_daily_pnl) + re-baseline DD; sua tay `tripped=false` thi GIU bo dem.
- B-094: nguong "lo khong dang ke" theo EQUITY (0.2%, san 2 cent, tran 0.5 USDT) thay vi 0.5 USDT
  co dinh (= 1,2% von 43 USDT => 5 lenh -0.21 khong bao gio trip).
- B-095: DD ngay chi tinh PnL CUA BOT (dong + dang mo), khong bi nap/rut/lenh tay lam lech.

Khong goi mang, khong cham state that: san gia, dong ho gia, moi file nam trong thu muc tam.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot as botmod  # noqa: E402
import journal  # noqa: E402
import turbo_demo as TD  # noqa: E402
from config import Settings  # noqa: E402
from portfolio import Position  # noqa: E402
from risk import (KillSwitch, MIN_LOSS_USDT, effective_min_loss, load_state,  # noqa: E402
                  save_state, utc_day)
from trade_mgmt import new_trade  # noqa: E402

try:                                       # `discover -s tests` vs `-m unittest tests.x`
    import test_exchange_exits as X        # noqa: E402
except ImportError:                        # pragma: no cover
    from tests import test_exchange_exits as X  # noqa: E402

LOG = logging.getLogger("test_b093")
SYM = "AAA/USDT:USDT"
DAY1 = 1798027200.0                        # 23/12/2026 12:00 UTC
DAY2 = DAY1 + 86400.0


def _bot_ks(**kw) -> KillSwitch:
    ks = KillSwitch(max_daily_loss_pct=kw.pop("pct", 2.0), start_balance=kw.pop("sb", 1000.0), **kw)
    ks.bot_only_dd = True
    return ks


# ============================================================================ B-094
class TestEffectiveMinLoss(unittest.TestCase):
    def test_gia_tri_theo_equity(self):
        self.assertAlmostEqual(effective_min_loss(43.0), 0.086, places=6)
        self.assertAlmostEqual(effective_min_loss(100.0), 0.2, places=6)
        self.assertEqual(effective_min_loss(250.0), 0.5)
        self.assertEqual(effective_min_loss(1000.0), 0.5)
        self.assertEqual(effective_min_loss(5000.0), 0.5)

    def test_san_2_cent_va_equity_khong_hop_le(self):
        self.assertEqual(effective_min_loss(1.0), 0.02)
        self.assertEqual(effective_min_loss(0.0), MIN_LOSS_USDT)
        self.assertEqual(effective_min_loss(-5.0), MIN_LOSS_USDT)
        self.assertEqual(effective_min_loss(None), MIN_LOSS_USDT)   # type: ignore[arg-type]
        self.assertEqual(effective_min_loss(), MIN_LOSS_USDT)

    def test_tham_so_ro_rang_thang_moi_thu(self):
        self.assertEqual(effective_min_loss(43.0, 5.0), 5.0)
        self.assertEqual(effective_min_loss(1000.0, 0.0), 0.0)
        self.assertEqual(effective_min_loss(0.0, 1.5), 1.5)

    def test_nam_lenh_thua_021_o_43_usdt_thi_trip(self):
        ks = KillSwitch(max_consec_losses=5)
        for i in range(5):
            self.assertEqual(ks.register_close(False, 43.0, pnl=-0.21), i == 4)
        self.assertTrue(ks.tripped)
        self.assertEqual(ks.consec_losses, 5)

    def test_dust_la_trung_tinh_o_43_usdt(self):
        ks = KillSwitch(max_consec_losses=5)
        ks.consec_losses = 4
        self.assertFalse(ks.register_close(False, 43.0, pnl=-0.0011))
        self.assertEqual((ks.consec_losses, ks.tripped), (4, False))
        self.assertFalse(ks.register_close(False, 43.0, pnl=0.05))       # lai nho cung trung tinh
        self.assertEqual(ks.consec_losses, 4)

    def test_giu_nguong_05_o_1000_usdt(self):
        ks = KillSwitch(max_consec_losses=5)
        for _ in range(10):
            self.assertFalse(ks.register_close(False, 1000.0, pnl=-0.21))
        self.assertEqual((ks.consec_losses, ks.tripped), (0, False))
        self.assertFalse(ks.register_close(False, 1000.0, pnl=-0.5))
        self.assertEqual(ks.consec_losses, 1)

    def test_min_loss_usdt_ro_rang_van_thang(self):
        ks = KillSwitch(max_consec_losses=5)
        self.assertFalse(ks.register_close(False, 43.0, pnl=-3.0, min_loss_usdt=5.0))
        self.assertEqual(ks.consec_losses, 0)
        self.assertFalse(ks.register_close(False, 43.0, pnl=-6.0, min_loss_usdt=5.0))
        self.assertEqual(ks.consec_losses, 1)

    def test_pnl_none_van_tinh_la_thua(self):
        ks = KillSwitch()
        ks.register_close(False, 43.0)
        self.assertEqual(ks.consec_losses, 1)

    def test_lenh_thang_xoa_chuoi(self):
        ks = KillSwitch()
        ks.consec_losses = 3
        ks.register_close(True, 43.0, pnl=0.3)
        self.assertEqual(ks.consec_losses, 0)


class TestB094DongBoSan(X._Base):
    """settle_vanished + count_recovered dung nguong theo equity (43 USDT)."""

    def setUp(self):
        super().setUp()
        self.san.fetch_balance_usdt = lambda: 43.0

    def bot43(self):
        b = self.bot()
        b.equity = b.balance = 43.0
        return b

    def test_settle_vanished_lo_021_duoc_dem(self):
        b = self.bot43()
        self.mo_lenh(b, X.A, qty=0.05)
        self.san.khop(X.A, 95.0, self.now + 30)
        self.vong(b)
        self.assertEqual(b.kill.consec_losses, 1)
        self.assertLess(b.kill.bot_daily_pnl, -0.2)

    def test_settle_vanished_lai_nho_thi_xoa_chuoi(self):
        b = self.bot43()
        b.kill.consec_losses = 2
        self.mo_lenh(b, X.A, qty=0.05)
        self.san.khop(X.A, 104.0, self.now + 30)          # dong tay co lai ~ +0.20 >= 0.086
        self.vong(b)
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertGreater(b.kill.bot_daily_pnl, 0.15)

    def test_settle_vanished_o_1000_usdt_lo_021_van_trung_tinh(self):
        b = self.bot()
        b.equity = b.balance = 1000.0
        self.mo_lenh(b, X.A, qty=0.05)
        self.san.khop(X.A, 95.0, self.now + 30)
        self.vong(b)
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertLess(b.kill.bot_daily_pnl, -0.2)        # nhung VAN vao PnL bot (B-095)

    def _row(self, phut, pnl, won=False, sym=X.A):
        return {"event": "CLOSE", "pair": sym, "direction": "LONG", "qty": 1.0, "reason": "SL",
                "ts": X.NOON - 60.0 * phut, "pnl": pnl, "won": won}

    def _dem43(self, rows, co_san=()):
        for r in list(co_san) + list(rows):
            journal.log_trade(self.journal, **r)
        b = self.bot43()
        self.con_cho = TD.count_recovered(b, self.cfg, LOG, rows)
        return b

    def test_count_recovered_nam_lenh_021_thi_trip(self):
        rows = [self._row(30 - i, -0.21, sym=f"S{i}/USDT:USDT") for i in range(5)]
        b = self._dem43(rows)
        self.assertEqual((b.kill.consec_losses, b.kill.tripped), (5, True))
        self.assertAlmostEqual(b.kill.bot_daily_pnl, -1.05, places=6)
        self.assertTrue(load_state(self.cfg.risk_state_path, KillSwitch()).tripped)

    def test_count_recovered_dust_trung_tinh_nhung_vao_pnl_bot(self):
        b = self._dem43([self._row(20, -0.0011)])
        self.assertEqual((b.kill.consec_losses, b.kill.tripped), (0, False))
        self.assertAlmostEqual(b.kill.bot_daily_pnl, -0.0011, places=6)

    def test_count_recovered_lenh_thang_van_vao_pnl_bot_dung_mot_lan(self):
        rows = [self._row(30, -0.3), self._row(20, 0.5, won=True, sym=X.B)]
        b = self._dem43(rows)
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertAlmostEqual(b.kill.bot_daily_pnl, 0.2, places=6)

    def test_count_recovered_lo_truoc_lenh_thang_da_ghi_van_vao_pnl_bot(self):
        thang = self._row(20, 5.0, won=True, sym=X.C)
        b = self._dem43([self._row(30, -0.3)], co_san=[thang])
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertAlmostEqual(b.kill.bot_daily_pnl, -0.3, places=6)

    def test_count_recovered_ngay_khac_hoac_chua_sang_ngay_khong_dem(self):
        b = self._dem43([self._row(13 * 60, -4.0)])
        self.assertEqual((b.kill.consec_losses, b.kill.bot_daily_pnl), (0, 0.0))
        rows = [self._row(20, -4.0)]
        b = self.bot43()
        b.kill.day = "2026-12-22"
        self.assertEqual(TD.count_recovered(b, self.cfg, LOG, rows), rows)
        self.assertEqual(b.kill.bot_daily_pnl, 0.0)


# ============================================================================ B-093
class TestClearAfterReset(unittest.TestCase):
    def _dirty(self) -> KillSwitch:
        ks = _bot_ks(max_consec_losses=5)
        ks.start_equity, ks.peak_balance = 40.0, 45.0
        ks.errors, ks.consec_losses = 3, 4
        ks.bot_daily_pnl = -0.8
        ks.trip("5 consecutive losses (test)")
        return ks

    def test_xoa_sach_bo_dem_va_re_baseline(self):
        ks = self._dirty()
        ks.clear_after_reset(43.0)
        self.assertEqual((ks.tripped, ks.reason, ks.trip_ts), (False, "", 0.0))
        self.assertEqual((ks.consec_losses, ks.errors, ks.bot_daily_pnl), (0, 0, 0.0))
        self.assertEqual(ks.start_equity, 43.0)
        self.assertEqual(ks.peak_balance, 45.0)                      # peak chi tang
        ks.clear_after_reset(50.0)
        self.assertEqual((ks.start_equity, ks.peak_balance), (50.0, 50.0))

    def test_equity_khong_hop_le_giu_moc_cu(self):
        for eq in (0.0, -1.0):
            ks = self._dirty()
            ks.clear_after_reset(eq)
            self.assertEqual((ks.tripped, ks.consec_losses, ks.errors), (False, 0, 0))
            self.assertEqual((ks.start_equity, ks.peak_balance), (40.0, 45.0))
        ks = self._dirty()
        ks.clear_after_reset()
        self.assertEqual(ks.start_equity, 40.0)

    def test_sau_reset_5_lenh_nho_moi_moi_trip_lai(self):
        ks = self._dirty()
        ks.clear_after_reset(43.0)
        for i in range(4):
            self.assertFalse(ks.register_close(False, 43.0, pnl=-0.21))
            self.assertFalse(ks.check(43.0 - 0.21 * (i + 1)))
        self.assertTrue(ks.register_close(False, 43.0, pnl=-0.21))

    def test_sua_tay_tripped_false_giu_bo_dem(self):
        ks = self._dirty()
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "risk_state.json")
            ks.day = utc_day()
            self.assertTrue(save_state(p, ks))
            d = json.loads(Path(p).read_text(encoding="utf-8"))
            d["tripped"] = False
            Path(p).write_text(json.dumps(d), encoding="utf-8")
            fresh = _bot_ks()
            load_state(p, fresh)
        self.assertFalse(fresh.tripped)
        self.assertEqual((fresh.consec_losses, fresh.errors), (4, 3))
        self.assertAlmostEqual(fresh.bot_daily_pnl, -0.8)


class TestMonitorOnlyReset(unittest.TestCase):
    """`monitor_only_loop` khi nguoi van hanh go lenh ngung."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.cfg = dataclasses.replace(
            Settings(), dry_run=False, testnet=True, balance_usdt=1000.0,
            poll_interval_sec=0, risk_state_path=os.path.join(self.tmp, "risk_state.json"),
            managed_state_path=os.path.join(self.tmp, "managed_state.json"))
        self.ex = SimpleNamespace(dry_run=False, fetch_balance_usdt=lambda: 43.0)
        self.bot = botmod.TradingBot(self.cfg, exchange=self.ex)
        self.bot.equity = self.bot.balance = 40.0
        k = self.bot.kill
        k.start_equity, k.peak_balance = 40.0, 40.0
        k.consec_losses, k.errors, k.bot_daily_pnl = 5, 2, -1.1
        k.trip("5 consecutive losses (test)")
        for p in (mock.patch.object(TD, "tg", lambda *a, **kw: None),
                  mock.patch.object(TD, "heartbeat", lambda *a, **kw: None),
                  mock.patch.object(TD, "ms_save", lambda *a, **kw: None),
                  mock.patch.object(TD, "adopt_now", lambda *a, **kw: {}),
                  mock.patch.object(TD, "manage_open_positions",
                                    lambda *a, **kw: {"mon": {}, "tripped": False,
                                                      "fatal": None, "closed": []})):
            p.start()
            self.addCleanup(p.stop)

    def _run(self):
        return TD.monitor_only_loop(self.bot, self.cfg, self.ex, LOG, (SYM,),
                                    sleep_sec=0, max_rounds=3)

    def test_file_bi_xoa_xoa_sach_bo_dem_va_re_baseline(self):
        self.assertFalse(os.path.exists(self.cfg.risk_state_path))
        self.assertTrue(self._run())
        k = self.bot.kill
        self.assertEqual((k.tripped, k.reason, k.trip_ts), (False, "", 0.0))
        self.assertEqual((k.consec_losses, k.errors, k.bot_daily_pnl), (0, 0, 0.0))
        self.assertEqual(k.start_equity, 43.0)                     # equity refresh tu san
        self.assertEqual((self.bot.equity, self.bot.balance), (43.0, 43.0))

    def test_file_bi_xoa_san_loi_van_xoa_bo_dem(self):
        def boom():
            raise RuntimeError("net down")
        self.ex.fetch_balance_usdt = boom
        self.assertTrue(self._run())
        k = self.bot.kill
        self.assertEqual((k.tripped, k.consec_losses, k.errors, k.bot_daily_pnl), (False, 0, 0, 0.0))
        self.assertEqual(k.start_equity, 40.0)                     # equity RAM cu

    def test_san_khong_tra_so_du_thi_giu_moc_cu(self):
        """(28/12, B-117) Bot vua bat lai: `equity` van la BALANCE_USDT, khong phai von that."""
        self.bot.equity = self.bot.balance = self.cfg.balance_usdt
        self.ex.fetch_balance_usdt = lambda: None
        self.assertTrue(self._run())
        self.assertEqual(self.bot.kill.start_equity, 40.0)

    def test_san_khong_tra_so_du_va_chua_co_moc_thi_lan_doc_sau_dat_moc(self):
        self.bot.equity = self.bot.balance = self.cfg.balance_usdt
        self.bot.kill.start_equity = 0.0
        self.ex.fetch_balance_usdt = lambda: None
        self.assertTrue(self._run())
        self.bot.kill.note_equity(43.0)
        self.assertEqual(self.bot.kill.start_equity, 43.0)

    def test_dry_run_khong_goi_san(self):
        self.cfg = dataclasses.replace(self.cfg, dry_run=True)
        self.ex.fetch_balance_usdt = mock.Mock(side_effect=AssertionError("khong duoc goi san"))
        self.assertTrue(self._run())
        self.assertEqual(self.bot.kill.consec_losses, 0)

    def test_sua_tay_tripped_false_giu_bo_dem(self):
        k = self.bot.kill
        k.day = utc_day()
        save_state(self.cfg.risk_state_path, k)
        p = Path(self.cfg.risk_state_path)
        d = json.loads(p.read_text(encoding="utf-8"))
        d["tripped"] = False
        p.write_text(json.dumps(d), encoding="utf-8")
        self.assertTrue(self._run())
        self.assertEqual((k.tripped, k.reason, k.trip_ts), (False, "", 0.0))
        self.assertEqual((k.consec_losses, k.errors), (5, 2))
        self.assertAlmostEqual(k.bot_daily_pnl, -1.1)
        self.assertEqual(k.start_equity, 40.0)

    def test_state_van_tripped_thi_khong_go(self):
        save_state(self.cfg.risk_state_path, self.bot.kill)
        self.assertFalse(self._run())
        self.assertTrue(self.bot.kill.tripped)
        d = json.loads(Path(self.cfg.risk_state_path).read_text(encoding="utf-8"))
        self.assertTrue(d["tripped"])
        self.assertAlmostEqual(d["bot_daily_pnl"], -1.1)


# ============================================================================ B-117
class TestAdoptKhongDocDuocVon(unittest.TestCase):
    """San khong tra so du (~1% so lan doc) thi so cau hinh BALANCE_USDT khong duoc thanh moc lo ngay."""

    def test_sang_ngay_moi_ma_khong_doc_duoc_thi_doi_lan_doc_sau(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = dataclasses.replace(
                Settings(), dry_run=False, testnet=True, balance_usdt=1000.0, adopt_positions=True,
                risk_state_path=os.path.join(tmp, "risk_state.json"),
                managed_state_path=os.path.join(tmp, "managed_state.json"))
            ex = SimpleNamespace(dry_run=False, fetch_balance_usdt=lambda: None,
                                 fetch_positions=lambda *a: [])
            k = (b := botmod.TradingBot(cfg, exchange=ex)).kill
            k.day, k.start_equity, k.peak_balance = "2000-01-01", 45.0, 45.0
            with mock.patch.object(TD, "tg", lambda *a, **kw: None), \
                 mock.patch.object(TD, "heartbeat", lambda *a, **kw: None):
                TD.adopt_now(b, cfg, ex, LOG, ())
                self.assertEqual((k.start_equity, k.peak_balance), (45.0, 45.0))
                ex.fetch_balance_usdt = lambda: 44.0
                TD.adopt_now(b, cfg, ex, LOG, ())
            self.assertEqual((k.start_equity, k.day), (44.0, utc_day()))


# ============================================================================ B-095
class TestBotOnlyDD(unittest.TestCase):
    def test_mac_dinh_ban_cu_giu_nguyen(self):
        ks = KillSwitch()
        self.assertFalse(ks.bot_only_dd)
        self.assertEqual(ks.bot_daily_pnl, 0.0)
        ks.start_equity = 1000.0
        self.assertAlmostEqual(ks.daily_dd_pct(900.0), 10.0)
        self.assertTrue(ks.check(900.0))                     # van tinh theo vi nhu cu
        self.assertAlmostEqual(ks.daily_dd_pct(900.0, bot_open_pnl=-500.0), 10.0)

    def test_bot_only_bo_qua_lo_ben_ngoai(self):
        ks = _bot_ks()
        ks.start_equity = 1000.0
        self.assertFalse(ks.check(900.0))                    # vi giam 10% do rut/lenh tay
        self.assertFalse(ks.check(100.0))
        self.assertAlmostEqual(abs(ks.daily_dd_pct(100.0)), 0.0)
        self.assertFalse(ks.tripped)

    def test_trip_khi_bot_lo_dong_du_nguong(self):
        ks = _bot_ks()
        ks.start_equity = 1000.0
        ks.register_close(False, 1000.0, pnl=-10.0)
        self.assertFalse(ks.check(990.0))
        ks.register_close(False, 990.0, pnl=-10.0)           # tong -20 = 2.0%
        self.assertAlmostEqual(ks.daily_dd_pct(980.0), 2.0)
        self.assertTrue(ks.check(980.0))
        self.assertIn("daily loss", ks.reason)

    def test_trip_khi_lo_dang_mo_cong_lo_da_dong(self):
        ks = _bot_ks()
        ks.start_equity = 1000.0
        ks.register_close(False, 1000.0, pnl=-12.0)
        self.assertFalse(ks.check(1000.0, bot_open_pnl=-7.9))
        self.assertTrue(ks.check(1000.0, bot_open_pnl=-8.0))

    def test_lai_dang_mo_bu_lo_da_dong(self):
        ks = _bot_ks()
        ks.start_equity = 1000.0
        ks.register_close(False, 1000.0, pnl=-25.0)
        self.assertFalse(ks.check(1000.0, bot_open_pnl=+20.0))
        self.assertAlmostEqual(ks.daily_dd_pct(1000.0, bot_open_pnl=20.0), 0.5)

    def test_nap_tien_lam_vi_tang_van_trip_khi_bot_lo(self):
        ks = _bot_ks()
        ks.start_equity = 1000.0
        ks.register_close(False, 1000.0, pnl=-21.0)
        # ban cu: vi 1500 > start 1000 => DD am => khong bao gio trip
        legacy = KillSwitch()
        legacy.start_equity = 1000.0
        self.assertFalse(legacy.check(1500.0))
        self.assertTrue(ks.check(1500.0))

    def test_check_khi_da_tripped_khong_doi(self):
        ks = _bot_ks()
        ks.trip("x")
        self.assertTrue(ks.check(1000.0))

    def test_base_equity_fallback_start_balance(self):
        ks = _bot_ks(sb=500.0)
        ks.note_bot_pnl(-10.0)
        self.assertAlmostEqual(ks.daily_dd_pct(0.0), 2.0)

    def test_note_bot_pnl(self):
        ks = KillSwitch()
        ks.note_bot_pnl(None)
        self.assertEqual(ks.bot_daily_pnl, 0.0)
        ks.note_bot_pnl(-0.1)
        ks.note_bot_pnl(0.3)
        self.assertAlmostEqual(ks.bot_daily_pnl, 0.2, places=8)
        self.assertEqual(ks.bot_daily_pnl, round(ks.bot_daily_pnl, 8))

    def test_register_close_luon_ghi_pnl_ke_ca_trung_tinh_va_thang(self):
        ks = KillSwitch()
        ks.register_close(False, 43.0, pnl=-0.0011)          # dust: trung tinh
        ks.register_close(True, 43.0, pnl=0.5)               # thang
        ks.register_close(False, 43.0, pnl=-0.3)             # thua that
        ks.register_close(False, 43.0)                       # pnl=None: bo qua
        self.assertAlmostEqual(ks.bot_daily_pnl, 0.1989, places=8)

    def test_sang_ngay_utc_xoa_pnl_bot(self):
        ks = _bot_ks()
        ks.day = utc_day(DAY1)
        ks.note_equity(1000.0, now=DAY1)
        ks.note_bot_pnl(-15.0)
        self.assertFalse(ks.note_equity(1000.0, now=DAY1 + 60))
        self.assertAlmostEqual(ks.bot_daily_pnl, -15.0)
        self.assertTrue(ks.note_equity(985.0, now=DAY2))
        self.assertEqual(ks.bot_daily_pnl, 0.0)
        self.assertEqual(ks.start_equity, 985.0)

    def test_doi_che_do_xoa_pnl_bot(self):
        ks = _bot_ks()
        ks.mode = "demo"
        ks.note_bot_pnl(-5.0)
        self.assertTrue(ks.note_equity(40.0, mode="live"))
        self.assertEqual(ks.bot_daily_pnl, 0.0)

    def test_auto_reset_xoa_pnl_bot(self):
        ks = _bot_ks()
        ks.auto_reset_hours = 1.0
        ks.note_bot_pnl(-30.0)
        ks.trip("x")
        ks.trip_ts = 1000.0
        self.assertTrue(ks.auto_reset(900.0, now=1000.0 + 3601))
        self.assertEqual((ks.bot_daily_pnl, ks.tripped), (0.0, False))

    def test_to_dict_from_dict(self):
        ks = _bot_ks()
        ks.note_bot_pnl(-1.234567891)
        d = ks.to_dict()
        self.assertAlmostEqual(d["bot_daily_pnl"], -1.23456789, places=8)
        self.assertAlmostEqual(KillSwitch.from_dict(d).bot_daily_pnl, -1.23456789, places=8)
        self.assertEqual(KillSwitch.from_dict({}).bot_daily_pnl, 0.0)    # file cu khong co truong
        self.assertNotIn("bot_only_dd", d)                               # che do la cua .env


class TestPersist(unittest.TestCase):
    def _save(self, tmp, day, pnl):
        old = KillSwitch()
        old.day, old.bot_daily_pnl, old.start_equity = day, pnl, 1000.0
        p = os.path.join(tmp, "risk_state.json")
        self.assertTrue(save_state(p, old))
        return p

    def test_cung_ngay_thi_khoi_phuc(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._save(tmp, utc_day(), -3.5)
            ks = _bot_ks()
            load_state(p, ks)
            self.assertAlmostEqual(ks.bot_daily_pnl, -3.5)
            self.assertTrue(ks.bot_only_dd)                    # config khong bi file de

    def test_file_ngay_hom_qua_khong_mang_pnl_sang(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._save(tmp, "2000-01-01", -30.0)
            ks = _bot_ks()
            ks.bot_daily_pnl = -1.0                            # RAM cung bi bo
            load_state(p, ks)
            self.assertEqual(ks.bot_daily_pnl, 0.0)
            self.assertEqual(ks.day, "2000-01-01")             # hanh vi cu: note_equity se roll
            self.assertTrue(ks.note_equity(900.0, now=DAY1))
            self.assertEqual(ks.bot_daily_pnl, 0.0)

    def test_file_cu_khong_co_truong_thi_la_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "risk_state.json")
            Path(p).write_text(json.dumps({"tripped": False, "day": utc_day()}), encoding="utf-8")
            ks = _bot_ks()
            load_state(p, ks)
            self.assertEqual(ks.bot_daily_pnl, 0.0)

    def test_khong_co_file_giu_nguyen(self):
        ks = _bot_ks()
        ks.note_bot_pnl(-2.0)
        load_state(os.path.join(tempfile.gettempdir(), "khong_ton_tai_b093.json"), ks)
        self.assertAlmostEqual(ks.bot_daily_pnl, -2.0)


# ============================================================================ bot.py
class _Ex:
    """San toi thieu cho TradingBot (khong mang)."""
    dry_run = True

    def __init__(self):
        self.closed = []

    def close_position(self, sym, d, q):
        self.closed.append(sym)
        return {}

    def cancel_symbol_orders(self, sym):
        return {}

    def last_price(self, sym):
        return 100.0

    def quantize_qty(self, s, q):
        return q


class TestBotWiring(unittest.TestCase):
    def _bot(self, equity=43.0):
        cfg = dataclasses.replace(Settings(), dry_run=True, balance_usdt=equity,
                                  max_daily_loss_pct=2.0, kill_bot_only_dd=True)
        b = botmod.TradingBot(cfg, exchange=_Ex())
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=0.0))
        b.equity = b.balance = equity
        return b

    def _open(self, b, sym=SYM, d="LONG", entry=100.0, qty=1.0, sl=90.0, tp=120.0):
        b.portfolio.positions[sym] = Position(sym, d, entry, qty, sl, tp)
        b.managed[sym] = new_trade(sym, d, entry, qty, sl, tp)
        return b.managed[sym]

    def test_config_cap_che_do_bot_only(self):
        self.assertTrue(self._bot().kill.bot_only_dd)
        cfg = dataclasses.replace(Settings(), dry_run=True, kill_bot_only_dd=False)
        self.assertFalse(botmod.TradingBot(cfg, exchange=_Ex()).kill.bot_only_dd)
        self.assertFalse(KillSwitch().bot_only_dd)                        # KillSwitch() tran

    def test_open_bot_pnl(self):
        b = self._bot()
        self.assertEqual(b.open_bot_pnl(), 0.0)
        mt = self._open(b)
        self.assertEqual(b.open_bot_pnl(), 0.0)                           # chua co gia => 0
        b._last_prices[SYM] = 95.0
        self.assertAlmostEqual(b.open_bot_pnl(), -5.0)
        mt.booked_pnl = 2.0
        self.assertAlmostEqual(b.open_bot_pnl(), -3.0)
        self._open(b, "BBB/USDT:USDT", "SHORT", 50.0, 2.0, 55.0, 40.0)
        b._last_prices["BBB/USDT:USDT"] = 52.0
        self.assertAlmostEqual(b.open_bot_pnl(), -3.0 - 4.0)

    def test_open_bot_pnl_vi_the_dong_khong_con_tinh(self):
        b = self._bot()
        self._open(b)
        b._last_prices[SYM] = 95.0
        b._close(SYM, "test")
        self.assertNotIn(SYM, b._last_prices)
        self.assertEqual(b.open_bot_pnl(), 0.0)

    def test_open_bot_pnl_thieu_managed_dung_position(self):
        b = self._bot()
        b.portfolio.positions[SYM] = Position(SYM, "LONG", 100.0, 2.0, 90.0, 120.0)
        b._last_prices[SYM] = 99.0
        self.assertAlmostEqual(b.open_bot_pnl(), -2.0)

    def test_step_trip_khi_lo_dang_mo_vuot_tran(self):
        b = self._bot(43.0)                                                # tran 2% = 0.86 USDT
        self._open(b, qty=1.0, sl=90.0)
        b._last_prices[SYM] = 99.5                                         # -0.5
        with mock.patch.object(botmod, "log_trade", lambda **kw: {}):
            self.assertFalse(b.kill.check(b.balance, bot_open_pnl=b.open_bot_pnl()))
            b._last_prices[SYM] = 99.0                                     # -1.0 = 2.3%
            res = b.step()
        self.assertEqual(res["status"], "KILLED")
        self.assertTrue(b.kill.tripped)
        self.assertEqual(b.portfolio.positions, {})                        # da flatten

    def test_record_exit_dung_equity_va_ghi_pnl_bot(self):
        b = self._bot(43.0)
        mt = self._open(b, qty=0.05, sl=95.0, tp=110.0)
        with mock.patch.object(botmod, "log_trade", lambda **kw: {}):
            err = b._record_exit(SYM, mt, 95.0, "SL")
        self.assertIsNone(err)
        self.assertEqual(b.kill.consec_losses, 1)                          # -0.25 > 0.086
        self.assertLess(b.kill.bot_daily_pnl, -0.24)
        self.assertEqual(b.kill.peak_balance, 43.0)

    def test_record_exit_thieu_equity_dung_balance(self):
        b = self._bot(43.0)
        mt = self._open(b, qty=0.05, sl=95.0, tp=110.0)
        del b.equity
        with mock.patch.object(botmod, "log_trade", lambda **kw: {}):
            b._record_exit(SYM, mt, 95.0, "SL")
        self.assertEqual(b.kill.consec_losses, 1)

    def test_sent_ghi_pnl_that_khong_phai_0(self):
        b = self._bot(1000.0)
        self._open(b, qty=1.0, sl=90.0, tp=120.0)
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=-0.9))
        logged = []
        with mock.patch.object(botmod, "log_trade", lambda **kw: logged.append(kw) or {}), \
             mock.patch.object(b, "_price", return_value=96.0):
            out = b._monitor()
        self.assertEqual(out, {SYM: "SENT"})
        ex = b.last_exits[SYM]
        self.assertEqual(ex["reason"], "SENT")
        self.assertLess(ex["pnl"], -3.9)                                   # ~ -4 - phi
        self.assertLess(ex["r"], 0.0)
        c, = logged
        self.assertEqual((c["reason"], c["won"], c["pnl"]), ("SENT", False, ex["pnl"]))
        self.assertEqual(c["r"], ex["r"])
        self.assertIn("fee", c)
        self.assertNotIn(SYM, b._last_prices)

    def test_sent_lo_that_duoc_turbo_dem_vao_chuoi_o_43_usdt(self):
        """`manage_open_positions` dem SENT (khong qua `_record_exit`) bang pnl THAT."""
        b = self._bot(43.0)
        self._open(b, qty=0.05, sl=90.0, tp=120.0)
        b.cfg = dataclasses.replace(b.cfg, min_notional_usdt=0.0)         # khong phai DUST
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=-0.9))
        cfg = SimpleNamespace(cooldown_sec=0, timeframe="15m", min_notional_usdt=0.0)
        with mock.patch.object(botmod, "log_trade", lambda **kw: {}), \
             mock.patch.object(b, "_price", return_value=95.0), \
             mock.patch.object(TD, "agent_vote_review", lambda *a, **k: None), \
             mock.patch.object(TD, "tg", lambda *a, **k: None), \
             mock.patch.object(TD, "strat_bump", lambda *a, **k: {"n": 1, "wins": 0, "sum_r": 0.0}):
            TD.manage_open_positions(b, cfg, LOG)
        self.assertEqual(b.last_exits[SYM]["reason"], "SENT")
        self.assertEqual(b.kill.consec_losses, 1)
        self.assertLess(b.kill.bot_daily_pnl, -0.24)

    def test_sent_co_lai_ghi_won_true_va_xoa_chuoi_thua(self):
        """SENT khi dang lai >= thr phai ghi won=True, reset consec_losses, cong bot_daily_pnl."""
        b = self._bot(43.0)
        b.kill.consec_losses = 3
        self._open(b, qty=0.5, sl=90.0, tp=120.0)
        b.cfg = dataclasses.replace(b.cfg, min_notional_usdt=0.0)
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=-0.9))
        cfg = SimpleNamespace(cooldown_sec=0, timeframe="15m", min_notional_usdt=0.0)
        logged = []
        with mock.patch.object(botmod, "log_trade", lambda **kw: logged.append(kw) or {}), \
             mock.patch.object(b, "_price", return_value=105.0), \
             mock.patch.object(TD, "agent_vote_review", lambda *a, **k: None), \
             mock.patch.object(TD, "tg", lambda *a, **k: None), \
             mock.patch.object(TD, "strat_bump", lambda *a, **k: {"n": 1, "wins": 1, "sum_r": 0.49}):
            TD.manage_open_positions(b, cfg, LOG)
        self.assertTrue(b.last_exits[SYM]["won"])
        self.assertTrue(logged[0]["won"])
        self.assertGreater(b.last_exits[SYM]["pnl"], 2.0)
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertAlmostEqual(b.kill.bot_daily_pnl, b.last_exits[SYM]["pnl"], places=6)


if __name__ == "__main__":
    unittest.main()
