"""Unit tests cho trade_mgmt / strategy / backtest (bo sung 2025).

Dung unittest.TestCase cho dong bo voi tests/test_bot.py.
"""
import os
import sys
import tempfile
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest import VARIANTS, build_signals, simulate, stats, verdict  # noqa: E402
from strategy import bump, classify_strategy, report  # noqa: E402
from trade_mgmt import (COST_ROUNDTRIP_PCT, FEE_ROUNDTRIP_PCT,  # noqa: E402
                        SLIPPAGE_PCT, dust_notional, manage, manage_trade, new_trade,
                        r_multiple, trade_result)
import trade_mgmt as TM  # noqa: E402  (B-031: test chan R rac)


def _df(n=300, drift=0.0015, vol=0.004):
    """Sinh du lieu OHLCV gia lap co xu huong (seeded -> deterministic)."""
    import random
    random.seed(7)
    px = 100.0
    rows = []
    for i in range(n):
        px *= (1 + drift + random.uniform(-vol, vol))
        rows.append({"ts": pd.Timestamp("2025-01-01") + pd.Timedelta(minutes=5 * i),
                     "open": px * 0.999, "high": px * (1 + vol),
                     "low": px * (1 - vol), "close": px,
                     "volume": 100 + random.random() * 50})
    return pd.DataFrame(rows)


