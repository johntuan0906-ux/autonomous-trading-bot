"""Test chot B-114 (27/12/2026): tren TESTNET, SL/TP chay theo gia MARK, khong theo gia khop.

So lieu that 26/12: gia KHOP testnet cua ADA tut ve 0,1145 (16:51) va 0,1141 (17:03) trong mot phut,
gia mark va san that van 0,1264-0,1270. SL 0,1168 chay oan ca hai lan, san tu choi lenh dong
(PERCENT_PRICE) nen vi the nam khong SL 2-3 phut. LIVE giu nguyen: van theo gia khop.

Khong goi mang, khong cham state that: san gia, dong ho gia, moi file nam trong thu muc tam.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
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

import arm_protection as AP  # noqa: E402
import bot as botmod  # noqa: E402
import exchange as EX  # noqa: E402
import position_sync as PS  # noqa: E402
import turbo_demo as TD  # noqa: E402
from config import Settings  # noqa: E402
from trade_mgmt import new_trade  # noqa: E402

try:                                       # `discover -s tests` vs `-m unittest tests.x`
    import test_exchange_exits as X        # noqa: E402
except ImportError:                        # pragma: no cover
    from tests import test_exchange_exits as X  # noqa: E402

ADA = "ADA/USDT:USDT"
VAO, SL, TP, QTY = 0.1334, 0.116798, 0.163004, 259.0        # vi the that dang mo tu 23/12
MARK, GIAT = 0.12688, 0.1145                                # luc 16:51:35 ngay 26/12


class Khach:
    """ccxt client gia: ghi lai lenh dieu kien, tra gia mark theo y test."""

    def __init__(self, dual=False, lan_dau_loi=False, mark="0.12676031"):
        self.dual, self.lan_dau_loi, self.mark = dual, lan_dau_loi, mark
        self.lenh, self.huy, self.hoi, self.treo = [], [], [], []

    def fapiPrivateGetPositionSideDual(self):
        return {"dualSidePosition": self.dual}

    def fapiPublicGetPremiumIndex(self, params):
        self.hoi.append(params)
        return {"markPrice": self.mark}

    def fapiPrivateGetOpenAlgoOrders(self, _params=None):
        return self.treo

    def fapiPrivateDeleteAlgoOrder(self, params):
        self.huy.append(params["algoId"])

    def create_order(self, _sym, otype, _side, qty, params=None):
        self.lenh.append((otype, qty, dict(params or {})))
        if self.lan_dau_loi and len(self.lenh) == 1:
            raise RuntimeError('binance {"code":-1106,"msg":"Parameter reduceonly sent when not required."}')
        return {"id": str(len(self.lenh))}

    def fetch_positions(self, _symbols=None):
        return [{"symbol": ADA, "side": "long", "contracts": QTY, "entryPrice": VAO}]

    def fetch_open_orders(self, _symbol=None):
        return []

    def loai_gia(self):
        return [p["workingType"] for _t, _q, p in self.lenh]


def san(testnet=True, trigger=None, **kw):
    ex = EX.BinanceFutures(testnet=testnet, dry_run=True, protect_trigger=trigger)   # khong mang, khong key
    ex.dry_run, ex._client = False, Khach(**kw)
    return ex


class TestChonLoaiGia(unittest.TestCase):
    def test_auto_testnet_theo_mark_live_theo_gia_khop(self):
        for t in (None, "", "auto", " AUTO "):
            self.assertEqual(EX.protect_price_type(t, True), "mark", t)
            self.assertEqual(EX.protect_price_type(t, False), "last", t)

    def test_dat_tay_thi_theo_dung_y_nguoi_van_hanh(self):
        self.assertEqual(EX.protect_price_type("last", True), "last")
        self.assertEqual(EX.protect_price_type("Mark", False), "mark")

    def test_go_sai_thi_bao_loi_chu_khong_im_lang(self):
        with self.assertRaises(ValueError):
            EX.protect_price_type("index", True)
        with mock.patch.dict(os.environ, {"PROTECT_TRIGGER": "index"}), self.assertRaises(ValueError):
            Settings()

    def test_settings_doc_env(self):
        with mock.patch.dict(os.environ, {"PROTECT_TRIGGER": "LAST"}):
            self.assertEqual(Settings().protect_trigger, "last")
        with mock.patch.dict(os.environ):
            os.environ.pop("PROTECT_TRIGGER", None)
            self.assertEqual(Settings().protect_trigger, "auto")


class TestLenhTrenSan(unittest.TestCase):
    def test_testnet_dat_ca_sl_va_tp_theo_mark(self):
        for dual in (False, True):
            ex = san(dual=dual)
            ex.stop_tp_orders(ADA, "LONG", QTY, SL, TP)
            self.assertEqual([x[0] for x in ex._client.lenh], ["STOP_MARKET", "TAKE_PROFIT_MARKET"])
            self.assertEqual(ex._client.loai_gia(), ["MARK_PRICE"] * 2, f"dual={dual}")

    def test_live_van_theo_gia_khop(self):
        for dual in (False, True):
            ex = san(testnet=False, dual=dual)
            ex.stop_tp_orders(ADA, "LONG", QTY, SL, TP)
            self.assertEqual(ex._client.loai_gia(), ["CONTRACT_PRICE"] * 2, f"dual={dual}")

    def test_lan_dat_du_phong_cung_theo_mark(self):
        for dual in (False, True):
            ex = san(dual=dual, lan_dau_loi=True)
            ex.stop_tp_orders(ADA, "LONG", QTY, SL, TP, legs=("sl",), cancel_first=False)
            self.assertEqual(ex._client.loai_gia(), ["MARK_PRICE"] * 2, f"dual={dual}")

    def test_mark_price_doc_dung_cap(self):
        ex = san()
        self.assertEqual(ex.mark_price(ADA), 0.12676031)
        self.assertEqual(ex._client.hoi, [{"symbol": "ADAUSDT"}])

    def test_gia_mark_hong_thi_nem_loi(self):
        for hong in ("0", "nan", "", None):
            with self.assertRaises((TypeError, ValueError), msg=repr(hong)):
                san(mark=hong).mark_price(ADA)


class _CoViThe(X._Base):
    def setUp(self):
        super().setUp()
        self.mark = {}
        self.san.protect_trigger = "mark"
        self.san.mark_price = lambda s: self.mark[s]
        self.b = self.bot()

    def ada(self, khop, mark):
        self.mo_lenh(self.b, ADA, "LONG", VAO, QTY, sl=SL, tp=TP, px=khop)
        self.mark[ADA] = mark


class TestMonitorCuaBot(_CoViThe):
    """Bot cung tu xet SL/TP moi vong: phai nhin cung loai gia voi lenh tren san."""

    def test_gia_khop_giat_xuong_thi_khong_cat_lo_oan(self):
        self.ada(khop=GIAT, mark=MARK)
        self.assertEqual(self.b._monitor(), {})
        self.assertEqual(self.san.close_calls, [])
        self.assertIn(ADA, self.b.portfolio.positions)

    def test_gia_khop_vot_len_thi_khong_chot_loi_oan(self):
        self.ada(khop=0.17, mark=MARK)
        self.assertEqual(self.b._monitor(), {})
        self.assertEqual(self.san.close_calls, [], "khong TP, khong chot mot phan")
        self.assertFalse(self.b.managed[ADA].partial_done)

    def test_gia_mark_cham_sl_thi_van_dong(self):
        self.ada(khop=MARK, mark=0.1160)
        self.assertEqual(self.b._monitor(), {ADA: "SL"})
        self.assertEqual(self.san.close_calls, [ADA])

    def test_khong_doc_duoc_gia_mark_thi_xet_theo_gia_khop(self):
        def loi(_s):
            raise RuntimeError("premiumIndex loi")
        self.san.mark_price = loi
        self.ada(khop=0.1268, mark=None)
        with self.assertLogs("bot", "WARNING"):
            self.assertEqual(self.b._monitor(), {})
        self.assertEqual(self.b.kill.errors, 0, "con gia khop thi khong phai loi API")
        self.san.px[ADA] = 0.1160
        self.assertEqual(self.b._monitor(), {ADA: "SL"})

    def test_live_chi_nhin_gia_khop(self):
        self.san.protect_trigger = "last"
        self.san.mark_price = mock.Mock(side_effect=AssertionError("LIVE khong duoc hoi gia mark"))
        self.ada(khop=0.1160, mark=None)
        self.assertEqual(self.b._monitor(), {ADA: "SL"})
        self.san.mark_price.assert_not_called()

    def test_lo_ngay_cua_kill_switch_khong_tinh_theo_gia_giat_ao(self):
        self.ada(khop=GIAT, mark=MARK)
        self.b._monitor()
        self.assertAlmostEqual(self.b.open_bot_pnl(), QTY * (MARK - VAO), places=6)


class TestNhanLyDoDong(_CoViThe):
    """SL chay theo mark thi gia khop co the con cach SL vai phan nghin: van phai ghi la SL."""

    def ly_do(self, gia, trigger):
        self.san.protect_trigger = trigger
        self.mo_lenh(self.b, X.A)                                   # vao 100, SL 95, TP 110
        self.mark[X.A] = 100.0
        self.san.khop(X.A, gia, self.now + 30)
        self.vong(self.b)
        return self.closes()[-1]["reason"]

    def test_khop_cach_sl_tp_03_phan_tram_van_la_sl_tp(self):
        self.assertEqual(self.ly_do(95.3, "mark"), "SL")
        self.assertEqual(self.ly_do(109.7, "mark"), "TP")

    def test_dong_tay_xa_sl_thi_khong_goi_la_sl(self):
        self.assertEqual(self.ly_do(96.0, "mark"), "CLOSE")

    def test_live_giu_nguyen_nguong_cu(self):
        self.assertEqual(self.ly_do(95.3, "last"), "CLOSE")
        self.assertEqual(self.ly_do(95.1, "last"), "SL")


class TestNoiDay(X._Base):
    class _Dung(Exception):
        pass

    def tao_san(self, module, chay):
        """Chay `chay` toi luc no tao san, tra tham so da truyen."""
        with mock.patch.object(module, "BinanceFutures", side_effect=self._Dung) as tao, \
             self.assertRaises(self._Dung):
            chay()
        return tao.call_args.kwargs

    def test_cai_dat_toi_duoc_san(self):
        cfg = dataclasses.replace(self.cfg, protect_trigger="last")
        with mock.patch.object(TD, "Settings", lambda: cfg):
            self.assertEqual(self.tao_san(TD, TD.main)["protect_trigger"], "last")
        self.assertEqual(self.tao_san(botmod, lambda: botmod.TradingBot(cfg))["protect_trigger"], "last")

    def test_khoi_dong_lai_thi_lenh_cu_duoc_thay_bang_lenh_theo_mark(self):
        ex = san()
        ex._client.treo = [{"algoId": i, "symbol": "ADAUSDT", "orderType": t, "triggerPrice": px, "clientAlgoId": m}
                           for i, t, px, m in ((1, "STOP_MARKET", SL, "glowsgsl1"), (2, "TAKE_PROFIT_MARKET", TP, "glowsgtp1"),
                                               (3, "STOP_MARKET", 0.1199, "q13g_A1"))]
        b = botmod.TradingBot(self.cfg, exchange=ex)
        cu = dict(dataclasses.asdict(new_trade(ADA, "LONG", VAO, QTY, SL, TP)), strategy="C_RANGE")
        rep = PS.adopt(b, ex.fetch_positions([ADA]), managed={ADA: cu}, adopt_external=False)
        self.assertEqual((rep["armed"], rep["errors"]), ([ADA], []))
        self.assertEqual(ex._client.huy, [1, 2], "phai huy cap SL/TP cu cua bot, khong dung lenh nguon khac")
        self.assertEqual(ex._client.loai_gia(), ["MARK_PRICE"] * 2)


class TestCongCuDatLai(unittest.TestCase):
    """`arm_protection.py --arm` dat bang client rieng nen phai theo cung luat."""

    def dat(self, target, env=""):
        cli = Khach()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "logs").mkdir()
            (Path(d) / ".env").write_text("BINANCE_API_KEY=k\nBINANCE_API_SECRET=s\n" + env, encoding="utf-8")
            ms = Path(d) / "logs" / "managed_state.json"
            ms.write_text(json.dumps({"trades": {ADA: {"sl": SL, "tp": TP}}}), encoding="utf-8")
            cfg = SimpleNamespace(testnet=True, api_key="k", protect_trigger=env or "auto",
                                  managed_state_path=str(ms))
            with mock.patch.object(AP, "LIVE_DIR", Path(d)), \
                 mock.patch.object(AP, "Settings", lambda: cfg), \
                 mock.patch.object(AP, "_client", lambda _c: cli), \
                 mock.patch.object(AP, "_client_keys", lambda *_a: cli), \
                 mock.patch.object(AP.time, "sleep", lambda _s: None), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(AP.main(["--target", target, "--arm", "--yes-live"]), 0)
        return cli.loai_gia()

    def test_testnet_theo_mark_live_theo_gia_khop(self):
        self.assertEqual(self.dat("testnet"), ["MARK_PRICE"] * 2)
        self.assertEqual(self.dat("live"), ["CONTRACT_PRICE"] * 2)

    def test_theo_cai_dat_cua_tung_ben(self):
        self.assertEqual(self.dat("testnet", "last"), ["CONTRACT_PRICE"] * 2)
        self.assertEqual(self.dat("live", "PROTECT_TRIGGER=mark\n"), ["MARK_PRICE"] * 2)


if __name__ == "__main__":
    unittest.main()
