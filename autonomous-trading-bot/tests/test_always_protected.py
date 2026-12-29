"""Chot B-118 .. B-123 (28/12/2026): vi the cua bot LUC NAO cung nam trong so sach VA co SL/TP tren san.

Chay code THAT (`BinanceFutures`, `TradingBot`, `turbo_demo`) tren mot san gia o muc API cua ccxt: vi the,
lenh dieu kien, gia mark, loi mang va loi tu choi theo kich ban. Khong goi mang; moi file nam trong thu
muc tam; dong ho gia.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
import logging
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ccxt
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bot as botmod  # noqa: E402
import managed_state  # noqa: E402
import position_sync as PS  # noqa: E402
import reconcile  # noqa: E402
import turbo_demo as TD  # noqa: E402
from bot import TradingBot  # noqa: E402
from config import Settings  # noqa: E402
from exchange import BinanceFutures  # noqa: E402
from portfolio import Position  # noqa: E402
from trade_mgmt import new_trade, record_protection  # noqa: E402

LOG = logging.getLogger("test_b118")
NOON = 1798459200.0                       # 28/12/2026 12:00 UTC
A, B, C = "AAA/USDT:USDT", "BBB/USDT:USDT", "CCC/USDT:USDT"
SL, TP = "STOP_MARKET", "TAKE_PROFIT_MARKET"


def loi(code: int, msg: str = "loi") -> RuntimeError:
    return RuntimeError('binance {"code":%d,"msg":"%s"}' % (code, msg))


def mat_mang(*_a) -> RuntimeError:
    return RuntimeError("binance POST https://fapi/v1/order request timed out")


def chan_ip(*_a) -> RuntimeError:
    return RuntimeError('binance 418 I\'m a teapot {"code":-1003,"msg":"Way too many requests; IP banned"}')


class BiTat(BaseException):
    """Tien trinh bot bi giet (taskkill / mat dien): khong khoi `except Exception` nao bat duoc."""


class SanGia:
    """Client ccxt gia. Mac dinh ONE-WAY nhu TESTNET: lenh MARKET `reduceOnly` bi tu choi `-2022`."""

    def __init__(self, dong_ho, hedge=False):
        self.dong_ho, self.hedge = dong_ho, hedge
        self.vt: dict = {}               # (cap, chieu) -> [qty, gia vao]
        self.px: dict = {}               # cap -> gia (mark = khop)
        self.treo: list = []             # lenh dieu kien dang treo
        self.fills: list = []
        self.goi: list = []              # (luc, ten ham, cap, ...) theo dung thu tu
        self.hong: dict = {}             # ten ham ("*" = moi ham) -> danh sach loi | ham(*tham so) tra loi/None
        self.do_sau: dict = {}           # cap -> lenh market ke tiep chi khop duoc bay nhieu
        self.buoc: dict = {}             # cap -> buoc khoi luong (san cat phan le nhu ccxt)
        self.toi_thieu = 0.0             # lenh market duoi bay nhieu USDT thi bi tu choi `-4164`
        self.mu = False                  # dich vu tai khoan hong: vi the + so du tra RONG, KHONG bao loi
        self.sau_khop: dict = {}         # cap -> viec xay ra ngay SAU khi lenh market khop
        self.truoc_khop: dict = {}       # cap -> viec xay ra ngay TRUOC khi lenh market khop

    # --- dung canh ---
    def _goi(self, ten, *a):
        self.goi.append((self.dong_ho(), ten) + a)
        for k in (ten, "*"):
            f = self.hong.get(k)
            e = f(*a) if callable(f) else (f.pop(0) if f else None)
            if e is not None:
                raise e

    def dem(self, *ten) -> int:
        return sum(1 for g in self.goi if g[1] in ten)

    def loai(self, sym) -> set:
        return {o["type"] for o in self.treo if o["symbol"] == sym}

    def _khop(self, sym, side, qty, ps="BOTH"):
        q, px = min(qty, self.do_sau.pop(sym, qty)), self.px[sym]
        self.vua_khop = q
        self.fills.append({"symbol": sym, "side": side, "amount": q, "price": px,
                           "timestamp": int(self.dong_ho() * 1000), "info": {"positionSide": ps}})
        chieu = "LONG" if side == "buy" else "SHORT"
        kia = "SHORT" if chieu == "LONG" else "LONG"
        if (sym, kia) in self.vt and (ps == "BOTH" or ps == kia):
            v = self.vt[(sym, kia)]
            giam = min(v[0], q)
            v[0], q = round(v[0] - giam, 9), round(q - giam, 9)
            if v[0] <= 0:
                del self.vt[(sym, kia)]
        if q > 0 and (ps == "BOTH" or ps == chieu):
            v = self.vt.setdefault((sym, chieu), [0.0, px])
            v[0] = round(v[0] + q, 9)

    @staticmethod
    def _cham(o, px) -> bool:
        xuong = (o["type"] == SL) == (o["side"] == "sell")          # kich hoat khi gia <= moc
        return px <= o["stop"] if xuong else px >= o["stop"]

    def gia(self, sym, px):
        """Gia doi: san tu khop SL/TP dang treo cua cap do."""
        self.px[sym] = px
        for o in [o for o in self.treo if o["symbol"] == sym and self._cham(o, px)]:
            self.treo.remove(o)
            v = self.vt.get((sym, "LONG" if o["side"] == "sell" else "SHORT"))
            if v:
                self._khop(sym, o["side"], min(v[0], o["qty"] or v[0]), o["ps"])

    def amount_to_precision(self, sym, qty):
        """Nhu ccxt that: cat ve 0 thi NEM `InvalidOrder`, khong tra "0"."""
        b = self.buoc.get(sym)
        q = math.floor(qty / b + 1e-9) * b if b else qty
        if q <= 0:
            raise ccxt.InvalidOrder("binance amount of %s must be greater than minimum amount precision of %s" % (sym, b))
        return str(q)

    def load_markets(self):
        return {s: self.market(s) for s in self.buoc}

    def market(self, sym):
        return {"precision": {"amount": self.buoc[sym]}, "limits": {"amount": {"min": self.buoc[sym]}}}

    # --- API ma `BinanceFutures` goi ---
    def fetch_positions(self, symbols=None):
        self._goi("positions", symbols)
        return [{"symbol": s, "side": d.lower(), "contracts": q, "entryPrice": e}
                for (s, d), (q, e) in self.vt.items() if (symbols is None or s in symbols) and not self.mu]

    def create_market_order(self, sym, side, qty, params=None):
        p = params or {}
        self._goi("market", sym, side, qty)
        if self.hedge != ("positionSide" in p):
            raise loi(-4061, "Order's position side does not match user's setting.")
        if p.get("reduceOnly") and not self.hedge:
            raise loi(-2022, "ReduceOnly Order is rejected.")
        qty = float(self.amount_to_precision(sym, qty))
        if qty * self.px[sym] < self.toi_thieu:
            raise loi(-4164, "Order's notional must be no smaller than 5 (unless you choose reduce only).")
        for viec in (self.truoc_khop.pop(sym, None),
                     lambda: self._khop(sym, side, qty, p.get("positionSide", "BOTH")),
                     self.sau_khop.pop(sym, None)):
            if viec:
                viec()
        return {"id": "m%d" % len(self.goi), "status": "open", "average": None,
                "filled": self.vua_khop if self.hedge else 0.0}

    def create_order(self, sym, kieu, side, qty, price=None, params=None):
        p = params or {}
        self._goi(kieu, sym, p["stopPrice"])
        if self.hedge != ("positionSide" in p):
            raise loi(-4061, "Order's position side does not match user's setting.")
        if p.get("closePosition") and not any(s == sym for s, _d in self.vt):
            raise loi(-4509, "TIF GTE can only be used with open positions.")
        o = {"id": "a%d" % len(self.goi), "symbol": sym, "type": kieu, "side": side, "stop": float(p["stopPrice"]),
             "qty": None if p.get("closePosition") else float(self.amount_to_precision(sym, qty)),
             "cid": p["newClientOrderId"], "ps": p.get("positionSide", "BOTH")}
        if self._cham(o, self.px[sym]):
            raise loi(-2021, "Order would immediately trigger.")
        self.treo.append(o)
        return {"id": o["id"], "clientOrderId": o["cid"]}

    def fapiPrivateGetOpenAlgoOrders(self, params=None):
        self._goi("algo")
        raw = (params or {}).get("symbol")
        return [{"algoId": o["id"], "symbol": o["symbol"].replace("/USDT:", ""), "orderType": o["type"],
                 "triggerPrice": o["stop"], "clientAlgoId": o["cid"], "algoStatus": "NEW"}
                for o in self.treo if raw in (None, o["symbol"].replace("/USDT:", ""))]

    def fapiPrivateDeleteAlgoOpenOrders(self, params):
        self._goi("huy_algo", params["symbol"])
        bo = [o for o in self.treo if o["symbol"].replace("/USDT:", "") == params["symbol"]]
        self.treo = [o for o in self.treo if o not in bo]
        return bo

    def fapiPrivateDeleteAlgoOrder(self, params):
        self._goi("huy_mot", params["algoId"])
        self.treo = [o for o in self.treo if o["id"] != params["algoId"]]
        return {"algoId": params["algoId"]}

    def fapiPrivateGetPositionSideDual(self):
        self._goi("dual")
        return {"dualSidePosition": self.hedge}

    def fetch_open_orders(self, sym=None):
        self._goi("open_orders", sym)
        return []

    def cancel_all_orders(self, sym):
        self._goi("cancel_all", sym)
        return []

    def fetch_balance(self):
        self._goi("balance")
        if self.mu:
            return {"info": {}}
        return {"info": {"totalMarginBalance": 5000.0, "totalWalletBalance": 5000.0, "totalInitialMargin": 0.0}}

    def fetch_ticker(self, sym):
        self._goi("ticker", sym)
        return {"last": self.px[sym]}

    def fapiPublicGetPremiumIndex(self, params):
        self._goi("mark", params["symbol"])
        return {"markPrice": next(p for s, p in self.px.items() if s.replace("/USDT:", "") == params["symbol"])}

    def fetch_my_trades(self, sym, since=None, limit=None, params=None):
        self._goi("trades", sym)
        return [f for f in self.fills if f["symbol"] == sym and f["timestamp"] >= (since or 0)]

    def fetch_order(self, oid, sym):
        self._goi("order", sym)
        return {"id": oid, "average": self.px[sym], "status": "closed"}

    def set_leverage(self, *_a):
        return {}


class _Nen(unittest.TestCase):
    """San gia + bot that + vong quet that; phan TIN HIEU duoc thay bang tin hieu co dinh."""

    def setUp(self):
        self.now, self.ngu, self.su_kien = NOON, [], []
        self.san = SanGia(lambda: self.now)
        self.san.px.update({A: 100.0, B: 100.0, C: 100.0})
        self.chieu, self.tin_tuc, self.tin, self.nhip, self.hoi_dong = 0.6, 0.0, [], [], []
        self.ban_toi = 0.0
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)                       # moi duong dan "logs/..." roi vao thu muc tam
        self.addCleanup(os.chdir, cwd)
        os.makedirs("logs")
        self.cfg = dataclasses.replace(
            Settings(), dry_run=False, testnet=True, symbols=(A, B), extra_symbols=(), balance_usdt=1000.0,
            max_positions=4, max_total_risk_pct=20.0, risk_per_trade_pct=0.4, sl_atr_mult=6.0, tp_atr_mult=12.0,
            max_atr_pct=0.02, scan_batch=0, scan_warmup_sec=0, trend_quality_gate=False, chase_gate=False,
            strategy_gate=False, econ_event_gate=False, max_fee_ratio=0.0, min_alpha_score=0.05,
            entry_scorecard="off", signal_candles="exchange", margin_type="", cooldown_sec=0, min_notional_usdt=5.0,
            adopt_positions=True, adopt_external_positions=False, adopt_skip_symbols="", reconcile_journal=True,
            reconcile_min_interval_sec=3600, kill_monitor_only=True, kill_auto_reset_hours=0.0,
            max_daily_loss_pct=6.0, poll_interval_sec=180, risk_state_path="logs/risk_state.json",
            managed_state_path="logs/managed_state.json")
        t = {"score": 0.8, "close": 100.0, "atr": 0.5, "atr_pct": 0.005, "rsi": 55.0}
        df = pd.DataFrame({"ts": pd.to_datetime([1, 2], unit="s"), "close": [100.0, 100.0]})
        thay = {
            "_fetch_one": lambda a: {"sym": a[1], "df": df, "t": dict(t, close=self.san.px[a[1]]), "mtf_b": 1,
                                     "deriv": {}, "liq": {}, "candles_ts": self.now},
            "btc_frames": mock.Mock(side_effect=RuntimeError("khong can BTC trong test")),
            "composite_alpha": lambda *a: self.chieu, "structure_score": lambda d: {"struct": 0.5, "bos": "NONE"},
            "market_regime": lambda d: {"regime": "UPTREND"}, "retest_ok": lambda *a: {"ok": True},
            "signal_score_100": lambda *a: {"grade": "A", "total": 80},
            "derivatives_guard": lambda *a: {"halve": False, "warn": ""},
            "lessons_gate": lambda *a, **k: {"block": False}, "agent_veto": lambda *a, **k: {"block": False},
            "agent_vote_setup": lambda *a, **k: self.hoi_dong.append((self.now, len(self.san.goi))),
            "agent_vote_review": lambda *a, **k: None, "strat_bump": lambda *a, **k: {"n": 1, "wins": 0, "sum_r": 0.0},
            "_learner": SimpleNamespace(edge=lambda *a: 0.5, update=lambda *a: {"n": 1, "w": {}}, n_updates=0,
                                        w={}, b=0.0),
            "tg": lambda _c, m, *a, **k: self.tin.append((len(self.san.goi), str(m))),
            "tg_round": lambda *a, **k: None, "heartbeat": lambda r=None, *a, **k: self.nhip.append((self.now, r or {})),
            "api_ban_until": lambda *a, **k: self.ban_toi, "set_api_ban": lambda *a, **k: False,
            "_last_close": {}, "_pending_feats": {}, "_PROT_TRY": {}, "_PROT_FAIL": {}, "_PROT_LOG": {},
            "_PROT_SEEN": {}, "_MARGIN_DONE": {}, "_btc_cache": {"ts": 0.0, "df": None}, "_scan_first": False}
        for p in ([mock.patch("time.time", lambda: self.now), mock.patch("time.sleep", self._ngu),
                   mock.patch.object(TD.entries_gate, "in_cooldown", lambda *a: (False, "")),
                   mock.patch.object(TD.entries_gate, "paused", lambda *a, **k: (False, ""))]
                  + [mock.patch.object(TD, k, v) for k, v in thay.items()]):
            p.start()
            self.addCleanup(p.stop)

    def _ngu(self, s=0.0):
        """`time.sleep` gia: dong ho nhay tung moc, viec hen gio xay ra dung luc."""
        self.ngu.append(float(s))
        if len(self.ngu) > 400:
            raise BiTat("ngu qua nhieu lan")
        den = self.now + float(s)
        for hen in sorted((h for h in self.su_kien if h[0] <= den), key=lambda h: h[0]):
            self.su_kien.remove(hen)
            self.now = max(self.now, hen[0])
            hen[1]()
        self.now = den

    def san_that(self) -> BinanceFutures:
        ex = BinanceFutures(dry_run=True, testnet=True, protect_trigger="mark")
        ex.dry_run, ex._client = False, self.san
        return ex

    def bot(self) -> TradingBot:
        b = TradingBot(self.cfg, exchange=self.san_that())
        b.equity, b.balance, b.equity_known = 5000.0, 1000.0, True
        b.sentiment = SimpleNamespace(get=lambda *_a: SimpleNamespace(
            score=self.tin_tuc, urgent_bearish=0, headlines=[], n_articles=0, ts=None))
        b.kill.note_equity(5000.0, mode="demo")
        return b

    def giu(self, b, sym=A, chieu="LONG", qty=10.0, sl=95.0, tp=115.0, bao_ve=True, tren_san=None):
        """Vi the bot dang giu: co tren san, trong so sach, trong file state, co SL/TP that."""
        self.san.vt[(sym, chieu)] = [qty if tren_san is None else tren_san, 100.0]
        self.san.fills.append({"symbol": sym, "side": "buy" if chieu == "LONG" else "sell", "amount": qty,
                               "price": 100.0, "timestamp": int(self.now * 1000),
                               "info": {"positionSide": chieu if self.san.hedge else "BOTH"}})
        b.portfolio.positions[sym] = Position(sym, chieu, 100.0, qty, sl, tp)
        mt = b.managed[sym] = new_trade(sym, chieu, 100.0, qty, sl, tp)
        mt.strategy = "A_TEST"
        if bao_ve:
            record_protection(mt, b.exchange.stop_tp_orders(sym, chieu, qty, sl, tp))
        managed_state.save(self.cfg.managed_state_path, b)
        TD.log_trade(event="OPEN", pair=sym, direction=chieu, entry=100.0, qty=qty, sl=sl, tp=tp)
        self.now += 60
        return b

    def nhat_ky(self, loai=None) -> list:
        try:
            with open("logs/journal.jsonl", encoding="utf-8") as f:
                rs = [json.loads(x) for x in f]
        except FileNotFoundError:
            rs = []
        return [r for r in rs if loai in (None, r["event"])]

    def state(self) -> dict:
        return managed_state.load(self.cfg.managed_state_path).get("trades") or {}

    def khong_bi_quen(self, b):
        """Dieu phai LUON dung: vi the nao cua bot con tren san thi nam trong so sach va co SL."""
        for (sym, chieu), (q, _e) in self.san.vt.items():
            self.assertIn(sym, b.portfolio.positions, "vi the con tren san ma bot da quen")
            self.assertIn(sym, b.managed)
            self.assertIn(SL, self.san.loai(sym), "vi the con tren san ma khong co SL")

    def chay_main(self, vong=2, cfg=None, adopt=10):
        self.cfg = cfg or self.cfg

        def tao(_c, exchange):
            self.b = self.bot()
            self.b.equity_known = False
            return self.b
        with mock.patch.object(TD, "Settings", lambda: self.cfg), \
             mock.patch.object(TD, "BinanceFutures", lambda *a, **k: self.san_that()), \
             mock.patch.object(TD, "TradingBot", tao), \
             mock.patch.object(TD, "active_symbols", lambda _c: self.cfg.symbols), \
             mock.patch.object(TD.socket, "setdefaulttimeout", lambda *_a: None), \
             mock.patch.dict(os.environ, {"ADOPT_EVERY_ROUNDS": str(adopt)}), \
             mock.patch.object(sys, "argv", ["turbo_demo.py", "--rounds", str(vong)]):
            try:
                TD.main()
            except BiTat as e:
                self.tat = str(e)
        return self.b

    def lan_dat(self, kieu, tu) -> list:
        return [g[0] - tu for g in self.san.goi if g[1] == kieu and g[0] > tu]

    @staticmethod
    def _dung():
        raise BiTat("het canh")


class TestDongHongThiVanGiu(_Nen):
    """B-118: lenh DONG khong vao duoc thi khong duoc xoa so sach / huy SL-TP."""

    def test_san_chan_ip_luc_dong_het_thi_giu_so_sach_va_sl(self):
        """Dien lai LIVE 20/11 10:28: 4 vi the tien that mat SL va khong ai quan ly 1 gio 44 phut."""
        b = self.giu(self.giu(self.bot(), A), B)
        self.san.hong["*"], da_goi = chan_ip, self.san.dem("positions")
        b._flatten("api errors")
        self.san.hong.clear()
        self.khong_bi_quen(b)
        self.assertEqual(self.san.dem("positions"), da_goi, "dang bi chan IP: goi them la bi chan lau hon")
        self.assertEqual(self.nhat_ky("CLOSE"), [], "chua dong duoc thi khong duoc ghi CLOSE")
        b._flatten("api errors")                                     # san het chan -> dong that
        self.assertEqual((self.san.vt, b.portfolio.positions, b.managed, self.san.treo), ({}, {}, {}, []))
        self.assertEqual(sorted(r["pair"] for r in self.nhat_ky("CLOSE")), [A, B])

    def test_cham_sl_ma_lenh_dong_hong_thi_vong_sau_dong_va_ghi_dung_mot_lan(self):
        b = self.giu(self.bot(), bao_ve=False)
        self.san.px[A] = 94.0
        self.san.hong["market"] = mat_mang
        self.assertEqual(b._monitor(), {})
        self.assertIn(A, b.portfolio.positions)
        self.assertEqual((self.nhat_ky("CLOSE"), b.kill.consec_losses, b.last_exits), ([], 0, {}))
        self.san.hong.clear()
        self.assertEqual(b._monitor(), {A: "SL"})
        self.assertEqual((len(self.nhat_ky("CLOSE")), b.kill.consec_losses, self.san.vt), (1, 1, {}))

    def test_mat_tra_loi_nhung_lenh_dong_da_khop_thi_coi_nhu_da_dong(self):
        b = self.giu(self.bot())

        def rot_mang():
            raise mat_mang()
        self.san.sau_khop[A] = rot_mang
        b._flatten("x")
        self.assertEqual((self.san.vt, b.portfolio.positions, self.san.treo), ({}, {}, []))
        self.assertEqual(len(self.nhat_ky("CLOSE")), 1)

    def test_khong_doc_lai_duoc_vi_the_thi_giu_roi_vong_sau_ghi_theo_fill(self):
        """San nhan lenh dong nhung khong cho doc lai: khong doan la da dong, de fill that noi."""
        b = self.giu(self.bot())
        self.san.sau_khop[A] = lambda: self.san.hong.update(positions=mat_mang)
        b._flatten("x")
        self.assertIn(A, b.portfolio.positions)
        self.san.hong.clear()
        self.assertEqual(PS.settle_vanished(b, self.cfg, LOG), {A: "CLOSE"})
        self.assertEqual((b.portfolio.positions, self.san.treo, len(self.nhat_ky("CLOSE"))), ({}, [], 1))

    def test_san_chi_khop_mot_phan_thi_giu_phan_con_lai(self):
        b = self.giu(self.bot())
        self.san.do_sau[A] = 6.0                                     # so lenh testnet mong: khop 6/10
        b._flatten("x")
        self.assertEqual(b.portfolio.positions[A].qty, 4.0)
        self.khong_bi_quen(b)
        self.assertEqual(self.nhat_ky("CLOSE"), [])
        b._flatten("x")
        self.assertEqual((self.san.vt, self.san.treo), ({}, []))
        self.assertEqual([r["qty"] for r in self.nhat_ky("CLOSE")], [10.0], "mot lenh = mot dong CLOSE")

    def test_nguon_khac_mo_chung_cap_thi_khong_dong_theo(self):
        b = self.giu(self.bot(), tren_san=13.0)                      # 10 cua bot + 3 cua nguon khac
        b._flatten("x")
        self.assertEqual(self.san.vt, {(A, "LONG"): [3.0, 100.0]})
        self.assertEqual((b.portfolio.positions, len(self.nhat_ky("CLOSE"))), ({}, 1))
        self.assertEqual(self.san.dem("market"), 2, "1 lan reduceOnly bi tu choi + 1 lan dong that")

    def test_chot_mot_phan_bi_cat_le_thi_sl_van_phu_het_phan_con_lai(self):
        """B-123. TESTNET 27/12: chot 30% cua 20833 ALT = 6249.9, san chi nhan 6249 ⇒ san con 14584 ma so sach va SL chi
        14583. SL khop xong con 1 hop dong khong SL/TP, khong lenh nao dong duoc: 20 cap trong `dust_skip.json`."""
        self.san.buoc[A] = 1.0
        for khop in (31.0, 3.0):                                     # khop du · so lenh mong chi khop 3
            with self.subTest(khop=khop):
                self.san.gia(A, 100.0)
                b = self.giu(self.bot(), qty=31.0)
                self.san.do_sau[A] = khop
                self.san.gia(A, 105.5)                               # +1.1R ⇒ chot mot phan, SL ve hoa von
                b._monitor()
                self.san.do_sau.clear()
                con = self.san.vt[(A, "LONG")][0]
                self.assertTrue(b.managed[A].partial_done and con < 31.0)
                self.assertEqual((b.portfolio.positions[A].qty, b.managed[A].qty), (con, con))
                self.assertAlmostEqual(b.managed[A].booked_pnl, (31.0 - con) * 5.5, delta=(31.0 - con) * 0.2)
                self.san.gia(A, 99.0)                                # quay dau: SL tren san khop
                self.assertEqual(self.san.vt, {}, "con sot hop dong khong SL/TP")

    def test_san_bao_so_khop_thi_chot_mot_phan_ghi_dung_so_do(self):
        """B-123, tai khoan HEDGE: khong doc lai vi the, chi co `filled` trong tra loi cua san."""
        self.san.hedge = True
        b = self.giu(self.bot(), qty=30.0)
        self.san.do_sau[A] = 3.0
        self.san.gia(A, 105.5)
        b._monitor()
        self.assertEqual(self.san.vt[(A, "LONG")][0], 27.0)
        self.assertEqual((b.portfolio.positions[A].qty, b.managed[A].qty), (27.0, 27.0))

    def test_phan_chot_nho_hon_mot_buoc_thi_chi_doi_sl(self):
        """B-123. Cap co buoc lon (BTC tren LIVE: 0.001 = gan 90 USDT): khong co gi de chot, SL van phai ve hoa von."""
        self.san.buoc[A] = 10.0
        b = self.giu(self.bot(), qty=30.0)                           # 30% = 9 < 10
        self.san.gia(A, 105.5)
        b._monitor()
        self.assertEqual((self.san.dem("market"), b.kill.errors), (0, 0))
        self.assertEqual((b.portfolio.positions[A].qty, b.managed[A].qty, b.managed[A].booked_pnl), (30.0, 30.0, 0.0))
        self.assertEqual([(o["qty"], o["stop"] >= 100.0) for o in self.san.treo if o["type"] == SL], [(30.0, True)])

    def test_so_sach_lech_duoi_mot_buoc_thi_dong_het_ca_phan_le(self):
        self.san.buoc[A] = 1.0
        b = self.giu(self.bot(), qty=15.5, tren_san=16.0)
        b._flatten("x")
        self.assertEqual((self.san.vt, b.portfolio.positions), ({}, {}))

    def test_nguon_khac_giu_dung_mot_buoc_thi_khong_dong_theo(self):
        self.san.buoc[A] = 0.1
        b = self.giu(self.bot(), qty=15.3, tren_san=15.4)
        b._flatten("x")
        self.assertAlmostEqual(self.san.vt[(A, "LONG")][0], 0.1)
        self.assertEqual(b.portfolio.positions, {})

    def test_phan_cua_bot_con_duoi_mot_buoc_thi_coi_nhu_da_dong(self):
        self.san.buoc[A] = 1.0
        b = self.giu(self.bot(), qty=15.5, tren_san=19.0)            # 3 hop dong la cua nguon khac
        b._flatten("x")
        self.assertEqual((self.san.vt[(A, "LONG")][0], b.portfolio.positions), (4.0, {}))

    def test_khop_gan_het_van_giu_phan_con_lai(self):
        b = self.giu(self.bot())
        self.san.do_sau[A] = 9.9                                     # con 0.1 = 10 USDT, van dong duoc
        b._flatten("x")
        self.assertEqual(b.portfolio.positions[A].qty, 0.1)
        self.khong_bi_quen(b)

    def test_sl_khop_gan_het_phan_du_qua_nho_thi_van_ghi_lenh_thua(self):
        """Phan du duoi 5 USDT khong lenh nao dong duoc: lenh thua van phai vao so, chan con treo tren san de yen."""
        b = self.giu(self.bot())
        self.san.toi_thieu, self.san.do_sau[A] = 5.0, 9.96
        self.san.gia(A, 94.0)
        self.assertEqual(TD.manage_open_positions(b, self.cfg, LOG)["closed"], [A])
        self.assertEqual([(r["reason"], r["qty"]) for r in self.nhat_ky("CLOSE")], [("SL", 10.0)])
        self.assertEqual((b.portfolio.positions, b.kill.consec_losses), ({}, 1))
        self.assertEqual((self.san.loai(A), PS.load_dust_skip()), ({TP}, {A}))

    def test_san_cap_nhat_vi_the_cham_mot_nhip_thi_van_ghi_da_dong(self):
        b = self.giu(self.bot())
        b.exchange.position_qty = mock.Mock(side_effect=[10.0] * 3 + [0.0])      # truoc, sau, hoi lai lan 1, lan 2
        b._flatten("x")
        self.assertEqual((b.portfolio.positions, len(self.nhat_ky("CLOSE"))), ({}, 1))

    def test_vi_the_da_het_ma_san_tu_choi_lenh_dong_thi_ghi_da_dong(self):
        """San go niem yet: tat toan vi the roi tu choi moi lenh cua cap do ⇒ khong giu mai trong so sach."""
        b = self.giu(self.bot())
        self.san.vt.clear()
        self.san.px[A] = 94.0                                        # duoi SL 95
        self.san.hong["market"] = lambda *_a: loi(-4140, "Invalid symbol status for opening position.")
        self.assertEqual(b._monitor(), {A: "SL"})
        self.assertEqual((b.portfolio.positions, b.managed, len(self.nhat_ky("CLOSE"))), ({}, {}, 1))

    def test_lenh_dong_lam_lat_chieu_thi_dong_lai_ngay(self):
        """SL khop dung luc bot gui lenh dong ⇒ lenh cua bot mo nguoc chieu, khong ai quan ly vi the do."""
        b = self.giu(self.bot(), bao_ve=False)
        b.exchange._ro_market_rejected = True
        self.san.truoc_khop[A] = lambda: self.san.vt.pop((A, "LONG"))
        b._flatten("x")
        self.assertEqual((self.san.vt, b.portfolio.positions), ({}, {}))

    def test_nho_sai_che_do_tai_khoan_thi_lenh_dong_tu_thu_lai(self):
        """LIVE 20/11: SOL khong dong duoc vi `-4061` — lenh vao va SL/TP da biet thu lai, lenh dong thi chua."""
        self.san.hedge = True
        b = self.giu(self.bot())
        b.exchange._hedge = False                                    # nho sai trong luc bi chan IP
        b._flatten("x")
        self.assertEqual((self.san.vt, b.portfolio.positions, self.san.treo), ({}, {}, []))

    def test_mat_mang_thi_nho_che_do_tai_khoan_da_biet(self):
        self.san.hedge = True
        ex = self.san_that()
        self.assertTrue(ex.hedge_mode())
        self.now += 301
        self.san.hong["dual"] = mat_mang
        self.assertTrue(ex.hedge_mode(), "khong doc duoc thi giu dieu da biet, dung doan la ONE-WAY")

    def test_dao_chieu_tin_tuc_ma_khong_dong_duoc_thi_khong_ghi_so(self):
        b = self.giu(self.bot())
        self.tin_tuc = -0.9
        self.san.hong["market"] = mat_mang
        self.assertEqual(b._monitor(), {})
        self.khong_bi_quen(b)
        self.assertEqual(self.nhat_ky("CLOSE"), [])
        self.san.hong.clear()
        self.assertEqual(b._monitor(), {A: "SENT"})
        self.assertEqual(len(self.nhat_ky("CLOSE")), 1)

    def test_san_che_lenh_dong_qua_nho_thi_van_giu_sl(self):
        """`-4164` (duoi 5 USDT): lenh market khong dong duoc, nhung SL/TP dang treo thi van dong duoc."""
        b = self.giu(self.bot())
        self.san.hong["market"] = lambda *_a: loi(-4164, "Order's notional must be no smaller than 5")
        b._flatten("x")
        self.khong_bi_quen(b)
        self.assertEqual(self.nhat_ky("CLOSE"), [])

    def test_bui_chua_dong_duoc_thi_giu_sl_va_chi_ghi_close_khi_dong_that(self):
        """Truoc day CLOSE duoc ghi TRUOC khi hoi san: moi lan bi tu choi la them 1 dong CLOSE gia."""
        b = self.giu(self.bot(), qty=0.04)                           # 4 USDT < 5
        self.assertEqual(botmod.DUST_MAX_FAILS, 3)
        for hong in [{"market": lambda *_a: loi(-4164)}] + [{"market": mat_mang, "positions": mat_mang}] * 3:
            self.san.hong.update(hong)
            self.assertEqual(b._monitor(), {}, "chua dong duoc ma bao la da dong")
            self.san.hong.clear()
            self.khong_bi_quen(b)
            self.assertEqual(self.nhat_ky("CLOSE"), [])
        self.assertEqual(b._monitor(), {A: "DUST"})
        self.assertEqual((self.san.vt, self.san.treo, b.portfolio.positions), ({}, [], {}))
        self.assertEqual([r["reason"] for r in self.nhat_ky("CLOSE")], ["DUST"])

    def test_bui_khong_the_dong_thi_thoi_quan_ly_nhung_sl_van_con_tren_san(self):
        b = self.giu(self.bot(), qty=0.04)
        self.san.hong["market"] = lambda *_a: loi(-4164)
        for _ in range(botmod.DUST_MAX_FAILS):
            b._monitor()
        self.assertEqual((b.portfolio.positions, b.managed), ({}, {}))
        self.assertEqual(self.san.loai(A), {SL, TP})
        self.assertEqual([r["reason"] for r in self.nhat_ky("CLOSE")], ["DUST"])

    def test_dong_bui_xong_thi_khong_om_phan_cua_nguon_khac(self):
        b = self.giu(self.bot(), qty=0.04, tren_san=3.04)
        b._monitor()
        self.assertEqual((self.san.vt, b.portfolio.positions), ({(A, "LONG"): [3.0, 100.0]}, {}))
        self.assertEqual(self.san.treo, [], "khong dat SL/TP len vi the cua nguon khac")

    def test_khong_dong_duoc_khi_ngat_thi_khoi_dong_lai_van_quan_ly(self):
        """Kill-switch dong het nhung san dang loi -> bot thoat -> bat lai phai nhan lai DUNG vi the do."""
        b = self.giu(self.bot())
        self.san.hong["*"] = chan_ip
        b.kill.trip("api errors")
        TD.halt_on_fatal(b, self.cfg, LOG, "api errors")
        self.san.hong.clear()
        moi = self.bot()
        TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.khong_bi_quen(moi)
        self.assertEqual((moi.managed[A].initial_sl, moi.managed[A].strategy), (95.0, "A_TEST"))


class TestDocLoiKhongLamQuenViThe(_Nen):
    """B-119: doc vi the tren san BI LOI khac voi 'san khong con vi the nao'."""

    def test_doc_loi_luc_khoi_dong_thi_giu_state_va_khong_mo_lenh_moi(self):
        self.giu(self.bot())
        moi = self.bot()
        self.san.hong["positions"] = mat_mang
        for _ in range(2):
            TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.assertIn(A, self.state(), "file state bi xoa: vi the thanh 'cua nguon khac' mai mai")
        self.assertEqual(len([m for _n, m in self.tin if "vi the" in m]), 1, "bao Telegram dung 1 lan")
        res = TD.turbo_round(moi)
        self.assertEqual((res[0]["status"], self.san.dem("market")), ("SKIP_DATA", 0))
        self.san.hong.clear()
        TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.khong_bi_quen(moi)
        self.assertEqual({r["symbol"]: r["status"] for r in TD.turbo_round(moi)}, {A: "SKIP_OPEN", B: "OPENED"})

    def test_loi_khong_co_noi_dung_van_la_loi(self):
        self.giu(self.bot())
        moi = self.bot()
        self.san.hong["positions"] = lambda *_a: TimeoutError()
        TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.assertIn(A, self.state())
        self.assertEqual(moi.exchange.last_error, "TimeoutError")

    def test_su_co_29_12_san_hong_dung_vong_adopt_dinh_ky_thi_khong_quen_lenh(self):
        """TESTNET 29/12 09:58: san khong tra so du + vi the ~3 phut, dung vong ADOPT dinh ky ⇒ bot quen 4 lenh
        dang mo (7 tieng sau moi thay). Hai kieu hong: co bao loi, va tra RONG ma khong bao loi."""
        for kieu in ("bao loi", "tra rong"):
            with self.subTest(kieu=kieu):
                self._san_hong_ba_phut(kieu)
                self.doCleanups()
                self.setUp()

    def _san_hong_ba_phut(self, kieu):
        self.cfg = dataclasses.replace(self.cfg, symbols=(A,))
        self.giu(self.bot())
        luc = {}

        def hong():
            luc["goi"] = len(self.san.goi)
            if kieu == "tra rong":
                self.san.mu = True
            else:
                self.san.hong.update(positions=mat_mang, balance=mat_mang)

        def lanh():
            luc["lanh"] = len(self.san.goi)
            self.san.hong.clear()
            self.san.mu = False
        self.su_kien = [(self.now + 100, hong), (self.now + 300, lanh)]
        b = self.chay_main(vong=5, adopt=1)
        self.khong_bi_quen(b)
        self.assertEqual((b.managed[A].strategy, b.managed[A].initial_sl, b._adopt_due), ("A_TEST", 95.0, ""))
        trong_luc_hong = [g[1] for g in self.san.goi[luc["goi"]:luc["lanh"]]]
        self.assertIn("positions", trong_luc_hong)
        self.assertEqual({"huy_algo", "cancel_all", "market"} & set(trong_luc_hong), set(), "huy SL/TP cua lenh dang mo")
        self.assertEqual(len([m for _n, m in self.tin if "Khong doc duoc vi the" in m]), 1)

    def test_vi_the_bien_mat_khong_dau_vet_thi_10_phut_sau_moi_tin(self):
        """Testnet lam lai tu dau, san go niem yet: khong co lenh khop nao, nhung cung khong giu mai."""
        b = self.giu(self.bot())
        self.san.vt.clear()
        for _ in range(9):
            TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
            self.assertEqual((set(b.managed), self.san.loai(A), TD.entry_hold(b)["status"]), ({A}, {SL, TP}, "SKIP_DATA"))
            self.now += 66
        self.now += 10
        TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        self.assertEqual((b.managed, b.portfolio.positions, self.san.treo, TD.entry_hold(b)), ({}, {}, [], None))

    def test_san_hong_lau_hon_10_phut_thi_van_khong_tin(self):
        """So du cung mat ⇒ dich vu tai khoan dang hong, khong phai vi the da dong: tin la huy SL/TP cua lenh con mo."""
        b = self.giu(self.bot())
        self.san.mu = True
        for _ in range(30):
            TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
            self.now += 66
        self.assertEqual((set(b.managed), self.san.loai(A), TD.entry_hold(b)["status"]), ({A}, {SL, TP}, "SKIP_DATA"))
        with self.assertLogs(TD.log, "WARNING") as nk:               # log phai noi ro vi sao khong doc duoc
            TD.sync_equity(b, self.cfg, b.exchange)
        self.assertIn("khong co truong so du", nk.output[0])
        self.san.mu = False
        TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        self.khong_bi_quen(b)
        self.assertEqual((b.managed[A].strategy, TD.entry_hold(b)), ("A_TEST", None))

    def test_san_dong_luc_bot_tat_thi_co_lenh_khop_nen_tin_ngay(self):
        self.giu(self.bot())
        self.san.gia(A, 94.0)                                        # SL tren san khop luc bot dang tat
        moi = self.bot()
        rep = TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.assertEqual((rep["stale"], moi.managed, TD.entry_hold(moi)), ([A], {}, None))

    def test_chua_xac_nhan_da_dong_thi_giu_ca_ban_ghi_quan_ly(self):
        """Truoc day chi giu `portfolio`, con ban ghi (chien luoc, SL goc) mat ⇒ vong ADOPT sau coi la cua nguon khac."""
        b = self.giu(self.bot())
        self.san.hong["positions"] = mat_mang
        self.assertEqual(PS.adopt(b, [], adopt_external=False)["stale"], [])
        self.assertEqual((b.managed[A].strategy, set(b.portfolio.positions)), ("A_TEST", {A}))

    def test_bo_cap_khoi_danh_sach_quet_thi_vi_the_dang_giu_van_duoc_nhan(self):
        self.giu(self.bot())
        moi = self.bot()
        TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (B, C))
        self.khong_bi_quen(moi)

    def test_danh_sach_bui_cu_khong_lam_roi_vi_the_that(self):
        """TESTNET 28/12: 5 cap nam trong `dust_skip.json` tu 03/12 ma van con trong danh sach quet."""
        PS.add_dust_skip(A, why="bui tu lau")
        b = self.giu(self.bot())
        rep = TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        self.assertEqual(rep["ignored"], [])
        self.khong_bi_quen(b)

    def test_vi_the_bui_that_van_bi_bo_qua(self):
        PS.add_dust_skip(A, why="bui")
        self.san.vt[(A, "LONG")] = [0.02, 100.0]                     # 2 USDT < 5
        b = self.bot()
        self.assertEqual(TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))["ignored"], [A])


class TestNguonKhacVaoNguocChieu(_Nen):
    """(B-124) Lenh LONG cua bot vua dong, nguon khac vao SHORT dung cap do: lenh moi la cua ho, khong dung vao."""

    def _nguon_khac_short(self, gia=96.0):
        self.san.gia(A, 94.0)                                        # SL cua bot khop tren san
        self.now += 5
        self.san.px[A] = gia
        self.san._khop(A, "sell", 7.0)
        self.san.treo.append({"id": "q1", "symbol": A, "type": SL, "side": "buy", "stop": 101.0, "qty": 7.0,
                              "cid": "q13s_1", "ps": "BOTH"})

    def _lenh_cua_ho_con_nguyen(self, b, gia=96.0):
        self.assertEqual(self.san.vt, {(A, "SHORT"): [7.0, gia]})
        self.assertEqual([o["cid"] for o in self.san.treo], ["q13s_1"], "chi con dung cat lo cua ho")
        self.assertEqual((b.managed, b.portfolio.positions, set(b._external_open)), ({}, {}, {A}))
        self.assertEqual((self.san.dem("market"), self.san.dem("huy_algo")), (0, self.huy))
        self.assertEqual([(r["pair"], r["direction"], r["exit_price"]) for r in self.nhat_ky("CLOSE")], [(A, "LONG", 94.0)])
        self.assertEqual(b.kill.consec_losses, 1)

    def test_luc_bot_tat_thi_khoi_dong_lai_khong_nhan_nham(self):
        self.cfg = dataclasses.replace(self.cfg, symbols=(A,))
        b = self.giu(self.bot())
        TD.save_risk_state(self.cfg.risk_state_path, b.kill)         # lan cuoi bot dem chuoi thua
        os.utime(self.cfg.risk_state_path, (self.now, self.now))
        self._nguon_khac_short()
        self.huy = self.san.dem("huy_algo")
        self._lenh_cua_ho_con_nguyen(self.chay_main(vong=1))

    def _dang_chay(self, gia):
        self.cfg = dataclasses.replace(self.cfg, symbols=(A,))
        self.giu(self.bot())
        luc = self.now + 100

        def vao():
            self._nguon_khac_short(gia)
            self.huy = self.san.dem("huy_algo")
        self.su_kien = [(luc, vao)]
        self._lenh_cua_ho_con_nguyen(self.chay_main(vong=2), gia)
        self.assertLessEqual(self.nhat_ky("CLOSE")[0]["recon_at"] - luc, 130, "qua hai phut moi don so")

    def test_dang_chay_thi_hai_phut_sau_da_don_so_ma_khong_huy_cat_lo_cua_ho(self):
        self._dang_chay(96.0)

    def test_dang_chay_ma_gia_van_duoi_sl_cu_thi_khong_dong_bot_lenh_cua_ho(self):
        self._dang_chay(90.0)

    def test_cap_con_vi_the_ma_san_khong_noi_chieu_thi_chua_ghi_bu(self):
        b = self.giu(self.bot())
        self._nguon_khac_short()
        for chieu, ghi in ((None, 0), ("long", 0), ("short", 1)):
            with mock.patch.object(self.san, "fetch_positions",
                                   lambda _s=None: [{"symbol": A, "side": chieu, "contracts": 7.0}]):
                rep = reconcile.reconcile(self.cfg, b.exchange, symbols=[A])
            self.assertEqual((rep["matched"], rep["written"]), (1, ghi), chieu)

    def test_tai_khoan_hai_chieu_thi_van_nhan_dung_phia_cua_bot(self):
        self.san.hedge = True
        self.giu(self.bot())
        self.san.vt = {(A, "SHORT"): [7.0, 96.0], **self.san.vt}     # san tra phia cua ho TRUOC
        moi = self.bot()
        for khoa in ("adopted", "skipped"):                          # luc khoi dong, roi vong dinh ky
            rep = TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
            p = moi.portfolio.positions[A]
            self.assertEqual((rep[khoa], rep["stale"], p.direction, p.qty, p.sl), ([A], [], "LONG", 10.0, 95.0))
            self.assertEqual(rep["external"], [A], "phia SHORT la cua ho")
        self.assertEqual(moi.managed[A].strategy, "A_TEST")


class TestMoLenhLaCoSlTp(_Nen):
    """B-120: mo lenh = ghi so truoc, SL/TP ngay sau khi khop, hong thi thu lai / dong lenh."""

    def test_ghi_state_truoc_khi_gui_lenh_va_dat_sl_tp_truoc_moi_viec_khac(self):
        b, thay = self.bot(), {}
        self.san.truoc_khop[A] = lambda: thay.update(self.state())
        self.cfg = b.cfg = dataclasses.replace(self.cfg, symbols=(A,))
        TD.turbo_round(b)
        self.assertEqual((thay[A]["strategy"] != "", thay[A]["sl"], thay[A]["tp"]), (True, 97.0, 106.0))
        ten = [g[1] for g in self.san.goi]
        xong = ten.index(TP) + 1                                     # so lan goi san khi SL + TP da nam tren san
        self.assertLess(ten.index("market"), ten.index(SL))
        self.assertNotIn("order", ten[:xong], "hoi gia khop truoc khi dat SL")
        self.assertTrue(all(n >= xong for n, _m in self.tin), "gui Telegram truoc khi dat SL/TP")
        self.assertTrue(all(n >= xong for _t, n in self.hoi_dong), "hoi hoi dong AI truoc khi dat SL/TP")
        self.assertEqual(self.state()[A]["prot_ids"].keys(), {"sl", "tp"})

    def test_bot_bi_giet_ngay_sau_khi_khop_thi_bat_lai_van_la_lenh_cua_bot(self):
        def tat():
            raise BiTat()
        self.san.sau_khop[A] = tat
        with self.assertRaises(BiTat):
            TD.turbo_round(self.bot())
        self.assertIn((A, "LONG"), self.san.vt)
        moi = self.bot()
        TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B))
        self.khong_bi_quen(moi)
        self.assertEqual((moi.managed[A].sl, moi.managed[A].tp), (97.0, 106.0), "phai dung SL/TP da tinh luc vao")
        self.assertEqual([r["pair"] for r in self.nhat_ky("OPEN")], [A])

    def test_bot_bi_giet_truoc_khi_gui_lenh_thi_khong_con_dau_vet(self):
        def tat():
            raise BiTat()
        self.san.truoc_khop[A] = tat
        with self.assertRaises(BiTat):
            TD.turbo_round(self.bot())
        moi = self.bot()
        TD.recover_stale(self.cfg, moi.exchange, LOG, TD.adopt_now(moi, self.cfg, moi.exchange, LOG, (A, B)))
        self.assertEqual((moi.managed, self.state(), self.nhat_ky()), ({}, {}, []))

    def test_dat_sl_hong_thi_thu_lai_ngay_trong_vai_giay(self):
        b, t0 = self.bot(), self.now
        self.san.hong[SL] = [loi(-1007), loi(-1007)]
        TD.turbo_round(b)
        self.khong_bi_quen(b)
        self.assertEqual({s: self.san.loai(s) for s in (A, B)}, {A: {SL, TP}, B: {SL, TP}})
        self.assertLessEqual(self.now - t0, 10.0)

    def test_dat_duoc_sl_nhung_hong_tp_thi_chi_dat_bu_tp(self):
        b = self.bot()
        self.san.hong[TP] = [loi(-1007), loi(-1007)]
        TD.turbo_round(b)
        self.assertEqual(sorted(o["type"] for o in self.san.treo if o["symbol"] == A), [SL, TP])

    def test_sl_da_vao_ma_mat_tra_loi_thi_khong_dat_trung(self):
        """(B-071) LIVE tung co 4 lenh SL/TP tren ETH vi 'khong doc duoc' bi hieu la 'khong co'."""
        that = self.san.create_order

        def dat(*a, **k):
            self.san.create_order = that
            that(*a, **k)
            self.san.hong["algo"] = [mat_mang()]
            raise mat_mang()
        self.san.create_order = dat
        self.cfg = dataclasses.replace(self.cfg, symbols=(A,))
        TD.turbo_round(self.bot())
        self.assertEqual(sorted(o["type"] for o in self.san.treo), [SL, TP])

    def test_san_khong_nhan_sl_thi_dong_lenh_ngay_va_nghi_30_phut(self):
        b = self.bot()
        self.san.hong[SL] = lambda *_a: loi(-4045, "Reach max stop order limit.")
        res = TD.turbo_round(b)
        self.assertEqual((self.san.vt, b.portfolio.positions, b.managed), ({}, {}, {}))
        self.assertEqual([(r["event"], r["pair"], r.get("reason")) for r in self.nhat_ky()],
                         [("OPEN", A, None), ("CLOSE", A, "NO_SL")], "khong duoc mo tiep cap thu hai")
        self.assertEqual(res[-1]["reason_code"], "SL_TP_MISSING")
        self.assertTrue(any("cat lo" in m for _n, m in self.tin))
        self.san.hong.clear()
        self.now += 1700
        self.assertEqual(TD.turbo_round(b)[0]["status"], "PAUSED")
        self.now += 200
        self.assertEqual({r["status"] for r in TD.turbo_round(b)}, {"OPENED"})

    def test_khong_biet_sl_da_vao_chua_thi_khong_dong_oan(self):
        """Dat SL loi mang va cung khong doc lai duoc: giu trong so sach, phut sau soi lai."""
        b = self.bot()
        self.san.sau_khop[A] = lambda: self.san.hong.update({SL: mat_mang, "algo": [mat_mang() for _ in range(3)]})
        TD.turbo_round(b)
        self.assertEqual((set(b.portfolio.positions), self.nhat_ky("CLOSE")), ({A}, []),
                         "chua biet lenh A da co SL chua thi khong mo them lenh B")
        self.san.hong.clear()
        TD.manage_open_positions(b, self.cfg, LOG)
        self.khong_bi_quen(b)

    def test_mat_tra_loi_nhung_vi_the_da_mo_thi_ghi_nhan_va_dat_sl_tp(self):
        def rot_mang():
            raise mat_mang()
        b = self.bot()
        self.san.sau_khop[A] = rot_mang
        res = {r["symbol"]: r for r in TD.turbo_round(b)}
        self.assertEqual((res[A]["status"], res[A].get("recovered")), ("OPENED", True))
        self.khong_bi_quen(b)
        self.assertEqual([r["pair"] for r in self.nhat_ky("OPEN")], [A, B])

    def test_mat_tra_loi_va_khong_doc_duoc_vi_the_thi_khong_quen(self):
        for e in (mat_mang(), loi(-1007, "Send status unknown; execution status unknown.")):
            with self.subTest(e=str(e)):
                self._khong_ro_lenh_vao(e)
                self.doCleanups()
                self.setUp()

    def _khong_ro_lenh_vao(self, e):
        def rot_mang():
            self.san.hong["positions"] = mat_mang
            raise e
        b = self.bot()
        self.san.sau_khop[A] = rot_mang
        res = {r["symbol"]: r["status"] for r in TD.turbo_round(b)}
        self.assertEqual(res, {A: "ORDER_FAILED"}, "chua ro lenh A thi khong mo them lenh B")
        self.assertIn(A, self.state())
        TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        self.assertEqual(len([m for _n, m in self.tin if "vi the" in m]), 1, "van chua doc duoc thi phai bao")
        self.san.hong.clear()
        TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        self.khong_bi_quen(b)

    def test_khong_ghi_duoc_state_thi_khong_gui_lenh(self):
        """Khong ghi duoc so ma van mo lenh: bot bi tat la vi the thanh 'cua nguon khac'."""
        self.cfg = dataclasses.replace(self.cfg, managed_state_path="logs")      # la thu muc nen ghi hong
        res = TD.turbo_round(self.bot())
        self.assertEqual(({r["status"] for r in res}, self.san.dem("market")), ({"ORDER_FAILED"}, 0))

    def test_moc_tp_am_thi_khong_vao_lenh(self):
        """Hinh hoc cu 14/69: APR SHORT 22/10 co TP = -4% gia. San khong nhan, `_rearm_missing` cung bo qua."""
        self.chieu = -0.6
        self.cfg = dataclasses.replace(self.cfg, tp_atr_mult=210.0)                # ATR 0,5% gia ⇒ TP = -5
        res = TD.turbo_round(self.bot())
        self.assertEqual(({r["status"] for r in res}, self.san.dem("market")), ({"SKIP_DATA"}, 0))

    def test_san_tu_choi_lenh_vao_thi_khong_de_lai_dau_vet(self):
        b = self.bot()
        self.san.hong["market"] = lambda s, *_a: loi(-2019, "Margin is insufficient.") if s == A else None
        res = {r["symbol"]: r["status"] for r in TD.turbo_round(b)}
        self.assertEqual(res, {A: "ORDER_FAILED", B: "OPENED"})
        self.assertEqual((set(b.managed), set(self.state())), ({B}, {B}))

    def test_san_tu_choi_dung_luc_nguon_khac_vao_cung_cap_thi_khong_nhan_nham(self):
        def tu_choi(s, *_a):
            if s == A:
                self.san.vt[(A, "LONG")] = [3.0, 100.0]              # vi the cua nguon khac
                return loi(-2019, "Margin is insufficient.")
        b = self.bot()
        self.san.hong["market"] = tu_choi
        res = {r["symbol"]: r["status"] for r in TD.turbo_round(b)}
        self.assertEqual(res, {A: "ORDER_FAILED", B: "OPENED"})
        self.assertEqual((set(b.portfolio.positions), self.san.loai(A)), ({B}, set()))


class TestCanhGiuaHaiVong(_Nen):
    """B-121: SL/TP mat hoac bi vuot qua giua hai vong thi khong doi het giac ngu."""

    def test_mat_sl_giua_hai_vong_thi_mot_phut_sau_da_co_lai(self):
        self.chieu = 0.0
        self.giu(self.bot())
        mat = self.now + 10
        self.su_kien.append((mat, lambda: self.san.treo.clear()))
        b = self.chay_main()
        self.khong_bi_quen(b)
        self.assertLessEqual(min(self.lan_dat(SL, mat)), 61.0)
        self.assertEqual(sum(self.ngu), 180.0, "van ngu du mot nhip nhu cu")

    def test_ngat_giao_dich_van_canh_sl_giua_hai_vong(self):
        b = self.giu(self.bot())
        b.kill.trip("5 consecutive losses (test)")
        TD.save_risk_state(self.cfg.risk_state_path, b.kill)
        mat = self.now + 10
        self.su_kien += [(mat, lambda: self.san.treo.clear()), (mat + 400, self._dung)]
        self.chay_main()
        self.assertLessEqual(min(self.lan_dat(SL, mat)), 61.0)

    def test_sl_chi_khop_mot_phan_thi_phan_con_lai_dong_trong_mot_phut(self):
        """So lenh testnet mong: SL chay nhung chi khop 6/10, lenh SL mat, 4 hop dong con lai tran."""
        self.chieu = 0.0
        self.giu(self.bot())
        cham = self.now + 10

        def sl_khop_mot_phan():
            self.san.do_sau[A] = 6.0
            self.san.gia(A, 94.0)
        self.su_kien.append((cham, sl_khop_mot_phan))
        self.chay_main()
        self.assertEqual(self.san.vt, {})
        self.assertLessEqual(max(g[0] for g in self.san.goi if g[1] == "market") - cham, 61.0)
        self.assertEqual([(r["pair"], r["qty"]) for r in self.nhat_ky("CLOSE")], [(A, 10.0)])

    def test_chot_mot_phan_ma_dat_lai_sl_hong_thi_trong_mot_phut_co_lai(self):
        """Chot mot phan = huy SL/TP cu roi dat bo moi: dat hong thi soi lai ngay, khong doi het vong."""
        b = self.giu(self.bot())
        self.san.hong[SL] = [loi(-1007)]
        self.san.gia(A, 105.5)
        t0 = self.now
        TD.manage_open_positions(b, self.cfg, LOG)
        if not {SL, TP} <= self.san.loai(A):
            TD.guarded_sleep(b, self.cfg, LOG, 180.0)
        self.assertTrue(b.managed[A].partial_done)
        self.assertEqual(self.san.loai(A), {SL, TP})
        dat = [g[0] for g in self.san.goi if g[1] == SL]
        self.assertLessEqual(dat[-1] - t0, 61.0)

    def test_san_vua_dong_thi_khong_dat_lai_sl_va_ghi_so_ngay(self):
        """Do that TESTNET: 4 lan `-4509` vi dat lai SL cho vi the san vua dong."""
        self.chieu = 0.0
        self.giu(self.bot())
        dat, cham = self.san.dem(SL), self.now + 10
        self.su_kien.append((cham, lambda: self.san.gia(A, 94.0)))
        self.chay_main()
        self.assertEqual(self.san.dem(SL) - dat, 1, "chi 1 lan dat lai luc khoi dong, khong dat them sau khi san dong")
        cl = self.nhat_ky("CLOSE")
        self.assertEqual([(r["pair"], r["reason"]) for r in cl], [(A, "SL")])
        self.assertEqual(self.san.treo, [], "TP con lai phai duoc huy")
        self.assertLessEqual(min(g[0] for g in self.san.goi if g[1] == "trades" and g[0] > cham) - cham, 61.0)

    def test_gia_da_vuot_moc_thi_dong_ngay_trong_vong(self):
        """`-2021`: 7 lan TESTNET, 12 lan LIVE — vi the nam khong SL toi vong sau du gia da qua moc."""
        b = self.giu(self.bot(), bao_ve=False)
        self.san.hong["algo"] = lambda: self.san.px.update({A: 94.0})     # gia vuot SL ngay sau khi bot xem gia
        rep = TD.manage_open_positions(b, self.cfg, LOG)
        self.assertEqual((rep["closed"], rep["mon"].get(A)), ([A], "SL"))
        self.assertEqual((self.san.vt, b.portfolio.positions), ({}, {}))

    def test_doc_vi_the_loi_luc_khoi_dong_thi_vong_lap_tu_doc_lai(self):
        self.giu(self.bot())
        self.san.hong["positions"] = [mat_mang() for _ in range(3)]
        b = self.chay_main(vong=3)
        self.khong_bi_quen(b)
        self.assertEqual(b.managed[A].strategy, "A_TEST")
        self.assertIn(A, self.state())
        doc = [g[0] for g in self.san.goi if g[1] == "positions"][:4]
        self.assertLessEqual(doc[-1] - doc[0], 125.0, "doc loi thi mot phut sau doc lai, khong doi het nhip")

    def test_ngat_giao_dich_ma_doc_vi_the_loi_thi_cung_tu_doc_lai(self):
        b = self.giu(self.bot())
        b.kill.trip("5 consecutive losses (test)")
        TD.save_risk_state(self.cfg.risk_state_path, b.kill)
        self.san.hong["positions"] = [mat_mang() for _ in range(2)]
        self.su_kien.append((self.now + 400, self._dung))
        self.khong_bi_quen(self.chay_main())

    def test_dang_bi_chan_ip_thi_khong_goi_san_luc_ngu(self):
        self.giu(self.bot())
        b = self.bot()
        TD.adopt_now(b, self.cfg, b.exchange, LOG, (A, B))
        n, self.ban_toi = len(self.san.goi), self.now + 9999
        TD.guarded_sleep(b, self.cfg, LOG, 180, {"round": 7, "phase": "end"})
        self.assertEqual((len(self.san.goi) - n, sum(self.ngu)), (0, 180.0))

    def test_khong_giu_vi_the_nao_thi_ngu_khong_goi_san(self):
        TD.guarded_sleep(self.bot(), self.cfg, LOG, 180, {})
        self.assertEqual((len(self.san.goi), sum(self.ngu)), (0, 180.0))

    def test_nhip_tim_luc_canh_giu_nguyen_vong_va_von(self):
        """Watchdog 360 giay: mang hong lam moi lan soi cham lai, phai co nhip moi, dung ghi mat `round`."""
        b = self.giu(self.bot())
        TD.guarded_sleep(b, self.cfg, LOG, 180, {"round": 7, "phase": "end", "equity": 5000.0})
        self.assertTrue(self.nhip)
        self.assertEqual({json.dumps(r) for _t, r in self.nhip},
                         {json.dumps({"round": 7, "phase": "end", "equity": 5000.0})})


class TestLiveBiChanVanCanhViThe(_Nen):
    """B-122: LIVE khong du dieu kien giao dich (interlock) ma con vi the thi van phai co nguoi canh."""

    def setUp(self):
        super().setUp()
        self.cfg = dataclasses.replace(self.cfg, testnet=False, protect_trigger="last")

    def _chan(self):
        return mock.patch.object(TD, "live_guard_enforce", lambda *_a, **_k: {"ok": False, "blockers": ["PF 0.9 < 1.05"]})

    def test_con_vi_the_thi_quan_ly_toi_khi_dong_het(self):
        self.giu(self.bot())
        mat, cham = self.now + 10, self.now + 700
        self.su_kien += [(mat, lambda: self.san.treo.clear()), (cham, lambda: self.san.gia(A, 94.0))]
        with self._chan():
            b = self.chay_main()
        self.assertLessEqual(min(self.lan_dat(SL, mat)), 61.0)
        self.assertEqual([(r["pair"], r["reason"]) for r in self.nhat_ky("CLOSE")], [(A, "SL")])
        self.assertEqual((b.portfolio.positions, self.san.dem("market")), ({}, 0), "khong bao gio mo lenh moi")

    def test_khong_co_vi_the_thi_thoat_nhu_cu(self):
        with self._chan():
            self.chay_main()
        self.assertEqual((self.ngu, self.san.dem("market")), ([], 0))


class TestDuongCuChiChayThu(unittest.TestCase):
    """B-120: `main.py` mo lenh ma khong co vong canh SL/TP, khong ADOPT, khong interlock LIVE."""

    def test_main_py_khong_gui_lenh_that(self):
        spec = importlib.util.spec_from_file_location("main_cu", ROOT / "main.py")
        cu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cu)
        for args in (["main.py"], ["main.py", "--once"]):
            with self.subTest(args=args), mock.patch.object(cu, "Settings", lambda: SimpleNamespace(dry_run=False)), \
                 mock.patch.object(cu, "TradingBot", side_effect=AssertionError("khong duoc chay bot that")), \
                 mock.patch.object(sys, "argv", args), self.assertRaises(SystemExit):
                cu.main()


if __name__ == "__main__":
    unittest.main()