class TestTradeMgmt(unittest.TestCase):
    def test_r_multiple_basic(self):
        self.assertAlmostEqual(r_multiple("LONG", 100, 98, 104), 2.0, places=9)
        self.assertAlmostEqual(r_multiple("SHORT", 100, 102, 96), 2.0, places=9)
        self.assertEqual(r_multiple("LONG", 100, 100, 105), 0.0)

    def test_hold_when_inside_range(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        self.assertEqual(manage(t, 100.5, 2.0)["action"], "HOLD")

    def test_partial_and_breakeven_at_1r(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        mg = manage(t, 102.0, 2.0)
        self.assertEqual(mg["action"], "PARTIAL")
        self.assertAlmostEqual(mg["close_qty"], 0.5, places=9)
        self.assertGreater(mg["new_sl"], 100.0)      # SL ve hoa von + phi
        self.assertTrue(t.partial_done and t.be_done)

    def test_partial_win_still_counts_won(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        manage(t, 102.0, 2.0)                        # chot 1 nua tai 1R
        res = trade_result(t, "SL", 100.05)          # phan con lai bi day ve BE
        self.assertTrue(res["won"])
        self.assertGreater(res["pnl"], 0)
        self.assertTrue(res["partial_done"])

    def test_dust_notional(self):
        self.assertFalse(dust_notional(1.0, 100.0, 0))        # 0 = khong kiem tra
        self.assertFalse(dust_notional(1.0, 100.0, 5))        # 100 >= 5 -> OK
        self.assertTrue(dust_notional(0.01, 100.0, 5))        # 1 < 5 -> bui
        self.assertFalse(dust_notional(0.0, 100.0, 5))
        self.assertFalse(dust_notional("x", 100.0, 5))        # du lieu xau -> khong chan

    def test_bo_qua_partial_khi_phan_con_lai_la_bui(self):
        """(13/10) San TU CHOI dong vi the bui (HEDGE khong dung reduceOnly) ->
        neu van chot mot phan thi phan con lai thanh vi the mo coi tren san.
        Vi the: phan con lai < minNotional thi BO QUA partial."""
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)     # 1 x 100 = $100
        mg = manage(t, 102.0, 2.0, min_notional=80.0)         # con 0.5 x 102 = $51 < 80
        self.assertNotEqual(mg["action"], "PARTIAL")
        self.assertFalse(t.partial_done, "khong duoc danh dau da chot mot phan")
        self.assertAlmostEqual(t.qty, 1.0, places=9, msg="giu nguyen vi the")

    def test_van_chot_partial_khi_phan_con_lai_du_lon(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        mg = manage(t, 102.0, 2.0, min_notional=5.0)          # con $51 >= 5 -> chot
        self.assertEqual(mg["action"], "PARTIAL")
        self.assertTrue(t.partial_done)

    def test_exit_sl_before_tp(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        self.assertEqual(manage(t, 97.5, 2.0)["action"], "EXIT_SL")
        t2 = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        self.assertEqual(manage(t2, 106.5, 2.0)["action"], "EXIT_TP")

    def test_exit_sl_tp_short(self):
        t = new_trade("ETHUSDT", "SHORT", 100, 2, 102, 96)
        self.assertEqual(manage(t, 102.5, 2.0)["action"], "EXIT_SL")
        t2 = new_trade("ETHUSDT", "SHORT", 100, 2, 102, 96)
        self.assertEqual(manage(t2, 95.5, 2.0)["action"], "EXIT_TP")

    def test_trailing_after_partial(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 120)
        manage(t, 102.5, 2.0)                        # partial + BE
        sl_before = t.sl
        mg = manage(t, 105.0, 2.0, trail_atr_mult=1.0)
        self.assertEqual(mg["action"], "TRAIL")
        self.assertGreater(t.sl, sl_before)
        self.assertAlmostEqual(t.sl, 103.0, places=9)

    def test_breakeven_without_partial(self):
        t = new_trade("SOLUSDT", "SHORT", 100, 1, 103, 90)
        mg = manage(t, 96.5, 3.0, partial_at_r=0.0, be_at_r=1.0)
        self.assertEqual(mg["action"], "BE")
        self.assertLess(t.sl, 100.0)
        self.assertGreaterEqual(t.sl, 99.8)

    def test_manage_trade_reads_env(self):
        t = new_trade("BTCUSDT", "LONG", 100, 1, 98, 106)
        mg = manage_trade(t, 101.0, 2.0,
                          env={"PARTIAL_AT_R": "0.5", "PARTIAL_PCT": "0.5",
                               "BE_AT_R": "0.5", "TRAIL_ATR_MULT": "1.0"})
        self.assertEqual(mg["action"], "PARTIAL")

    def test_partial_chay_lai_khong_duoc_dong_het_vi_the(self):
        """P0-fix 01/10: neu flag partial bi mat (state cu/restart) thi lan chot thu 2
        PHAI tinh tren qty CON LAI — ban cu dung `init_qty * pct` -> dong not 100%
        (XRP/SOL/AVAX bi dong oan luc 19:53, journal thieu CLOSE -> `n` ket 46/50).
        """
        t = new_trade("SOLUSDT", "SHORT", 117.66, 14.15, 118.3667, 115.89325)
        kw = {"partial_at_r": 0.3, "partial_pct": 0.5, "be_at_r": 0.3}
        mg1 = manage(t, 117.2, 1.0, **kw)            # ~0.65R -> chot 50%
        self.assertEqual(mg1["action"], "PARTIAL")
        self.assertAlmostEqual(mg1["close_qty"], 7.075, places=6)
        self.assertAlmostEqual(t.qty, 7.075, places=6)
        # gia lap state bi mat flag nhung qty con lai dung (dung nhu sau restart)
        t.partial_done = False
        qty_before = t.qty
        mg2 = manage(t, 117.2, 1.0, **kw)
        self.assertEqual(mg2["action"], "PARTIAL")
        self.assertLess(mg2["close_qty"], qty_before,
                        "khong duoc dong het phan con lai")
        self.assertAlmostEqual(mg2["close_qty"], 3.5375, places=6)

    def test_trade_result_pnl_signs(self):
        win = new_trade("XRPUSDT", "LONG", 1.0, 1000, 0.98, 1.04)
        r1 = trade_result(win, "TP", 1.04)
        self.assertGreater(r1["pnl"], 0)
        self.assertTrue(r1["won"])
        loss = new_trade("XRPUSDT", "LONG", 1.0, 1000, 0.98, 1.04)
        r2 = trade_result(loss, "SL", 0.98)
        self.assertLess(r2["pnl"], 0)
        self.assertFalse(r2["won"])
        # B-085: SL 2% + phi 0,1% notional = 0,05R ⇒ -1,05R (khong phai -1,0R)
        self.assertAlmostEqual(r2["r"], -1.05, places=4)

    def test_slippage_mac_dinh_LA_KHONG_doi_so_that(self):
        """(26/10) Slippage chi danh cho MO PHONG: mac dinh 0.0 ⇒ so that giu nguyen."""
        t = new_trade("XRPUSDT", "LONG", 1.0, 1000, 0.98, 1.04)
        r = trade_result(t, "TP", 1.04)
        self.assertEqual(r["slippage"], 0.0)
        # B-085: phi = 0,1% x notional 1000 = 1,0 USDT (truoc day tinh 0,1% cua LAI = 0,04)
        self.assertAlmostEqual(r["pnl"], 40.0 - 1.0, places=6)
        self.assertAlmostEqual(r["fee"], 1000 * FEE_ROUNDTRIP_PCT, places=6)

    def test_slippage_tru_dung_2_chieu_nhan_notional(self):
        t = new_trade("XRPUSDT", "LONG", 1.0, 1000, 0.98, 1.04)
        r = trade_result(t, "TP", 1.04, slippage_pct=0.0002)
        # notional = qty 1000 x entry 1.0 = 1000; chi phi = 2 x 0.0002 x 1000 = 0.4
        self.assertAlmostEqual(r["slippage"], 0.4, places=6)
        base = 1000 * 0.04 - 1000 * FEE_ROUNDTRIP_PCT      # B-085: phi tren notional
        self.assertAlmostEqual(r["pnl"], base - 0.4, places=6)
        # 1R = |entry - sl| x qty = 0.02 x 1000 = 20 => slippage lam R giam 0.02
        self.assertAlmostEqual(r["r"], (base - 0.4) / 20.0, places=4)

    def test_chi_phi_vong_bang_phi_cong_slippage_2_chieu(self):
        self.assertAlmostEqual(COST_ROUNDTRIP_PCT, FEE_ROUNDTRIP_PCT + 2 * SLIPPAGE_PCT,
                               places=9)


class TestStrategy(unittest.TestCase):
    def test_classify_trend_pullback(self):
        self.assertEqual(
            classify_strategy("LONG", regime="UPTREND", struct=1.0, htf=1, rsi=55),
            "A_TREND_PULLBACK")

    def test_classify_breakout_retest(self):
        self.assertEqual(
            classify_strategy("SHORT", regime="UPTREND", bos="BOS_DOWN",
                              retest=True, struct=-1.0, rsi=45),
            "B_BREAKOUT_RETEST")

    def test_classify_liq_sweep(self):
        self.assertEqual(
            classify_strategy("LONG", sweep=True, sweep_bias=0.6, struct=0.5),
            "C_LIQ_SWEEP_RECLAIM")

    def test_classify_range_reversal(self):
        self.assertEqual(
            classify_strategy("LONG", regime="SIDEWAY", near_sr="S",
                              pattern_bias=0.7, rsi=38),
            "D_RANGE_REVERSAL")

    def test_none_when_no_context(self):
        self.assertEqual(classify_strategy("LONG", regime="UPTREND",
                                            struct=-1.0, htf=-1, rsi=80), "NONE")

    def test_stats_roundtrip(self):
        p = os.path.join(tempfile.mkdtemp(), "st.json")
        bump("A_TREND_PULLBACK", True, 2.0, p)
        bump("A_TREND_PULLBACK", False, -1.0, p)
        rep = report(p)
        self.assertEqual(rep["A_TREND_PULLBACK"]["n"], 2)
        self.assertAlmostEqual(rep["A_TREND_PULLBACK"]["wr"], 0.5, places=9)
        self.assertAlmostEqual(rep["A_TREND_PULLBACK"]["avgR"], 0.5, places=9)


class TestBacktest(unittest.TestCase):
    def test_build_signals_generates_entries(self):
        df = _df(320, drift=0.002)
        sigs = build_signals(df, min_alpha=0.02, warmup=210)
        self.assertIsInstance(sigs, list)
        for s in sigs:
            self.assertIn(s["direction"], ("LONG", "SHORT"))
            self.assertGreaterEqual(s["atr"], 0.0)
            self.assertLess(s["i"], len(df) - 1)

    def test_simulate_variants_and_stats(self):
        df = _df(420, drift=0.002)
        sigs = [dict(x, symbol="BTCUSDT")
                for x in build_signals(df, min_alpha=0.02)]
        self.assertTrue(sigs, "can co tin hieu de test")
        res = {name: simulate(df, sigs, cfg, balance0=1000.0)
               for name, cfg in VARIANTS.items()}
        for name, r in res.items():
            st = r["stats"]
            self.assertEqual(st["n"], len(r["trades"]))
            self.assertGreaterEqual(st["wr"], 0.0)
            self.assertLessEqual(st["wr"], 1.0)
            self.assertGreaterEqual(st["max_dd_pct"], 0.0)
        self.assertGreater(res["V0_baseline_1.5_3"]["stats"]["n"], 0)
        self.assertGreater(res["V2_partial_be_trail"]["stats"]["n"], 0)

    def test_manage_never_worse_than_baseline(self):
        """Partial+BE khong the lam expectancy te hon baseline rat nhieu."""
        df = _df(500, drift=0.002)
        sigs = [dict(x, symbol="BTCUSDT")
                for x in build_signals(df, min_alpha=0.02)]
        if not sigs:
            self.skipTest("khong co tin hieu")
        base = simulate(df, sigs, VARIANTS["V0_baseline_1.5_3"])["stats"]
        mgd = simulate(df, sigs, VARIANTS["V2_partial_be_trail"])["stats"]
        self.assertGreaterEqual(mgd["wr"], base["wr"] - 1e-9)

    def test_stats_and_verdict(self):
        trades = []
        for _ in range(20):
            trades.append({"pnl": 2.0, "r": 2.0, "direction": "LONG",
                           "symbol": "BTCUSDT", "strategy": "A_TREND_PULLBACK",
                           "regime": "UPTREND"})
            trades.append({"pnl": -1.0, "r": -1.0, "direction": "SHORT",
                           "symbol": "ETHUSDT", "strategy": "B_BREAKOUT_RETEST",
                           "regime": "SIDEWAY"})
        st = stats(trades, [1000, 1020, 1000], 1000.0)
        self.assertEqual(st["n"], 40)
        self.assertAlmostEqual(st["wr"], 0.5, places=9)
        self.assertGreater(st["exp_r"], 0)
        self.assertEqual(st["streak_loss"], 1)
        self.assertIn("A_TREND_PULLBACK", st["by_strategy"])
        self.assertIn(verdict(st), ("PASS", "FAIL"))
        self.assertEqual(verdict({"n": 5}), "REVIEW (<30 lenh)")

    def test_stats_empty(self):
        st = stats([], [1000.0], 1000.0)
        self.assertEqual(st["n"], 0)
        self.assertEqual(verdict(st), "REVIEW (<30 lenh)")


class TestChanRRacB031(unittest.TestCase):
    """(28/10) B-031: khoảng cách 1R không hợp lệ ⇒ R phải là 0.0 + `r_valid=False`.

    Vì sao: `dist = abs(entry - initial_sl) or 1e-12` biến SL-bị-dời-sát-entry thành mẫu số
    1e-12 ⇒ R nổ tung (đo thật: `r=793.07`, `mfe_r=802.36`); `mfe_r` nổ còn **kích hoạt
    chốt-một-phần/hòa vốn ngay lập tức** ⇒ đóng lệnh oan. Các nơi thống kê phải LOẠI bản ghi này.
    """

    def test_risk_distance_ok(self):
        self.assertTrue(TM.risk_distance_ok(100.0, 96.0))
        self.assertTrue(TM.risk_distance_ok(100.0, 100.5))
        self.assertFalse(TM.risk_distance_ok(100.0, 100.0), "SL trung entry = khong co 1R")
        self.assertFalse(TM.risk_distance_ok(100.0, 100.05), "qua sat (< 0.1%) = khong tin duoc")
        self.assertFalse(TM.risk_distance_ok(100.0, 0.0))
        self.assertFalse(TM.risk_distance_ok(0.0, 96.0))
        self.assertFalse(TM.risk_distance_ok(None, 96.0))
        self.assertFalse(TM.risk_distance_ok(100.0, "bua"))

    def test_r_multiple_khong_no_khi_sl_sat_entry(self):
        self.assertAlmostEqual(TM.r_multiple("LONG", 100.0, 96.0, 104.0), 1.0)
        self.assertEqual(TM.r_multiple("LONG", 100.0, 100.0, 104.0), 0.0)
        self.assertEqual(TM.r_multiple("LONG", 100.0, 100.02, 130.0), 0.0,
                         "SL sat entry ⇒ KHONG duoc tra ve R khong lo")

    def test_trade_result_hop_le_thi_giu_nguyen_nghia(self):
        mt = TM.ManagedTrade(symbol="X/USDT:USDT", direction="LONG", entry=100.0, qty=10.0,
                             sl=96.0, tp=112.0, initial_sl=96.0, init_qty=10.0)
        res = TM.trade_result(mt, "SL", 96.0)
        self.assertTrue(res["r_valid"])
        # B-085: 1R = 4% gia; phi 0,1% notional = 0,025R
        self.assertAlmostEqual(res["r"], -1.025, places=4)

    def test_trade_result_sl_sat_entry_thi_R_bang_0_va_danh_dau(self):
        mt = TM.ManagedTrade(symbol="X/USDT:USDT", direction="LONG", entry=100.0, qty=10.0,
                             sl=100.0, tp=112.0, initial_sl=100.0, init_qty=10.0)
        res = TM.trade_result(mt, "SL", 96.0)
        self.assertFalse(res["r_valid"])
        self.assertEqual(res["r"], 0.0)
        self.assertEqual(res["mfe_r"], 0.0, "mfe_r rac phai bi xoa (no kich hoat partial oan)")

    def test_manage_khong_kich_hoat_partial_khi_R_rac(self):
        mt = TM.ManagedTrade(symbol="X/USDT:USDT", direction="LONG", entry=100.0, qty=10.0,
                             sl=100.0, tp=112.0, initial_sl=100.0, init_qty=10.0)
        out = TM.manage(mt, 101.0, partial_at_r=1.0, be_at_r=1.0)
        self.assertEqual(out["action"], "HOLD", "R rac khong duoc kich hoat chot som")
        self.assertEqual(mt.mfe_r, 0.0)


if __name__ == "__main__":
    unittest.main()

