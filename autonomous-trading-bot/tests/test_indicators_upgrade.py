"""Unit tests cho nang cap indicators (VWAP_Roll48, Supertrend, ADX, VWMA, ATR_Exp, gate) va derivatives OI fix."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import derivatives as DRV  # noqa: E402
import indicators as IND  # noqa: E402


def _make_df(n: int = 120, slope: float = 0.5, noise: float = 0.2, vol_trend: float = 100.0) -> pd.DataFrame:
    idx = np.arange(n, dtype=float)
    base = 100.0 + slope * idx + noise * np.sin(idx * 0.7)
    o = base - 0.15 * np.sign(slope if slope != 0 else 1.0)
    h = np.maximum(o, base) + 0.6
    l = np.minimum(o, base) - 0.6
    v = np.full(n, vol_trend) + 20.0 * (idx % 5)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": base, "volume": v})


class TestIndicatorUpgrades(unittest.TestCase):
    def test_vwap_rolling_48_khong_troi_theo_nen_cu(self):
        df1 = _make_df(120, slope=0.3)
        df2 = df1.copy()
        # Mutate bar 0..20 (far outside last 48 bars); rolling 48 VWAP at end must be identical
        df2.loc[:20, "close"] = 9999.0
        df2.loc[:20, "high"] = 10000.0
        df2.loc[:20, "volume"] = 1e6
        v1 = float(IND.vwap(df1, window=48).iloc[-1])
        v2 = float(IND.vwap(df2, window=48).iloc[-1])
        self.assertAlmostEqual(v1, v2, places=6)

    def test_supertrend_bull_va_bear(self):
        up = _make_df(120, slope=0.8)
        dn = _make_df(120, slope=-0.8)
        self.assertEqual(IND.supertrend(up)["dir"], 1)
        self.assertEqual(IND.supertrend(dn)["dir"], -1)

    def test_adx_xu_huong_cao_hon_sideway(self):
        trend_df = _make_df(120, slope=1.0, noise=0.05)
        chop_df = _make_df(120, slope=0.0, noise=1.5)
        d_tr = IND.adx_dmi(trend_df)
        d_ch = IND.adx_dmi(chop_df)
        self.assertGreater(d_tr["adx"], 25.0)
        self.assertGreater(d_tr["pdi"], d_tr["mdi"])
        self.assertLess(d_ch["adx"], d_tr["adx"])

    def test_vwma_va_atr_expansion(self):
        up = _make_df(100, slope=0.5)
        dn = _make_df(100, slope=-0.5)
        self.assertEqual(IND.vwma_trend(up)["dir"], 1)
        self.assertEqual(IND.vwma_trend(dn)["dir"], -1)
        exp_df = _make_df(80, slope=0.1)
        exp_df.loc[60:, "high"] += 3.0
        exp_df.loc[60:, "low"] -= 3.0
        ax = IND.atr_expansion(exp_df)
        self.assertTrue(ax["expanding"])
        self.assertGreater(ax["atr_ratio"], 1.0)

    def test_trend_quality_gate_va_technical_score_keys(self):
        df = _make_df(120, slope=0.6)
        t = IND.technical_score(df)
        for k in ("supertrend_dir", "adx", "pdi", "mdi", "vwma_dir", "atr_expanding", "atr_exp_ratio"):
            self.assertIn(k, t)
        self.assertFalse(IND.trend_quality_gate("LONG", {"supertrend_dir": 1, "adx": 30.0})[0])
        self.assertTrue(IND.trend_quality_gate("SHORT", {"supertrend_dir": 1, "adx": 30.0})[0])
        self.assertTrue(IND.trend_quality_gate("LONG", {"supertrend_dir": 1, "adx": 18.0}, adx_min=25.0)[0])
        self.assertTrue(
            IND.trend_quality_gate("LONG", {"supertrend_dir": 1, "adx": 30.0, "atr_expanding": False}, use_atr_exp=True)[0]
        )


class TestDerivativesOiFix(unittest.TestCase):
    def test_fetch_oi_funding_tinh_real_open_interest_pct_khong_nham_ls_ratio(self):
        def fake_get_json(url, params, *, base_dir=None, timeout=10.0):
            if "openInterestHist" in url:
                # 1000 -> 1250 (+25%), last 4h: 1000 -> 1250
                return [{"sumOpenInterest": "1000"}, {"sumOpenInterest": "1050"},
                        {"sumOpenInterest": "1100"}, {"sumOpenInterest": "1150"},
                        {"sumOpenInterest": "1200"}, {"sumOpenInterest": "1250"}]
            if "openInterest" in url:
                return {"openInterest": "1250"}
            if "premiumIndex" in url:
                return {"lastFundingRate": "0.0001"}
            if "globalLongShortAccountRatio" in url:
                return [{"longShortRatio": "1.85"}]
            return None

        with mock.patch.object(DRV, "_get_json", side_effect=fake_get_json):
            out = DRV.fetch_oi_funding("BTC/USDT:USDT")
        self.assertAlmostEqual(out["oi"], 1250.0)
        self.assertAlmostEqual(out["oi_chg_24h"], 0.25, places=4)
        self.assertAlmostEqual(out["oi_chg_4h"], 0.1905, places=4)
        self.assertAlmostEqual(out["ls_ratio"], 1.85)

    def test_get_json_418_ghi_api_ban(self):
        class _Resp:
            status_code = 418
            text = '{"code":-1003,"msg":"Way too many requests; banned until 1999999999000"}'
            headers = {}
            ok = False

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(DRV._session(), "get", return_value=_Resp()):
                res = DRV._get_json("https://fapi.binance.com/fapi/v1/openInterest", {}, base_dir=td)
            self.assertIsNone(res)
            self.assertTrue((Path(td) / "logs" / "api_ban.json").exists())


if __name__ == "__main__":
    unittest.main()
