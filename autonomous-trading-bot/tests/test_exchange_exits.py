"""Test chot B-092 (23/12): lenh do SAN tu dong (SL/TP treo khop) phai duoc ghi CLOSE va
dem vao chuoi thua DUNG 1 LAN — ke ca khi gia da bat lai, hoac san dong luc bot dang tat.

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
import position_sync as PS  # noqa: E402
import reconcile as RC  # noqa: E402
import turbo_demo as TD  # noqa: E402
from config import Settings  # noqa: E402
from portfolio import Position  # noqa: E402
from risk import KillSwitch, load_state, save_state, utc_day  # noqa: E402
from trade_mgmt import new_trade  # noqa: E402

LOG = logging.getLogger("test_b092")
NOON = 1798027200.0            # 23/12/2026 12:00 UTC — xa nua dem de khong lech ngay UTC
A, B, C = "AAA/USDT:USDT", "BBB/USDT:USDT", "CCC/USDT:USDT"


class San:
    """San gia (ONE-WAY nhu TESTNET): vi the + fill, dem lenh dong ma bot gui len."""
    dry_run = False

    def __init__(self):
        self.pos, self.fills, self.px = {}, [], {}
        self.last_error, self.down, self.qty_unknown = "", False, False
        self.close_calls, self.cancelled, self.n_calls = [], [], 0
        self._client = self

    # --- dung canh ---
    def mo(self, sym, d, entry, qty, ts, side="BOTH"):
        self.pos[sym] = [d, qty, entry]
        self._fill(sym, "buy" if d == "LONG" else "sell", qty, entry, ts, side)

    def khop(self, sym, price, ts, qty=None, side="BOTH"):
        """SL/TP treo tren san khop `qty` (mac dinh: het phan con lai)."""
        d, left, _ = self.pos[sym]
        q = left if qty is None else qty
        self._fill(sym, "sell" if d == "LONG" else "buy", q, price, ts, side)
        self.pos[sym][1] = round(left - q, 9)

    def _fill(self, sym, side, qty, price, ts, ps):
        self.fills.append({"symbol": sym, "side": side, "amount": qty, "price": price,
                           "timestamp": int(ts * 1000), "info": {"positionSide": ps}})

    # --- API ma bot goi ---
    def fetch_my_trades(self, sym, since, _limit=None):
        self.n_calls += 1
        return [f for f in self.fills if f["symbol"] == sym and f["timestamp"] >= since]

    def fetch_positions(self, _syms=None):
        self.n_calls += 1
        self.last_error = "timeout" if self.down else ""
        return [] if self.down else [
            {"symbol": s, "side": d.lower(), "contracts": q, "entryPrice": e}
            for s, (d, q, e) in self.pos.items() if q > 0]

    def position_qty(self, sym, direction=None):
        self.n_calls += 1
        if self.down or self.qty_unknown:
            return None
        d, q, _ = self.pos.get(sym, (direction, 0.0, 0))
        return q if d == direction else 0.0

    def close_position(self, sym, _d, _q):
        self.close_calls.append(sym)
        self.pos.pop(sym, None)
        return {"ok": True}

    def cancel_symbol_orders(self, sym):
        self.cancelled.append(sym)
        return {}

    def last_price(self, sym):
        return self.px[sym]

    def quantize_qty(self, _s, q):
        return q

    def stop_tp_orders(self, *_a, **_k):
        return {}

    def fetch_protection(self, sym):
        return {"sl": 1.0, "tp": 1.0}

    def fetch_balance_usdt(self):
        return 5000.0


class _Base(unittest.TestCase):
    def setUp(self):
        self.now = NOON
        self.san = San()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)                      # moi duong dan "logs/..." roi vao thu muc tam
        self.addCleanup(os.chdir, cwd)
        os.makedirs("logs")
        self.journal = "logs/journal.jsonl"
        self.cfg = dataclasses.replace(
            Settings(), dry_run=False, testnet=True, balance_usdt=1000.0, reconcile_journal=True,
            reconcile_min_interval_sec=3600, adopt_positions=True, adopt_external_positions=False,
            adopt_skip_symbols="", kill_monitor_only=True, kill_auto_reset_hours=0.0,
            max_daily_loss_pct=6.0, cooldown_sec=0, risk_state_path="logs/risk_state.json",
            managed_state_path="logs/managed_state.json")
        for p in (mock.patch("time.time", lambda: self.now),
                  mock.patch.object(TD, "save_risk_state", self.luu),
                  mock.patch.object(TD, "tg", lambda *a, **k: None),
                  mock.patch.object(TD, "tg_round", lambda *a, **k: None),
                  mock.patch.object(TD, "agent_vote_review", lambda *a, **k: None),
                  mock.patch.object(TD, "strat_bump", lambda *a, **k: {"n": 1, "wins": 0, "sum_r": 0.0}),
                  mock.patch.object(TD, "_rearm_missing", lambda *a, **k: []),
                  mock.patch.object(TD, "heartbeat", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)

    def luu(self, path, ks):
        """`save_state` that, nhung moc file theo dong ho gia (main() doc moc nay)."""
        ok = save_state(path, ks)
        os.utime(path, (self.now, self.now))
        return ok

    def bot(self):
        b = botmod.TradingBot(self.cfg, exchange=self.san)
        b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=0.0))
        b.equity = 5000.0
        return b

    def mo_lenh(self, b, sym, d="LONG", entry=100.0, qty=0.8, sl=95.0, tp=110.0, px=None):
        """Bot mo 1 lenh: san co vi the + fill, so sach va journal deu ghi."""
        self.san.mo(sym, d, entry, qty, self.now)
        self.san.px[sym] = entry if px is None else px
        b.portfolio.positions[sym] = Position(sym, d, entry, qty, sl, tp)
        b.managed[sym] = new_trade(sym, d, entry, qty, sl, tp)
        b.managed[sym].strategy = "B_BREAKOUT_RETEST"
        journal.log_trade(self.journal, event="OPEN", pair=sym, direction=d, entry=entry,
                          qty=qty, sl=sl, tp=tp, strategy="B_BREAKOUT_RETEST")

    def vong(self, b, sau=200.0):
        """Mot vong cua bot, cach vong truoc `sau` giay."""
        self.now += sau
        return TD.manage_open_positions(b, self.cfg, LOG)

    def closes(self):
        if not os.path.exists(self.journal):
            return []
        with open(self.journal, encoding="utf-8") as f:
            return [r for r in map(json.loads, f) if r["event"] == "CLOSE"]


class TestSanTuDong(_Base):
    def test_river_that_sl_khop_hai_dot_roi_gia_bat_lai(self):
        """So lieu THAT TESTNET 22-23/12: SL khop 32,4 roi 44,5 (cach 10 gio), gia da bat lai."""
        b, sym = self.bot(), "RIVER/USDT:USDT"
        self.mo_lenh(b, sym, "SHORT", 1.017, 76.9, sl=1.069014, tp=0.912972, px=1.02)
        self.now += 5 * 3600
        self.san.khop(sym, 1.072, self.now, qty=19.8)
        self.san.khop(sym, 1.079, self.now, qty=12.6)
        self.assertEqual(self.vong(b, 10 * 3600)["closed"], [])      # san con 44,5 -> chua dong
        t_sl = self.now + 60
        self.san.khop(sym, 1.069, t_sl)
        self.assertEqual(b._monitor(), {}, "gia da bat lai: soi gia khong the thay SL da khop")
        r = self.vong(b)
        self.assertEqual(r["closed"], [sym])
        self.assertEqual(b.kill.consec_losses, 1)
        self.assertNotIn(sym, b.portfolio.positions)
        self.assertNotIn(sym, b.managed)
        c, = self.closes()
        self.assertEqual((c["reason"], c["won"], c["exit_src"]), ("SL", False, "exchange"))
        self.assertAlmostEqual(c["exit_price"], 1.07141, places=4)
        self.assertAlmostEqual(c["ts"], t_sl, places=2)
        self.assertAlmostEqual(c["pnl"], -4.26, places=1)
        self.assertEqual(self.san.close_calls, [], "san da dong thi khong gui lenh dong nua")
        self.assertEqual(self.san.cancelled, [sym], "phai huy chan TP con lai")
        self.vong(b)
        self.assertEqual((b.kill.consec_losses, len(self.closes())), (1, 1))

    def test_nam_lenh_thua_lien_tiep_do_san_dong_thi_trip_va_dong_het(self):
        b = self.bot()
        self.mo_lenh(b, C)                                           # lenh nay van dang mo
        for i in range(1, 6):
            s = f"X{i}/USDT:USDT"
            self.mo_lenh(b, s)
            self.san.khop(s, 95.0, self.now + 30)
            r = self.vong(b)
            self.assertEqual(b.kill.consec_losses, i)
            self.assertEqual(bool(r["fatal"]), i == 5)
        self.assertTrue(b.kill.tripped)
        self.assertEqual(b.portfolio.positions, {})
        self.assertEqual(self.san.close_calls, [C])

    def test_hai_lenh_cung_vong_ma_lenh_dau_lam_trip(self):
        """Lenh sau van ghi dung gia san khop (khong thanh FLATTEN) va khong bi gui lenh dong."""
        b = self.bot()
        b.kill.consec_losses = 4
        for s in (A, B, C):
            self.mo_lenh(b, s)
        self.san.khop(B, 94.9, self.now + 40)
        self.san.khop(A, 95.0, self.now + 30)
        self.assertTrue(self.vong(b)["fatal"])
        self.assertTrue(b.kill.tripped)
        rows = {r["pair"]: r for r in self.closes()}
        self.assertEqual([rows[s]["reason"] for s in (A, B, C)], ["SL", "SL", "FLATTEN"])
        self.assertAlmostEqual(rows[B]["exit_price"], 94.9)
        self.assertEqual(self.san.close_calls, [C])

    def test_ghi_so_loi_thi_khong_lam_sap_vong_lap(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.san.khop(A, 95.0, self.now + 30)
        with mock.patch.object(b, "_record_exit", side_effect=ValueError("x")), \
             self.assertLogs("test_b092", "ERROR"):
            self.assertIsNone(self.vong(b)["fatal"])
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertIn(A, b.portfolio.positions)
        self.vong(b)
        self.assertEqual((b.kill.consec_losses, len(self.closes())), (1, 1))

    def test_tp_khop_tren_san_xoa_chuoi_thua(self):
        b = self.bot()
        b.kill.consec_losses = 3
        self.mo_lenh(b, A)
        self.san.khop(A, 110.0, self.now + 30)
        self.vong(b)
        self.assertEqual(b.kill.consec_losses, 0)
        self.assertEqual((self.closes()[0]["reason"], self.closes()[0]["won"]), ("TP", True))

    def test_hai_lenh_san_dong_cung_vong_dem_theo_gio_khop(self):
        for gia_a, gia_b, chuoi in ((95.0, 110.0, 0), (110.0, 95.0, 1)):
            b = self.bot()
            b.kill.consec_losses = 3
            self.mo_lenh(b, B)                                       # B vao so truoc, khop SAU
            self.mo_lenh(b, A)
            self.san.khop(A, gia_a, self.now + 30)
            self.san.khop(B, gia_b, self.now + 60)
            self.vong(b)
            self.assertEqual(b.kill.consec_losses, chuoi)

    def test_dem_dung_thu_tu_thoi_gian(self):
        """San chot LAI truoc, sau do bot tu dong LO trong cung vong -> chuoi thua = 1."""
        b = self.bot()
        self.mo_lenh(b, A)
        self.mo_lenh(b, B, px=94.0)                                  # bot tu thay cham SL
        self.san.khop(A, 110.0, self.now + 30)
        self.vong(b)
        self.assertEqual(b.kill.consec_losses, 1)

    def test_dong_tay_co_lai_khong_bi_tinh_la_thua(self):
        b = self.bot()
        b.kill.consec_losses = 2
        self.mo_lenh(b, A)
        self.san.khop(A, 104.0, self.now + 30)                       # giua SL va TP
        self.vong(b)
        self.assertEqual((self.closes()[0]["reason"], b.kill.consec_losses), ("CLOSE", 0))

    def test_san_loi_hoac_chua_chac_thi_giu_nguyen(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.vong(b)
        self.san.down, truoc = True, self.san.n_calls                # API loi tra danh sach RONG
        self.vong(b)
        self.assertEqual(self.san.n_calls, truoc + 1, "san dang loi thi khong goi don dap them")
        self.san.down, self.san.qty_unknown = False, True
        self.san.khop(A, 95.0, self.now + 30)
        self.vong(b)                                                 # khong xac nhan duoc qty = 0
        self.assertIn(A, b.portfolio.positions)
        self.assertEqual((b.kill.consec_losses, self.closes()), (0, []))
        self.san.qty_unknown = False
        self.vong(b)
        self.assertEqual((b.kill.consec_losses, len(self.closes())), (1, 1))

    def test_chua_du_fill_thi_cho_roi_dem_mot_lan(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.vong(b)
        self.san.khop(A, 95.0, self.now + 30, qty=0.5)
        self.san.khop(A, 94.0, self.now + 31)
        tre = self.san.fills[-2:]                                    # san tra fill tre, tung phan
        for co in ([], tre[:1]):
            self.san.fills = self.san.fills[:1] + co
            self.vong(b)
            self.assertIn(A, b.portfolio.positions)
        self.san.fills = self.san.fills[:1] + tre
        self.vong(b)
        self.assertEqual((b.kill.consec_losses, len(self.closes())), (1, 1))
        self.assertAlmostEqual(self.closes()[0]["exit_price"], (0.5 * 95 + 0.3 * 94) / 0.8, places=6)

    def test_co_fill_nhung_san_chua_xac_nhan_qty_0_thi_giu(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.san.khop(A, 95.0, self.now + 30)
        for qty in (None, 0.8):                                      # khong doc duoc / van bao con
            with mock.patch.object(self.san, "position_qty", lambda *a, **k: qty):
                self.vong(b)
            self.assertIn(A, b.portfolio.positions)

    def test_khong_lay_nham_fill_cua_lenh_cu(self):
        b = self.bot()
        self.san.mo(A, "LONG", 100.0, 0.8, self.now - 7200)
        self.san.khop(A, 110.0, self.now - 3600)                     # lenh CU cung cap, cung qty
        self.mo_lenh(b, A)
        self.vong(b)
        self.san.pos[A][1] = 0.0                                     # vua dong, fill chua hien
        self.san.fills = [f for f in self.san.fills if f["timestamp"] <= (NOON - 3600) * 1000]
        self.vong(b)
        self.assertEqual(self.closes(), [])
        self.assertIn(A, b.portfolio.positions)

    def test_da_chot_mot_phan_thi_chi_tinh_gia_phan_con_lai(self):
        b = self.bot()
        self.mo_lenh(b, A, px=105.0)
        mt = b.managed[A]
        mt.qty, mt.partial_done, mt.booked_pnl, mt.sl = 0.4, True, 2.0, 100.0
        self.san.khop(A, 105.0, self.now + 30, qty=0.4)
        self.vong(b)
        self.san.khop(A, 100.0, self.now + 30)
        self.vong(b)
        c, = self.closes()
        self.assertAlmostEqual(c["exit_price"], 100.0)
        self.assertTrue(c["won"])
        self.assertEqual(b.kill.consec_losses, 0)

    def test_adopt_da_ha_qty_van_tinh_du_khoi_luong_goc(self):
        """SL khop do roi bot restart: `qty` theo san con 0,3 nhung lenh that lo tren 0,8."""
        b = self.bot()
        self.mo_lenh(b, A)
        self.san.khop(A, 95.0, self.now + 10, qty=0.5)
        b.managed[A].qty = b.portfolio.positions[A].qty = 0.3
        self.vong(b)
        self.san.khop(A, 95.0, self.now + 10)
        self.vong(b)
        self.assertAlmostEqual(self.closes()[0]["pnl"], -4.08, places=2)

    def test_hedge_bo_qua_fill_cua_phia_kia(self):
        self.san._fill(A, "sell", 0.8, 90.0, self.now, "SHORT")
        self.assertIsNone(PS.exit_fill(self.san, A, "LONG", 0.8, self.now - 60))
        self.san._fill(A, "sell", 0.8, 95.0, self.now, "LONG")
        self.assertAlmostEqual(PS.exit_fill(self.san, A, "LONG", 0.8, self.now - 60)["price"], 95.0)

    def test_dry_run_khong_goi_san(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.assertEqual(PS.settle_vanished(b, SimpleNamespace(dry_run=True), LOG), {})
        self.assertEqual(self.san.n_calls, 0)


class TestGhiBuCoDem(_Base):
    def _row(self, phut, pnl, won=False, sym=A):
        return {"event": "CLOSE", "pair": sym, "direction": "LONG", "qty": 1.0, "reason": "SL",
                "ts": NOON - 60.0 * phut, "pnl": pnl, "won": won}

    def _dem(self, rows, co_san=(), consec=0):
        for r in list(co_san) + list(rows):
            journal.log_trade(self.journal, **r)
        b = self.bot()
        b.kill.consec_losses = consec
        self.con_cho = TD.count_recovered(b, self.cfg, LOG, rows)
        return b

    def test_lenh_thua_ghi_bu_duoc_dem_va_luu(self):
        b = self._dem([self._row(30, -4.0), self._row(20, -4.0, sym=B)], consec=1)
        self.assertEqual((b.kill.consec_losses, self.con_cho), (3, []))
        self.assertEqual(load_state(self.cfg.risk_state_path, KillSwitch()).consec_losses, 3)

    def test_lo_nho_hoac_ngay_khac_thi_khong_dem(self):
        b = self._dem([self._row(20, -0.1), self._row(13 * 60, -4.0, sym=B)])
        self.assertEqual(b.kill.consec_losses, 0)

    def test_chua_sang_ngay_moi_thi_cho(self):
        rows = [self._row(20, -4.0)]
        b = self.bot()
        b.kill.day = "2026-12-22"
        self.assertEqual(TD.count_recovered(b, self.cfg, LOG, rows), rows)
        self.assertEqual(b.kill.consec_losses, 0)

    def test_dung_thu_tu_voi_lenh_da_ghi(self):
        thang = self._row(20, 5.0, won=True, sym=C)
        b = self._dem([self._row(30, -4.0)], co_san=[thang])
        self.assertEqual(b.kill.consec_losses, 0, "lo TRUOC lenh thang khong thuoc chuoi hien tai")
        os.remove(self.journal)
        b = self._dem([thang], co_san=[self._row(30, -4.0), self._row(10, -4.0, sym=B)], consec=2)
        self.assertEqual(b.kill.consec_losses, 1, "lenh thang chi xoa lan thua TRUOC no")
        os.remove(self.journal)
        b = self._dem([thang], co_san=[self._row(10, -4.0, sym=B)], consec=0)
        self.assertEqual(b.kill.consec_losses, 0, "vua reset: lenh thang khong duoc lam chuoi TANG")

    def test_lenh_thang_cung_ghi_bu_thi_cat_chuoi(self):
        """Thuc te: lo, THANG, lo x4 -> chuoi = 4, khong duoc trip oan."""
        sau = [self._row(m, -4.0, sym=f"S{m}/USDT:USDT") for m in (15, 10, 8, 5)]
        b = self._dem([self._row(30, -4.0), self._row(20, 5.0, won=True, sym=B)],
                      co_san=sau, consec=4)
        self.assertEqual((b.kill.consec_losses, b.kill.tripped), (4, False))

    def test_du_nam_lenh_thi_trip_dong_het_va_luu(self):
        rows = [self._row(30, -4.0)]
        journal.log_trade(self.journal, **rows[0])
        b = self.bot()
        b.kill.consec_losses = 4
        self.mo_lenh(b, C)
        TD.count_recovered(b, self.cfg, LOG, rows)
        self.assertTrue(load_state(self.cfg.risk_state_path, KillSwitch()).tripped)
        self.assertEqual(self.san.close_calls, [C])

    def test_reconcile_theo_cap_bo_qua_throttle_va_khong_ghi_lap(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.san.khop(A, 95.0, self.now + 600)
        self.now += 900
        RC._save_state({"last_run": self.now - 60})
        self.assertIn("skipped", RC.reconcile(self.cfg, self.san))
        rep = RC.reconcile(self.cfg, self.san, symbols=[A])
        self.assertEqual([r["pair"] for r in rep["rows"]], [A])
        self.assertEqual(RC._load_state()["last_run"], self.now - 60, "khong hoan lan quet day du")
        self.assertEqual(RC.reconcile(self.cfg, self.san, symbols=[A])["rows"], [])
        self.assertEqual(len(self.closes()), 1)

    def test_da_ghi_luc_chay_thi_reconcile_khong_ghi_lai(self):
        b = self.bot()
        self.mo_lenh(b, A)
        self.san.khop(A, 95.0, self.now + 30)
        self.vong(b)
        self.now += 7200
        self.assertEqual(RC.reconcile(self.cfg, self.san)["written"], 0)
        self.assertEqual(len(self.closes()), 1)

    def test_recover_stale_chi_chay_khi_can(self):
        goi = []
        with mock.patch.object(TD, "reconcile_journal", lambda *a, **k: goi.append(k["symbols"]) or {}):
            TD.recover_stale(self.cfg, self.san, LOG, {"stale": []})
            TD.recover_stale(self.cfg, self.san, LOG, None)
            TD.recover_stale(dataclasses.replace(self.cfg, dry_run=True), self.san, LOG, {"stale": [A]})
            self.assertEqual(goi, [])
            TD.recover_stale(self.cfg, self.san, LOG, {"stale": [B, A]})
        self.assertEqual(goi, [[A, B]])


class TestCaVongLapChinh(_Base):
    """Chay `turbo_demo.main()` that (san gia) — chot phan NOI DAY, khong chi tung ham."""

    class _Dung(Exception):
        pass

    def chay_main(self, vong=1, moi_vong=lambda i: None, khi_ngu=lambda: None):
        self.mo_moi = []

        def turbo_round(_bot):
            self.mo_moi.append(self.now)
            moi_vong(len(self.mo_moi))
            return []

        def ngu(_s=0):
            self.now += 200.0
            khi_ngu()
            self.dem_ngu = getattr(self, "dem_ngu", 0) + 1
            if self.dem_ngu > 60:
                raise self._Dung

        real = botmod.TradingBot

        def tao(*a, **k):
            self.b = real(*a, **k)
            self.b.sentiment = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(score=0.0))
            return self.b

        with mock.patch.object(TD, "Settings", lambda: self.cfg), \
             mock.patch.object(TD, "BinanceFutures", lambda *a, **k: self.san), \
             mock.patch.object(TD, "TradingBot", tao), \
             mock.patch.object(TD, "active_symbols", lambda _c: (A, B, C)), \
             mock.patch.object(TD, "turbo_round", turbo_round), \
             mock.patch.object(TD, "api_ban_until", lambda *a, **k: 0.0), \
             mock.patch.object(TD.socket, "setdefaulttimeout", lambda *_a: None), \
             mock.patch("time.sleep", ngu), \
             mock.patch.dict(os.environ, {"ADOPT_EVERY_ROUNDS": "2"}), \
             mock.patch.object(sys, "argv", ["turbo_demo.py", "--rounds", str(vong)]):
            try:
                TD.main()
            except self._Dung:
                pass
        return load_state(self.cfg.risk_state_path, KillSwitch())

    def bot_tat_giua_chung(self, consec=0, co_state=True, trip=""):
        """Bot dang giu A thi bi tat; san khop SL cua A trong luc bot tat, roi bot bat lai."""
        b = self.bot()
        self.mo_lenh(b, A)
        TD.ms_save(self.cfg.managed_state_path, b)
        b.kill.consec_losses = consec
        if trip:
            b.kill.trip(trip)
        if co_state:
            self.luu(self.cfg.risk_state_path, b.kill)
        RC._save_state({"last_run": self.now})                       # reconcile vua chay -> bi throttle
        self.san.khop(A, 95.0, self.now + 60)
        self.now += 300

    def test_san_dong_luc_bot_tat_van_duoc_dem_mot_lan(self):
        self.bot_tat_giua_chung(consec=1)
        self.assertEqual(self.chay_main().consec_losses, 2)
        self.assertEqual(self.chay_main().consec_losses, 2, "bat lai lan nua khong duoc dem lap")
        self.assertEqual(len(self.closes()), 1)

    def test_lenh_thu_nam_luc_bot_tat_thi_khong_mo_lenh_moi(self):
        self.bot_tat_giua_chung(consec=4)
        self.assertTrue(self.chay_main().tripped)
        self.assertEqual(self.mo_moi, [])

    def test_vua_reset_thi_khong_dem_lai_lenh_cu(self):
        self.bot_tat_giua_chung(co_state=False)
        ks = self.chay_main()
        self.assertEqual((ks.consec_losses, len(self.closes())), (0, 1))

    def test_bi_ngat_thi_mot_gio_sau_tu_go_va_giao_dich_lai(self):
        """(28/12, B-115) Ca chuoi that: khoi dong khi dang ngat -> cho du gio -> go -> quet lai."""
        self.cfg = dataclasses.replace(self.cfg, kill_auto_reset_hours=1.0)
        b, ngat = self.bot(), self.now
        b.kill.trip("5 consecutive losses (test)")
        self.luu(self.cfg.risk_state_path, b.kill)
        ks = self.chay_main(vong=3)
        self.assertEqual((ks.tripped, ks.auto_reset_count, ks.start_equity), (False, 1, 5000.0))
        self.assertEqual(len(self.mo_moi), 3)
        self.assertGreaterEqual(self.mo_moi[0] - ngat, 3600.0)

    def test_luc_bat_len_khong_doc_duoc_von_thi_vong_chinh_dat_moc(self):
        """(28/12, B-117) Moc lo ngay = von that (5000), khong phai BALANCE_USDT; co lenh van bi tran 1000."""
        doc = iter([None])
        self.san.fetch_balance_usdt = lambda: next(doc, 5000.0)
        self.assertEqual(self.chay_main().start_equity, 5000.0)
        self.assertEqual((self.b.equity, self.b.balance), (5000.0, 1000.0))

    def test_reset_khi_dang_chi_theo_doi_thi_khong_dem_lenh_cu(self):
        self.bot_tat_giua_chung(consec=1, trip="daily loss")
        RC._save_state({})                                           # lan nay reconcile duoc chay

        def reset():
            # (B-121) mot luot nghi nay la nhieu lan ngu ngan -> chi reset 1 lan
            if self.b.kill.tripped and os.path.exists(self.cfg.risk_state_path):
                os.remove(self.cfg.risk_state_path)                  # `python risk.py --reset`
        ks = self.chay_main(vong=2, khi_ngu=reset)
        self.assertEqual(len(self.closes()), 1)
        self.assertTrue(self.mo_moi, "bot phai trade lai sau khi reset")
        self.assertLessEqual(ks.consec_losses, 1)

    def test_nguoi_van_hanh_ghi_bu_bang_tay_luc_bot_tat_van_duoc_dem(self):
        self.bot_tat_giua_chung(consec=1)
        self.assertEqual(RC.reconcile(self.cfg, self.san, symbols=[A])["written"], 1)
        self.now += 60
        self.assertEqual(self.chay_main().consec_losses, 2)
        self.assertEqual(self.chay_main().consec_losses, 2)

    def test_bi_tat_sau_khi_ghi_bu_ma_chua_kip_dem(self):
        self.bot_tat_giua_chung(consec=1)
        that = TD.recover_stale

        def sau_1_giay(*a, **k):                                     # dong ho that luon troi
            self.now += 1
            return that(*a, **k)
        with mock.patch.object(TD, "recover_stale", sau_1_giay), \
             mock.patch.object(TD, "count_recovered", side_effect=KeyboardInterrupt), \
             self.assertRaises(KeyboardInterrupt):
            self.chay_main()
        self.assertEqual(len(self.closes()), 1)                      # da ghi, chua dem
        self.now += 60
        self.assertEqual(self.chay_main().consec_losses, 2)

    def test_san_dong_giua_luc_quet_ngay_truoc_vong_adopt(self):
        """Khong kip qua `settle_vanished`: ADOPT dinh ky (vong 2) don mat -> dem NGAY vong do."""
        b = self.bot()
        self.mo_lenh(b, A)
        TD.ms_save(self.cfg.managed_state_path, b)
        self.luu(self.cfg.risk_state_path, b.kill)
        self.now += 60

        def giua_vong(i):
            if i == 2:
                self.now += 30
                self.san.khop(A, 95.0, self.now)
        self.assertEqual(self.chay_main(vong=2, moi_vong=giua_vong).consec_losses, 1)
        self.assertEqual(len(self.closes()), 1)

    def test_bi_tat_giua_vong_quet_khong_quen_lenh_thua(self):
        b = self.bot()
        self.mo_lenh(b, A)
        TD.ms_save(self.cfg.managed_state_path, b)
        self.luu(self.cfg.risk_state_path, b.kill)
        self.now += 60

        def giua_vong(i):
            if i == 1:
                self.san.khop(A, 95.0, self.now)
            if i == 2:
                raise KeyboardInterrupt                              # taskkill giua luc quet

        with self.assertRaises(KeyboardInterrupt):
            self.chay_main(vong=3, moi_vong=giua_vong)
        self.assertEqual(load_state(self.cfg.risk_state_path, KillSwitch()).consec_losses, 1)


if __name__ == "__main__":
    unittest.main()
