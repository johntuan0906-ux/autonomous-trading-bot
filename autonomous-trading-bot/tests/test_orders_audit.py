"""Test `tools/orders_audit.py` + phan ALGO ORDER cua `exchange.py`.

Boi canh that (12/10): Binance chuyen lenh dieu kien sang Algo Order API nen
`fetch_open_orders()` tra 0 trong khi tai khoan dang co 200 lenh SL/TP treo
(LIVE) / 100 (TESTNET) -> bot tuong "chua bao ve" -> re-arm moi 60s -> trung lap
-> cham tran stop-order (`-4045`) -> khong dat duoc bao ve moi nua.
"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import orders_audit as OA          # noqa: E402
from exchange import (BinanceFutures, to_ccxt_symbol,  # noqa: E402
                      to_raw_symbol)


def _o(sym, typ, ts=0.0, algo=False, oid="1", px=100.0, cid="glowsg1"):
    return {"symbol": sym, "type": typ, "ts": ts, "algo": algo, "id": oid,
            "stopPrice": px, "clientOrderId": cid}


class TestSymbolMap(unittest.TestCase):
    def test_raw_sang_ccxt(self):
        self.assertEqual(to_ccxt_symbol("AEROUSDT"), "AERO/USDT:USDT")
        self.assertEqual(to_ccxt_symbol("1000SHIBUSDT"), "1000SHIB/USDT:USDT")
        self.assertEqual(to_ccxt_symbol("SOL/USDT:USDT"), "SOL/USDT:USDT")

    def test_ccxt_sang_raw(self):
        self.assertEqual(to_raw_symbol("AERO/USDT:USDT"), "AEROUSDT")
        self.assertEqual(to_raw_symbol(""), "")

    def test_orders_audit_dung_cung_quy_uoc(self):
        self.assertEqual(OA.to_raw_symbol(OA.to_ccxt_symbol("BNBUSDT")), "BNBUSDT")


class TestPlanCleanup(unittest.TestCase):
    """Quy tac "it ma chat": 1 SL + 1 TP cho moi vi the dang mo."""

    POS = [{"symbol": "A/USDT:USDT", "contracts": 5},
           {"symbol": "B/USDT:USDT", "contracts": 0}]      # B da dong

    def test_giu_lenh_moi_nhat_va_huy_ban_sao(self):
        orders = [_o("A/USDT:USDT", "STOP_MARKET", ts=1, oid="old"),
                  _o("A/USDT:USDT", "STOP_MARKET", ts=9, oid="new"),
                  _o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=2, oid="tp")]
        plan = OA.plan_cleanup(orders, self.POS)
        keep_ids = {o["id"] for o in plan["keep"]}
        self.assertEqual(keep_ids, {"new", "tp"})
        self.assertEqual([o["id"] for o in plan["cancel"]], ["old"])

    def test_huy_lenh_mo_coi_cua_vi_the_da_dong(self):
        orders = [_o("B/USDT:USDT", "STOP_MARKET", ts=5, oid="orphan")]
        plan = OA.plan_cleanup(orders, self.POS)
        self.assertEqual(plan["keep"], [])
        self.assertEqual([o["id"] for o in plan["cancel"]], ["orphan"])

    def test_200_lenh_trung_gom_con_2(self):
        orders = [_o("A/USDT:USDT", "STOP_MARKET", ts=i, oid="sl%d" % i)
                  for i in range(100)]
        orders += [_o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=i, oid="tp%d" % i)
                   for i in range(100)]
        plan = OA.plan_cleanup(orders, self.POS)
        self.assertEqual(len(plan["keep"]), 2)
        self.assertEqual(len(plan["cancel"]), 198)

    def test_moi_vi_the_giu_rieng_lenh_cua_minh(self):
        """Quy tac: chi gom ban sao trong cung (symbol, type); hai vi the khac nhau khong gom cua nhau."""
        pos = [{"symbol": "A/USDT:USDT", "contracts": 5}, {"symbol": "C/USDT:USDT", "contracts": 1}]
        orders = [_o("A/USDT:USDT", "STOP_MARKET", ts=9, oid="a"),
                  _o("C/USDT:USDT", "STOP_MARKET", ts=1, oid="c")]
        plan = OA.plan_cleanup(orders, pos)
        self.assertEqual({o["id"] for o in plan["keep"]}, {"a", "c"})
        self.assertEqual(plan["cancel"], [])

    def test_vi_the_short_van_la_vi_the_dang_mo(self):
        """Quy tac: contracts am (SHORT) van la dang mo, lenh cua no khong bi coi la mo coi."""
        pos = [{"symbol": "A/USDT:USDT", "contracts": -5}]
        orders = [_o("A/USDT:USDT", "STOP_MARKET", ts=1, oid="sl"),
                  _o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=1, oid="tp")]
        plan = OA.plan_cleanup(orders, pos)
        self.assertEqual({o["id"] for o in plan["keep"]}, {"sl", "tp"})
        self.assertEqual(plan["cancel"], [])

    def test_lenh_thieu_ts_bi_coi_la_cu_nhat(self):
        """Quy tac: lenh khong co `ts` tinh nhu ts=0, nen thua lenh co ts that du dung truoc hay sau."""
        for thieu_truoc in (True, False):
            cu = _o("A/USDT:USDT", "STOP_MARKET", ts=None, oid="cu")
            moi = _o("A/USDT:USDT", "STOP_MARKET", ts=3, oid="moi")
            plan = OA.plan_cleanup([cu, moi] if thieu_truoc else [moi, cu], self.POS)
            self.assertEqual([o["id"] for o in plan["keep"]], ["moi"])
            self.assertEqual([o["id"] for o in plan["cancel"]], ["cu"])


class TestKhongDungLenhNguonKhac(unittest.TestCase):
    """(01/01/2027, B-126) Nguoi van hanh: "cac lenh khong phai tu nguon cua ban thi khong dung den".

    Do that TESTNET 01/01: nguon khac gan 1 SL + 1 TP (`q13g_`/`q13h_`) len vi the cua bot, watcher 10 phut/lan
    coi la TRUNG roi chay `--dedupe` huy chung; ho dat lai, 10 phut sau lai bi huy, suot ca ngay.
    """

    POS = [{"symbol": "A/USDT:USDT", "contracts": 5}]

    def _tron(self):
        return [_o("A/USDT:USDT", "STOP_MARKET", ts=1, oid="sl-bot"),
                _o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=1, oid="tp-bot"),
                _o("A/USDT:USDT", "STOP_MARKET", ts=9, oid="sl-ho", cid="q13g_A1"),
                _o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=9, oid="tp-ho", cid="q13h_A1"),
                _o("Z/USDT:USDT", "STOP_MARKET", ts=9, oid="cho-ho", cid="aos_1"),     # cap khong co vi the
                _o("Z/USDT:USDT", "LIMIT", ts=9, oid="tay", cid=None)]                 # dat tay: khong co ma

    def test_gom_lenh_khong_huy_lenh_cua_ai_ca(self):
        for orders in (self._tron(), self._tron()[::-1]):
            plan = OA.plan_cleanup(orders, self.POS)
            self.assertEqual(plan["cancel"], [])
            self.assertEqual(len(plan["keep"]), 6)

    def test_khong_bao_trung_va_khong_bao_mo_coi(self):
        s = OA.summarize(self._tron(), self.POS)
        self.assertEqual((s["dupes"], s["orphans"], s["to_cancel"]), ({}, 0, 0))

    def test_sl_cua_ho_khong_che_mat_viec_bot_mat_sl(self):
        """Vi the co trong so sach cua bot thi phai con SL CUA BOT moi tinh la duoc bao ve."""
        con_lai = [o for o in self._tron() if o["id"] != "sl-bot"]
        so = {"A/USDT:USDT"}
        self.assertEqual(OA.summarize(con_lai, self.POS, books=(so, so))["naked"], ["A/USDT:USDT"])
        self.assertEqual(OA.summarize(self._tron(), self.POS, books=(so, so))["naked"], [])
        for books in ((), (so, None), (set(), set()), (so, set())):        # vi the cua ho, hoac chua ro cua ai
            self.assertEqual(OA.summarize(con_lai, self.POS, books=books)["naked"], [], books)

    def test_lenh_trung_cua_bot_van_duoc_gom(self):
        cu = _o("A/USDT:USDT", "STOP_MARKET", ts=0, oid="sl-bot-cu")
        plan = OA.plan_cleanup([cu] + self._tron(), self.POS)
        self.assertEqual([o["id"] for o in plan["cancel"]], ["sl-bot-cu"])
        self.assertEqual(OA.summarize([cu] + self._tron(), self.POS)["dupes"], {"A/USDT:USDT": 3})

    def test_gio_dat_lenh_lay_dung_truong_cua_san(self):
        """San tra lenh MOI truoc, gio nam o `createTime`; truoc day doc ten khac nen giu nham lenh cu nhat."""
        cli = FakeAlgoClient(algo=[
            {"algoId": i, "symbol": "AUSDT", "orderType": "STOP_MARKET", "triggerPrice": "1", "algoStatus": "NEW",
             "clientAlgoId": "glowsgsl%d" % i, "createTime": "%d" % (1798541190000 + i)} for i in (2, 1)])
        plan = OA.plan_cleanup(OA.algo_orders(cli), self.POS)
        self.assertEqual(([o["id"] for o in plan["keep"]], [o["id"] for o in plan["cancel"]]), ([2], [1]))

    def test_cua_cuoi_cung_cung_tu_choi(self):
        class San:
            da_huy = []

            def fapiPrivateDeleteAlgoOrder(self, p):
                self.da_huy.append(p["algoId"])

            def cancel_order(self, oid, _sym):
                self.da_huy.append(oid)

        orders = [dict(o, algo=o["type"] != "LIMIT") for o in self._tron()]
        self.assertEqual(OA.cancel_orders(San(), orders), (2, 0))
        self.assertEqual(San.da_huy, ["sl-bot", "tp-bot"])


class TestSummarize(unittest.TestCase):
    POS = [{"symbol": "A/USDT:USDT", "contracts": 5}]

    def test_dem_dung_va_ket_luan_dupe(self):
        orders = [_o("A/USDT:USDT", "STOP_MARKET", ts=1),
                  _o("A/USDT:USDT", "STOP_MARKET", ts=2),
                  _o("A/USDT:USDT", "STOP_MARKET", ts=3),
                  _o("A/USDT:USDT", "TAKE_PROFIT_MARKET", ts=1)]
        s = OA.summarize(orders, self.POS)
        self.assertEqual(s["orders"], 4)
        self.assertEqual(s["protect_orders"], 4)
        self.assertEqual(s["per_symbol"]["A/USDT:USDT"], 4)
        self.assertEqual(s["dupes"], {"A/USDT:USDT": 4})
        self.assertEqual((s["keep"], s["to_cancel"]), (2, 2))
        self.assertIn("--dedupe", OA.verdict(s))

    def test_mo_coi_thi_bao_huy(self):
        du = [_o("A/USDT:USDT", t) for t in ("STOP_MARKET", "TAKE_PROFIT_MARKET")]
        s = OA.summarize(du + [_o("Z/USDT:USDT", "STOP_MARKET")], self.POS)
        self.assertEqual(s["orphans"], 1)
        self.assertIn("--cancel-orphans", OA.verdict(s))

    def test_gon_thi_khong_canh_bao(self):
        orders = [_o("A/USDT:USDT", "STOP_MARKET"),
                  _o("A/USDT:USDT", "TAKE_PROFIT_MARKET")]
        s = OA.summarize(orders, self.POS)
        self.assertEqual(s["to_cancel"], 0)
        self.assertIn("gon", OA.verdict(s))

    def test_sach(self):
        self.assertIn("sach", OA.verdict(OA.summarize([], [])))

    def test_viec_nang_noi_truoc(self):
        """(29/12, B-125) Vi the khong co lenh nao tren san tung duoc ket luan la "sach", "MO COI" thi che mat "TRAN"."""
        mo_coi = [_o("Z/USDT:USDT", "STOP_MARKET")]
        for orders in ([], mo_coi):
            self.assertIn("TRAN", OA.verdict(OA.summarize(orders, self.POS)), orders)
        cua_bot = [dict(_o("A/USDT:USDT", t), clientOrderId="glowsg1") for t in ("STOP_MARKET", "TAKE_PROFIT_MARKET")]
        self.assertIn("QUEN", OA.verdict(OA.summarize(cua_bot + mo_coi, self.POS, books=(set(), set()))))


class TestEnvDoc(unittest.TestCase):
    def test_doc_env_bo_qua_comment(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("# c\nBINANCE_TESTNET=false\nA=1\n", encoding="utf-8")
            env = OA.read_env(p)
        self.assertEqual(env["BINANCE_TESTNET"], "false")
        self.assertEqual(env["A"], "1")
        self.assertNotIn("# c", env)

    def test_env_khong_ton_tai(self):
        self.assertEqual(OA.read_env(Path("khong/co/that/.env")), {})


class FakeAlgoClient:
    """ccxt gia: lenh dieu kien CHI o endpoint algo (giong Binance that)."""

    def __init__(self, algo=None, fail_algo=False):
        self._algo = algo if algo is not None else []
        self.fail_algo = fail_algo
        self.deleted: list = []
        self.options: dict = {}

    def fetch_open_orders(self, symbol=None):
        return []

    def fapiPrivateGetOpenAlgoOrders(self, params=None):
        if self.fail_algo:
            raise RuntimeError("mang loi")
        return list(self._algo)

    def fapiPrivateDeleteAlgoOpenOrders(self, params=None):
        raise AssertionError("lenh nay xoa ca lenh cua nguon khac (B-126)")

    def fapiPrivateDeleteAlgoOrder(self, params=None):
        self.deleted.append(params)
        return {"algoId": params.get("algoId")}

    def cancel_all_orders(self, symbol):
        raise AssertionError("lenh nay xoa ca lenh cua nguon khac (B-126)")

    def fapiPrivateGetPositionSideDual(self):
        return {"dualSidePosition": False}


class TestExchangeAlgo(unittest.TestCase):
    """`exchange.py` phai NHIN THAY va HUY DUOC lenh dieu kien."""

    def _ex(self, cli):
        ex = BinanceFutures(api_key="k", api_secret="s", testnet=False, dry_run=False)
        ex._client = cli
        ex._public = cli
        return ex

    def test_algo_orders_chuan_hoa_symbol_va_bo_lenh_da_huy(self):
        cli = FakeAlgoClient(algo=[
            {"algoId": 7, "symbol": "AEROUSDT", "orderType": "STOP_MARKET",
             "triggerPrice": "0.89", "clientAlgoId": "glowsgsl1", "algoStatus": "NEW"},
            {"algoId": 8, "symbol": "AEROUSDT", "orderType": "STOP_MARKET",
             "triggerPrice": "0.89", "algoStatus": "CANCELED"},
        ])
        out = self._ex(cli).algo_orders("AERO/USDT:USDT")
        self.assertEqual(len(out), 1, "lenh da huy khong tinh la dang treo")
        self.assertEqual(out[0]["symbol"], "AERO/USDT:USDT")
        self.assertTrue(out[0]["algo"])

    def test_fetch_protection_thay_sl_tp_trong_algo(self):
        """Day la GOC cua vong lap re-arm: truoc day luon tra {None, None}."""
        cli = FakeAlgoClient(algo=[
            {"algoId": 1, "symbol": "SOLUSDT", "orderType": "STOP_MARKET",
             "triggerPrice": "110.5", "algoStatus": "NEW", "clientAlgoId": "glowsgsl1"},
            {"algoId": 2, "symbol": "SOLUSDT", "orderType": "TAKE_PROFIT_MARKET",
             "triggerPrice": "90.5", "algoStatus": "NEW", "clientAlgoId": "glowsgtp1"},
        ])
        prot = self._ex(cli).fetch_protection("SOL/USDT:USDT")
        self.assertEqual(prot["sl"], 110.5)
        self.assertEqual(prot["tp"], 90.5)

    def test_algo_loi_thi_bao_unknown(self):
        # (22/11, B-071) loi doc != "khong co bao ve" -> caller phai biet de KHONG arm lai
        prot = self._ex(FakeAlgoClient(fail_algo=True)).fetch_protection("SOL/USDT:USDT")
        self.assertIsNone(prot["sl"])
        self.assertIsNone(prot["tp"])
        self.assertTrue(prot["unknown"], "doc loi phai bao unknown")

    def test_algo_loi_nhung_thay_du_sl_tp_thi_khong_unknown(self):
        # lenh thuong (fetch_open_orders) van cho thay du 2 chan -> khong coi la khong biet
        cli = FakeAlgoClient(fail_algo=True)
        cli.fetch_open_orders = lambda symbol=None: [
            {"type": "STOP_MARKET", "stopPrice": "110.5", "clientOrderId": "glowsgsl1"},
            {"type": "TAKE_PROFIT_MARKET", "stopPrice": "90.5", "clientOrderId": "glowsgtp1"}]
        prot = self._ex(cli).fetch_protection("SOL/USDT:USDT")
        self.assertEqual((prot["sl"], prot["tp"]), (110.5, 90.5))
        self.assertFalse(prot["unknown"])

    def test_open_orders_loi_thi_bao_unknown(self):
        cli = FakeAlgoClient()

        def _boom(symbol=None):
            raise RuntimeError("mang loi")

        cli.fetch_open_orders = _boom
        prot = self._ex(cli).fetch_protection("SOL/USDT:USDT")
        self.assertTrue(prot["unknown"])

    def test_algo_orders_raise_on_error(self):
        with self.assertRaises(RuntimeError):
            self._ex(FakeAlgoClient(fail_algo=True)).algo_orders(
                "SOL/USDT:USDT", raise_on_error=True)
        # mac dinh van nuot loi (goi cu khong doi hanh vi)
        self.assertEqual(self._ex(FakeAlgoClient(fail_algo=True)).algo_orders(), [])

    def test_stop_tp_orders_legs_chi_dat_chan_duoc_yeu_cau(self):
        """(23/11, B-072) `legs=("tp",)` ⇒ chi 1 lenh TAKE_PROFIT, khong dat lai SL."""
        cli = FakeAlgoClient()
        cli.created = []

        def _create(symbol, otype, side, amount, params=None):
            cli.created.append((otype, amount, dict(params or {})))
            return {"id": "x%d" % len(cli.created)}

        cli.create_order = _create
        ex = self._ex(cli)
        ex._pos_side = lambda direction: {}          # ONE-WAY cho de doc
        res = ex.stop_tp_orders("SOL/USDT:USDT", "SHORT", 2.0, 110.5, 90.5,
                                cancel_first=False, legs=("tp",))
        self.assertEqual([c[0] for c in cli.created], ["TAKE_PROFIT_MARKET"])
        self.assertIn("tp_order", res)
        self.assertNotIn("sl_order", res)

    def test_stop_tp_orders_khong_co_legs_thi_dat_ca_hai(self):
        cli = FakeAlgoClient()
        cli.created = []
        cli.create_order = lambda symbol, otype, side, amount, params=None: (
            cli.created.append(otype) or {"id": "x"})
        ex = self._ex(cli)
        ex._pos_side = lambda direction: {}
        ex.stop_tp_orders("SOL/USDT:USDT", "SHORT", 2.0, 110.5, 90.5, cancel_first=False)
        self.assertEqual(cli.created, ["STOP_MARKET", "TAKE_PROFIT_MARKET"])

    def _tron(self, *bo):
        """Cap SOL: SL + TP cua bot va SL + TP nguon khac gan them (gia khac), dung nhu TESTNET 01/01."""
        rows = [{"algoId": i, "symbol": "SOLUSDT", "orderType": t, "triggerPrice": px, "algoStatus": "NEW",
                 "clientAlgoId": cid}
                for i, t, px, cid in ((1, "STOP_MARKET", "110.5", "glowsgsl1"),
                                      (2, "TAKE_PROFIT_MARKET", "90.5", "glowsgtp1"),
                                      (3, "STOP_MARKET", "108", "q13g_S1"),
                                      (4, "TAKE_PROFIT_MARKET", "99", "q13h_S1"),
                                      (5, "STOP_MARKET", "107", None)) if i not in bo]
        return rows

    def test_cancel_symbol_orders_chi_huy_lenh_cua_bot(self):
        """(01/01/2027, B-126) Dong/dat lai SL cua bot tung xoa sach lenh nguon khac tren cap do."""
        cli = FakeAlgoClient(algo=self._tron())
        thuong, huy = [{"id": "a", "type": "LIMIT", "clientOrderId": "glowentry1"},
                       {"id": "b", "type": "LIMIT", "clientOrderId": "q13e_1"}, {"id": "c", "type": "LIMIT"}], []
        cli.fetch_open_orders = lambda symbol=None: thuong
        cli.cancel_order = lambda oid, symbol: huy.append((oid, symbol))
        res = self._ex(cli).cancel_symbol_orders("SOL/USDT:USDT")
        self.assertEqual([d["algoId"] for d in cli.deleted], [1, 2])
        self.assertEqual(huy, [("a", "SOL/USDT:USDT")])
        self.assertEqual((res["cancelled"], res["cancelled_algo"]), (3, 2))

    def test_cancel_symbol_orders_mot_lenh_loi_khong_chan_lenh_sau(self):
        cli = FakeAlgoClient(algo=self._tron())
        goi = []

        def _xoa(params):
            goi.append(params["algoId"])
            if params["algoId"] == 1:
                raise RuntimeError("vua khop")

        cli.fapiPrivateDeleteAlgoOrder = _xoa
        res = self._ex(cli).cancel_symbol_orders("SOL/USDT:USDT")
        self.assertEqual((goi, res["cancelled_algo"]), ([1, 2], 1))
        self.assertIn("vua khop", res["error_algo"])

    def test_cancel_symbol_orders_khong_doc_duoc_thi_bao_loi(self):
        cli = FakeAlgoClient(algo=self._tron(), fail_algo=True)
        res = self._ex(cli).cancel_symbol_orders("SOL/USDT:USDT")
        self.assertEqual((res["cancelled"], cli.deleted), (0, []))
        self.assertIn("mang loi", res["error_algo"])

    def test_fetch_protection_khong_tinh_lenh_nguon_khac(self):
        """(01/01/2027, B-126) SL cua ho tung che mat viec SL cua bot bi mat, hoac bi coi la SL lech gia."""
        for rows, can in ((self._tron(), (110.5, 90.5)), (self._tron()[::-1], (110.5, 90.5)),
                          (self._tron(1), (None, 90.5)), (self._tron(1, 2), (None, None))):
            prot = self._ex(FakeAlgoClient(algo=rows)).fetch_protection("SOL/USDT:USDT")
            self.assertEqual((prot["sl"], prot["tp"], prot["unknown"]), can + (False,))

    def test_dry_run_khong_goi_san(self):
        ex = BinanceFutures(api_key="k", api_secret="s", testnet=False, dry_run=True)
        ex._client = FakeAlgoClient(algo=[{"algoId": 1, "symbol": "SOLUSDT"}])
        self.assertEqual(ex.algo_orders(), [])
        self.assertEqual(ex.fetch_protection("SOL/USDT:USDT"),
                         {"sl": None, "tp": None, "unknown": False})


class TestViTheBuiVaTran(unittest.TestCase):
    """(22/10) Do that: 2/6 vi the TESTNET thieu SL/TP la **bui** da ghi
    `dust_skip.json` (qty=1 < minNotional => san khong cho dat bao ve). Cong cu cu
    bao "KHONG co SL/TP" cho ca bui roi van ket luan "gon" => vua bao dong gia vua
    che mat vi the TRAN that. Nay phai phan biet ro.
    """

    def _pos(self, sym):
        return {"symbol": sym, "contracts": 1}

    def test_bui_khong_bao_dong_gia(self):
        pos = [self._pos("APE/USDT:USDT"), self._pos("SOL/USDT:USDT")]
        orders = [_o("SOL/USDT:USDT", "STOP_MARKET"), _o("SOL/USDT:USDT", "TAKE_PROFIT_MARKET")]
        s = OA.summarize(orders, pos, dust={"APE/USDT:USDT"})
        self.assertEqual(s["dust"], ["APE/USDT:USDT"])
        v = OA.verdict(s)
        self.assertIn("BUI", v)
        self.assertNotIn("TRAN", v)

    def test_vi_the_tran_thi_ket_luan_rieng(self):
        pos = [self._pos("SOL/USDT:USDT"), self._pos("ADA/USDT:USDT")]
        orders = [_o("SOL/USDT:USDT", "STOP_MARKET")]
        s = OA.summarize(orders, pos, dust={"APE/USDT:USDT"})
        v = OA.verdict(s)
        self.assertIn("TRAN", v)
        self.assertIn("ADA/USDT:USDT", v)

    def test_chi_con_tp_ma_mat_sl_thi_van_la_tran(self):
        """(28/12, B-121) TP khong chan lo: truoc day 1 lenh TP cung duoc tinh la "da co bao ve"."""
        pos = [self._pos("SOL/USDT:USDT"), self._pos("ADA/USDT:USDT")]
        orders = [_o("SOL/USDT:USDT", "TAKE_PROFIT_MARKET"), _o("ADA/USDT:USDT", "STOP_MARKET")]
        self.assertEqual(OA.summarize(orders, pos)["naked"], ["SOL/USDT:USDT"])

    def test_cap_trong_danh_sach_bui_ma_vi_the_lon_thi_van_bao_tran(self):
        """(28/12, B-121) `dust_skip.json` khong tu xoa: vi the MOI tren cap do khong phai la bui."""
        pos = [{"symbol": "ACE/USDT:USDT", "contracts": 200, "entryPrice": 0.3},
               {"symbol": "S/USDT:USDT", "contracts": 1, "entryPrice": 0.3}]
        s = OA.summarize([], pos, dust={"ACE/USDT:USDT", "S/USDT:USDT"})
        self.assertEqual((s["naked"], s["dust"]), (["ACE/USDT:USDT"], ["S/USDT:USDT"]))

    # (29/12, B-125) Bot quen 4 lenh dang mo gan 8 tieng ma khong ai biet: giu 0 vi the thi trong van khoe.
    def _bon_vi_the(self):
        """ADA + ALGO cua bot, INJ cua nguon khac, WLD mo tay (lenh khong co ma); ZEC da dong, con sot lenh cua bot."""
        pos = [self._pos(s + "/USDT:USDT") for s in ("ADA", "ALGO", "INJ", "WLD")]
        ma = {"ADA": "glowadoptsl1798430329977", "ALGO": "glowsgtp1798509358756", "INJ": "q13s_1", "WLD": None}
        ma["ZEC"] = "glowsgsl1798509358756"
        return pos, [dict(_o(s + "/USDT:USDT", t), clientOrderId=m) for s, m in ma.items()
                     for t in ("STOP_MARKET", "TAKE_PROFIT_MARKET")]

    def test_con_lenh_cua_bot_ma_so_sach_khong_ghi_thi_bao_bi_quen(self):
        pos, orders = self._bon_vi_the()
        so = {"ALGO/USDT:USDT"}
        s = OA.summarize(orders, pos, books=(so, so))
        self.assertEqual((s["forgotten"], s["naked"]), (["ADA/USDT:USDT"], []))
        self.assertIn("QUEN", OA.verdict(s))
        self.assertIn("ADA/USDT:USDT", OA.verdict(s))
        so = {"ALGO/USDT:USDT", "ADA/USDT:USDT"}
        self.assertNotIn("QUEN", OA.verdict(OA.summarize(orders, pos, books=(so, so))))

    def test_vua_mo_hay_vua_dong_trong_luc_doc_san_thi_khong_phai_bi_quen(self):
        pos, orders = self._bon_vi_the()
        du = {"ADA/USDT:USDT", "ALGO/USDT:USDT"}
        for books in ((set(), du), (du, set())):
            self.assertEqual(OA.summarize(orders, pos, books=books)["forgotten"], [], books)

    def test_khong_doc_duoc_so_sach_thi_khong_ket_luan_bi_quen(self):
        pos, orders = self._bon_vi_the()
        for books in ((), (None, set()), (set(), None)):
            self.assertEqual(OA.summarize(orders, pos, books=books)["forgotten"], [], books)

    def test_phan_du_qua_nho_bot_da_thoi_quan_ly_thi_khong_phai_bi_quen(self):
        pos = [{"symbol": "S/USDT:USDT", "contracts": 1, "entryPrice": 0.3}]
        orders = [dict(_o("S/USDT:USDT", "STOP_MARKET"), clientOrderId="glowsgsl1")]
        s = OA.summarize(orders, pos, dust={"S/USDT:USDT"}, books=(set(), set()))
        self.assertEqual((s["forgotten"], s["dust"]), ([], ["S/USDT:USDT"]))

    def test_doc_so_sach(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(OA.load_books(Path(d)), "thieu file = khong biet")
            f = Path(d) / "logs" / "managed_state.json"
            f.parent.mkdir()
            for noi_dung, can in (('{"trades": {}}', set()), ('{"trades": {"ADA/USDT:USDT": {}}}', {"ADA/USDT:USDT"}),
                                  ('{"trades"', None), ('{}', None), ('[]', None)):
                f.write_text(noi_dung, encoding="utf-8")
                self.assertEqual(OA.load_books(Path(d)), can, noi_dung)

    def test_dust_chi_tinh_vi_the_dang_mo(self):
        pos = [self._pos("SOL/USDT:USDT")]
        s = OA.summarize([_o("SOL/USDT:USDT", "STOP_MARKET")], pos,
                         dust={"APE/USDT:USDT"})
        self.assertEqual(s["dust"], [])

    def test_load_dust_doc_va_bo_qua_file_hong(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "logs").mkdir()
            (base / "logs" / "dust_skip.json").write_text(
                json.dumps({"symbols": ["APE/USDT:USDT"], "why": {}}), encoding="utf-8")
            self.assertEqual(OA.load_dust(base), {"APE/USDT:USDT"})
            (base / "logs" / "dust_skip.json").write_text("{hong", encoding="utf-8")
            self.assertEqual(OA.load_dust(base), set())
        self.assertEqual(OA.load_dust(Path("khong/ton/tai")), set())

    def test_khong_dust_thi_van_bao_gon_nhu_cu(self):
        pos = [self._pos("SOL/USDT:USDT")]
        orders = [_o("SOL/USDT:USDT", "STOP_MARKET"), _o("SOL/USDT:USDT", "TAKE_PROFIT_MARKET")]
        s = OA.summarize(orders, pos, dust=set())
        self.assertEqual(OA.verdict(s), "gon (moi vi the dung 2 lenh bao ve)")


class TestChanApiBan(unittest.TestCase):
    """(17/11) Do that: dang bi san chan IP ma van chay `orders_audit` de kiem ke
    ⇒ request cham `-1003` ⇒ Binance keo dai ban **16:33 -> 17:50** (77 phut).
    Cong cu CHI DOC phai doc `logs/api_ban.json` truoc va KHONG goi API.
    """

    def test_doc_moc_ban(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "logs").mkdir()
            (base / "logs" / "api_ban.json").write_text(
                json.dumps({"until": 1794912656.584, "reason": "API_BAN"}),
                encoding="utf-8")
            self.assertAlmostEqual(OA.ban_until(base), 1794912656.584)

    def test_file_hong_hoac_khong_co_thi_fail_open(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "logs").mkdir()
            self.assertEqual(OA.ban_until(base), 0.0)          # khong co file
            (base / "logs" / "api_ban.json").write_text("{hong", encoding="utf-8")
            self.assertEqual(OA.ban_until(base), 0.0)          # file hong

    def test_dang_bi_chan_thi_khong_goi_san(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "logs").mkdir()
            (base / "logs" / "api_ban.json").write_text(
                json.dumps({"until": time.time() + 3600}), encoding="utf-8")
            (base / ".env").write_text(
                "BINANCE_API_KEY=k\nBINANCE_API_SECRET=s\nBINANCE_TESTNET=true\n",
                encoding="utf-8")

            def _no_call(*a, **k):  # neu guard hong thi test no o day
                raise AssertionError("build_client KHONG duoc goi khi dang bi ban")

            with mock.patch.object(OA, "ROOT", base), \
                    mock.patch.object(OA, "LIVE_DIR", base), \
                    mock.patch.object(OA, "build_client", _no_call):
                self.assertEqual(OA.main(["--target", "testnet"]), 3)


if __name__ == "__main__":
    unittest.main()
