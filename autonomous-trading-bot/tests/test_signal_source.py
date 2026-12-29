"""B-099..B-105: tin hieu doc tu san THAT, moi chi bao tinh dung, va bang diem co quyen chan that su."""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import entry_model as EM                    # noqa: E402
import exchange as X                        # noqa: E402
import indicators as I                      # noqa: E402
import learner as L                         # noqa: E402
import turbo_demo as TD                     # noqa: E402
from config import Settings                 # noqa: E402

A, B, BTC = "AAA/USDT:USDT", "BBB/USDT:USDT", "BTC/USDT:USDT"
NOW = 1_798_000_000.0


def series(slope: float, n: int = 1500, price: float = 100.0, end: float | None = None, seed: int = 1) -> dict:
    g = np.random.default_rng(seed)
    last = int((end if end is not None else time.time()) * 1000) // EM.BAR_MS * EM.BAR_MS - EM.BAR_MS
    c = price * np.exp(slope * (np.arange(n) - n) + np.cumsum(g.normal(0, 1e-4, n)))
    o = np.r_[c[0], c[:-1]]
    v = np.full(n, 1000.0)
    return {"ts": last - (n - 1 - np.arange(n)) * EM.BAR_MS, "open": o, "high": np.maximum(o, c) * 1.002,
            "low": np.minimum(o, c) * .998, "close": c, "volume": v, "qvol": v * c, "tbuy": v * .5}


class FakePublic:
    """San that gia lap: tra dung `limit` nen cuoi tinh toi `clock`, nen cuoi dang hinh thanh."""

    def __init__(self, clock):
        self.clock, self.calls, self.fail, self.hole, self.last_response_headers = clock, [], "", 0, {}

    def fapiPublicGetKlines(self, p):
        self.calls.append(dict(p))
        if self.fail:
            raise RuntimeError(self.fail)
        t = int(self.clock[0] * 1000) // EM.BAR_MS * EM.BAR_MS
        ts = [t - i * EM.BAR_MS for i in range(int(p["limit"]))][::-1]
        return [[x, "1", "2", "0.5", str(1 + (x // EM.BAR_MS) % 7), "10", x + EM.BAR_MS - 1, "15", 3, "4", "6", "0"]
                for x in ts]


class TestNenSanThat(unittest.TestCase):
    def setUp(self):
        self.clock = [NOW]
        self.ex = X.BinanceFutures.__new__(X.BinanceFutures)
        self.ex.testnet, self.ex.dry_run = True, False
        self.ex._public = FakePublic(self.clock)
        self.ex._client = SimpleNamespace()                 # san demo: dung toi la AttributeError
        p = mock.patch.object(X.time, "time", lambda: self.clock[0])
        p.start()
        self.addCleanup(p.stop)

    def limits(self):
        return [c["limit"] for c in self.ex._public.calls]

    def test_doc_san_that_va_bo_nen_dang_chay(self):
        k = self.ex.signal_klines(A)
        self.assertEqual(self.ex._public.calls[0], {"symbol": "AAAUSDT", "interval": "15m", "limit": 1500})
        self.assertEqual(len(k["ts"]), 1499)
        self.assertLessEqual(k["ts"][-1] + EM.BAR_MS, NOW * 1000)
        self.assertEqual((k["volume"][-1], k["qvol"][-1], k["tbuy"][-1]), (10.0, 15.0, 4.0))
        self.assertEqual(list(self.ex.klines_cached()), [A])

    def test_lan_sau_chi_xin_phan_con_thieu(self):
        a = self.ex.signal_klines(A)
        self.ex.signal_klines(A)
        self.assertEqual(self.limits(), [1500], "goi lai trong 45 giay khong duoc hoi san")
        self.clock[0] += 40 * 60
        b = self.ex.signal_klines(A)
        self.assertLess(self.limits()[-1], 10)
        self.assertEqual(int(b["ts"][-1] - a["ts"][-1]) // EM.BAR_MS, 3 if (NOW % 900) >= 300 else 2)
        self.assertTrue(np.all(np.diff(b["ts"]) == EM.BAR_MS))

    def test_nghi_lau_qua_thi_lay_lai_tu_dau(self):
        self.ex.signal_klines(A)
        self.clock[0] += 20 * 86400
        k = self.ex.signal_klines(A)
        self.assertEqual(self.limits(), [1500, 1500])
        self.assertTrue(np.all(np.diff(k["ts"]) == EM.BAR_MS))

    def test_loi_thi_nghi_120_giay_va_giu_nen_cu(self):
        self.ex.signal_klines(A)
        self.clock[0] += 1000
        self.ex._public.fail = "-1003 banned"
        with self.assertRaisesRegex(RuntimeError, "-1003"):
            self.ex.signal_klines(A)
        self.clock[0] += 60
        with self.assertRaisesRegex(RuntimeError, "-1003"):
            self.ex.signal_klines(A)
        self.assertEqual(len(self.limits()), 2, "dang nghi thi khong duoc hoi san tiep")
        self.ex._public.fail = ""
        self.clock[0] += 61
        self.ex.signal_klines(A)
        self.assertLess(self.limits()[-1], 10, "nen cu con dung duoc thi khong lay lai tu dau")


def card(path: Path, feature: str = "r24", good: float = .5, bad: float = -.5) -> Path:
    """Bang diem gia: chi mot dai luong co diem — cung chieu lenh thi `good`, nguoc thi `bad`."""
    fs = [{"name": n, "edges": [0.0], "points": [bad, good] if n == feature else [0.0, 0.0]} for n in EM.FEATURES]
    path.write_text(json.dumps({
        "version": 1, "trained_at": "x", "data": {"points": 1, "pairs": 1}, "out_of_sample": {}, "intercept": 0.0,
        "outcome": {"sl_atr_mult": 6.0, "tp_atr_mult": 12.0}, "features": fs,
        "quantiles": [-.5 + i / 100 for i in range(101)]}), encoding="utf-8")
    return path


class TestVongQuet(unittest.TestCase):
    """Chay `turbo_round` THAT (ke ca `_fetch_one`, bang diem, gia dat lenh) tren san gia lap."""

    def run_round(self, *, alpha=-.6, slope=-.0004, cfg_over=None, pairs=(A, B), cached=True, demo_price=None,
                  feature="r24", klines=None, ohlcv=None, funding=0.0, fill=None, held=None,
                  so_du=1000.0, equity_known=True):
        self.entered, self.rows, self.stops, self.demo_calls = [], [], [], []
        ks = {s: series(slope, seed=i + 1) for i, s in enumerate(pairs)}
        ks[BTC] = series(slope, seed=9)
        ks.update(klines or {})
        done = dict(ks) if cached else {}

        def signal(s):
            done[s] = ks[s]
            return ks[s]

        def demo(sym, tf="15m", limit=200):
            self.demo_calls.append((sym, tf, limit))
            if ohlcv is None:
                raise AssertionError("khong duoc phan tich tren nen san demo")
            return ohlcv(sym, tf, limit)

        ex = SimpleNamespace(
            testnet=True, last_error="", fetch_ohlcv=demo, fetch_positions=lambda *a: [],
            _client=SimpleNamespace(fetch_balance=lambda: {"info": {"totalWalletBalance": 1000, "totalInitialMargin": 0}}),
            fetch_balance_usdt=lambda: so_du, quantize_qty=lambda s, q: int(q * 1e6) / 1e6, set_leverage=lambda *a: None,
            set_margin_mode=lambda *a: True, position_qty=lambda *a, **k: 0.0, foreign_activity=lambda s: "",
            stop_tp_orders=lambda *a, **k: self.stops.append(a) or {},
            last_price=lambda s: (demo_price or {}).get(s, float(ks[s]["close"][-1])),
            market_entry=lambda s, d, q: self.entered.append((s, d)) or {"id": "1"})
        if ohlcv is None:
            ex.signal_klines, ex.klines_cached = signal, lambda: dict(done)
        if fill is not None:
            ex._client.fetch_order = lambda oid, s: {"id": oid, "average": fill(s), "status": "closed"}
        cfg = Settings()
        over = dict(dry_run=False, symbols=pairs, extra_symbols=(), balance_usdt=1000.0, max_positions=4, timeframe="15m",
                    max_total_risk_pct=5.0, risk_per_trade_pct=0.4, sl_atr_mult=6.0, tp_atr_mult=12.0, ohlcv_limit=260,
                    max_atr_pct=0.02, scan_batch=0, scan_warmup_sec=0, trend_quality_gate=False, chase_gate=False,
                    strategy_gate=False, econ_event_gate=False, max_fee_ratio=0.0, adopt_external_positions=False,
                    min_alpha_score=0.05, min_notional_usdt=1.0, lessons_enforce=False, signal_candles="real",
                    signal_max_dev_pct=1.0, entry_scorecard="enforce", entry_scorecard_top_pct=20.0,
                    entry_scorecard_path=str(card(Path(tempfile.mkdtemp()) / "card.json", feature)),
                    entries_pause_path=os.path.join(tempfile.mkdtemp(), "none.json"),
                    managed_state_path=os.path.join(tempfile.mkdtemp(), "managed_state.json"))
        for k, v in {**over, **(cfg_over or {})}.items():
            object.__setattr__(cfg, k, v)
        from trade_mgmt import new_trade
        bot = SimpleNamespace(cfg=cfg, exchange=ex, balance=1000.0, equity=1000.0, equity_known=equity_known, managed={},
                              portfolio=SimpleNamespace(positions=dict(held or {})),
                              sentiment=SimpleNamespace(get=lambda *_a: SimpleNamespace(
                                  score=0.0, urgent_bearish=0, headlines=[], n_articles=0, ts=None)))
        bot._managed_for = lambda s, p: bot.managed.setdefault(s, new_trade(s, p.direction, p.entry, p.qty, p.sl, p.tp))
        P = {"heartbeat": lambda *a: None, "tg": lambda *a, **k: None, "log_trade": lambda **k: self.rows.append(k),
             "composite_alpha": lambda *a: alpha, "active_symbols": lambda c: pairs,
             "fetch_oi_funding": lambda s: {"oi": 0.0, "oi_chg_24h": 0.0, "funding": funding, "ls_ratio": 0.0},
             "fetch_liquidations": lambda s: {"dominance": 0.0}, "_DERIV_CACHE": {}, "_LIQ_CACHE": {},
             "agent_veto": lambda *a, **k: {"block": False}, "agent_vote_setup": lambda *a, **k: None,
             "_last_close": {}, "_pending_feats": {}, "_CARD": {}, "_btc_cache": {"ts": 0.0, "df": None},
             "_learner": SimpleNamespace(edge=lambda *a: 0.5)}
        with contextlib.ExitStack() as st:
            for k, v in P.items():
                st.enter_context(mock.patch.object(TD, k, v, create=k == "_CARD"))
            st.enter_context(mock.patch.object(TD.entries_gate, "in_cooldown", lambda *a: (False, "")))
            res = TD.turbo_round(bot)
        self.bot = bot
        return {r["symbol"]: r for r in res}

    # --- (28/12, B-117) von that
    def test_chua_doc_duoc_von_that_lan_nao_thi_khong_mo_lenh(self):
        """Bot vua bat len, san khong tra so du: `balance` van la BALANCE_USDT => co lenh sai voi vi that."""
        res = self.run_round(so_du=None, equity_known=False)
        self.assertEqual(self.entered, [])
        self.assertEqual(res["-"]["status"], "SKIP_DATA")

    def test_da_biet_von_that_thi_mot_lan_doc_hong_khong_chan_lenh(self):
        self.run_round(so_du=None, equity_known=True)
        self.assertEqual(self.entered, [(A, "SHORT"), (B, "SHORT")])

    # --- bang diem
    def test_bang_diem_dong_y_thi_vao_va_ghi_nhat_ky(self):
        self.run_round(alpha=-.6, slope=-.0004)                      # gia giam, lenh SHORT
        self.assertEqual(self.entered, [(A, "SHORT"), (B, "SHORT")])
        info = self.rows[0]["scorecard"]
        self.assertGreater(info["p"], info["thr"])
        self.assertGreater(info["p"], info["opp"])
        self.assertEqual(self.demo_calls, [])

    def test_bang_diem_khong_dong_y_thi_khong_vao(self):
        res = self.run_round(alpha=.6, slope=-.0004)                 # gia giam ma lenh LONG
        self.assertEqual(self.entered, [])
        self.assertEqual((res[A]["status"], res[A]["reason_code"]), ("SKIP_SCORECARD", "SCORECARD_NO"))

    def test_shadow_chi_ghi_khong_chan(self):
        self.run_round(alpha=.6, slope=-.0004, cfg_over={"entry_scorecard": "shadow"})
        self.assertEqual(len(self.entered), 2)
        self.assertLess(self.rows[0]["scorecard"]["p"], self.rows[0]["scorecard"]["thr"])

    def test_tat_thi_chay_nhu_cu(self):
        self.run_round(alpha=.6, slope=-.0004, cfg_over={"entry_scorecard": "off", "entry_scorecard_path": "khong/co"})
        self.assertEqual(len(self.entered), 2)

    def test_thieu_du_lieu_thi_chan_chu_khong_cho_qua(self):
        res = self.run_round(alpha=-.6, cfg_over={"entry_scorecard_path": "khong/co.json"})
        self.assertEqual(res[A]["status"], "SKIP_SCORECARD")
        self.assertIn("chua cham duoc", res[A]["reason"])
        # cap moi niem yet: hai cap kia du lich su nen toan thi truong DU, chi rieng A bi bo qua
        res = self.run_round(alpha=-.6, pairs=(A, B, "CCC/USDT:USDT"), klines={A: series(-.0004, n=EM.MIN_BARS - 1)})
        self.assertEqual({s: r["status"] for s, r in res.items()},
                         {A: "SKIP_SCORECARD", B: "OPENED", "CCC/USDT:USDT": "OPENED"})
        self.assertIn("moi niem yet", res[A]["reason"])
        late = series(-.0004, end=time.time() - 5 * 3600)
        res = self.run_round(alpha=-.6, klines={BTC: late})           # BTC dung hinh 5 gio
        self.assertEqual({r["status"] for r in res.values()}, {"SKIP_SCORECARD"})
        self.assertIn("da cu", res[A]["reason"])
        res = self.run_round(alpha=-.6, pairs=(A, B, "CCC/USDT:USDT"), klines={A: late})
        self.assertEqual((res[A]["status"], res[B]["status"]), ("SKIP_SCORECARD", "OPENED"))
        old = {s: series(-.0004, end=time.time() - 5 * 3600) for s in ("C1/USDT:USDT", "C2/USDT:USDT")}
        res = self.run_round(alpha=-.6, pairs=(A, *old), klines=old)  # 2/3 cap la nen cu 5 gio
        self.assertIn("toan thi truong", res[A]["reason"])
        self.assertEqual(self.entered, [])

    def test_moi_khoi_dong_lay_them_cap_ngoai_dot_quet(self):
        pairs = tuple("P%02d/USDT:USDT" % i for i in range(60))
        res = self.run_round(alpha=-.6, pairs=pairs, cached=False, cfg_over={"scan_batch": 2})
        n = len(self.bot.exchange.klines_cached())
        self.assertEqual(n, 2 + 36 + 1, "2 cap quet + toi da 36 cap lay them + BTC")
        self.assertEqual({r["status"] for r in res.values()}, {"OPENED"}, "38/60 cap da qua 60%")

    # --- gia dat lenh
    def test_sl_tp_tinh_tu_gia_san_demo(self):
        px = float(series(-.0004, seed=1)["close"][-1]) * 1.006
        self.run_round(alpha=-.6, demo_price={A: px})
        p = self.bot.portfolio.positions[A]
        self.assertAlmostEqual(p.entry, px, places=6)
        self.assertAlmostEqual((p.sl - px) / (px - p.tp), .5, places=3)

    def test_gia_demo_lech_qua_thi_bo_qua_cap_do(self):
        px = float(series(-.0004, seed=1)["close"][-1])
        res = self.run_round(alpha=-.6, demo_price={A: px * 1.02})
        self.assertEqual((res[A]["status"], res[A]["reason_code"]), ("SKIP_DATA", "DATA_CONFLICT"))
        self.assertEqual(self.entered, [(B, "SHORT")])
        for bad in (0.0, float("nan")):
            self.assertEqual(self.run_round(alpha=-.6, demo_price={A: bad})[A]["status"], "SKIP_DATA", bad)

    # --- gia khop that (B-106)
    def test_nhat_ky_va_vi_the_ghi_gia_khop_that(self):
        px = float(series(-.0004, seed=1)["close"][-1])
        self.run_round(alpha=-.6, pairs=(A,), fill=lambda s: px * .995, cfg_over={"entry_scorecard": "off"})
        self.assertAlmostEqual(self.rows[0]["entry"], px * .995, places=9)
        self.assertAlmostEqual(self.bot.portfolio.positions[A].entry, px * .995, places=9)
        self.assertAlmostEqual(self.bot.managed[A].entry, px * .995, places=9)

    def test_khong_doc_duoc_gia_khop_thi_giu_gia_ke_hoach_va_canh_bao(self):
        px = float(series(-.0004, seed=1)["close"][-1])
        with self.assertLogs(TD.log, "WARNING") as lg:
            self.run_round(alpha=-.6, pairs=(A,), fill=lambda s: None, cfg_over={"entry_scorecard": "off"})
        self.assertAlmostEqual(self.rows[0]["entry"], px, places=9)
        self.assertTrue(any("GIA KHOP " + A in x for x in lg.output), lg.output)
        self.assertEqual(len(self.stops), 1, "van phai dat SL/TP")

    def test_lenh_thu_tu_co_lai_cho_vua_tran_tong_rui_ro(self):
        from portfolio import Position, total_risk_pct
        def held(risk):
            return {s: Position(s, "SHORT", 100.0, risk / 2, 102.0, 96.0) for s in ("X1/USDT:USDT", "X2/USDT:USDT", "X3/USDT:USDT")}
        over = {"entry_scorecard": "off", "max_total_risk_pct": 1.6}
        res = self.run_round(alpha=-.6, pairs=(A,), held=held(4.08), cfg_over=over)       # khop xau hon 2%
        self.assertEqual(res[A]["status"], "OPENED")
        self.assertAlmostEqual(self.rows[0]["risk_usdt"], 16 - 3 * 4.08, places=2)
        self.assertLessEqual(total_risk_pct(self.bot.portfolio.positions, 1000.0), 1.6 + 1e-6)
        qty = self.bot.portfolio.positions[A].qty
        self.assertEqual((qty, qty), (self.stops[0][2], self.bot.exchange.quantize_qty(A, qty)))
        res = self.run_round(alpha=-.6, pairs=(A,), held=held(4.3), cfg_over=over)        # thieu 22%: chan nhu cu
        self.assertEqual(res[A]["status"], "SKIP_RISK")
        res = self.run_round(alpha=-.6, pairs=(A,), held=held(4.0), cfg_over=over)
        self.assertAlmostEqual(self.rows[0]["risk_usdt"], 4.0, places=2)

    # --- BTC, score100, nen thieu
    def test_regime_btc_va_chot_bien_dong_song_lai(self):
        """B-100: san bo nen dang chay nen xin 60 chi con 59 — ban cu nem loi va im lang ra 0."""
        def like_exchange(sym, tf, limit):
            k = series(-.0004, n=limit - 1)
            return EM.frame(k)
        self.run_round(alpha=-.6, ohlcv=like_exchange, cfg_over={"entry_scorecard": "off"})
        self.assertGreater(self.bot._btc_atr_pct, 0.0)
        self.assertEqual(self.rows[0]["btc_regime"], -1.0)
        self.run_round(alpha=-.6)
        self.assertGreater(self.bot._btc_atr_pct, 0.0)
        self.assertEqual(self.rows[0]["btc_regime"], -1.0)

    def test_score100_cong_diem_cho_short_thuan_xu_huong(self):
        self.run_round(alpha=-.6, slope=-.0004, cfg_over={"entry_scorecard": "off"})
        down = self.rows[0]["score100"]
        self.run_round(alpha=.6, slope=.0004, cfg_over={"entry_scorecard": "off"})
        up = self.rows[0]["score100"]
        self.assertGreater(down, 30)
        self.assertAlmostEqual(down, up, delta=16)                   # khac nhau chi vi mau nen/S-R
        self.run_round(alpha=.6, slope=-.0004, cfg_over={"entry_scorecard": "off"})
        self.assertLess(self.rows[0]["score100"], 0, "LONG nguoc xu huong thi phai bi tru")

    def test_score100_funding_cao_co_loi_cho_short(self):
        off = {"entry_scorecard": "off"}
        got = {}
        for a in (-.6, .6):
            for fund in (0.0, .004):                                 # dam dong LONG dang tra phi cao
                self.run_round(alpha=a, slope=.0004 * np.sign(a), cfg_over=off, funding=fund)
                got[a, fund] = self.rows[0]["score100"]
        self.assertGreater(got[-.6, .004], got[-.6, 0.0])
        self.assertLess(got[.6, .004], got[.6, 0.0])

    def test_score100_cau_truc_va_mau_nen_giam_co_loi_cho_short(self):
        tech = TD.technical_score
        fakes = {30.0: ("structure_score", lambda v: lambda df: {"struct": v, "bos": "NONE"}),
                 10.0: ("technical_score", lambda v: lambda *x: dict(tech(*x), pattern_bias=v))}
        for points, (name, fake) in fakes.items():                   # 15 x 2 va 5 x 2 diem
            got = {}
            for a in (-.6, .6):
                for v in (-1.0, 1.0):
                    with mock.patch.object(TD, name, fake(v)):
                        self.run_round(alpha=a, slope=.0004 * np.sign(a), cfg_over={"entry_scorecard": "off"})
                    got[a, v] = self.rows[0]["score100"]
            self.assertAlmostEqual(got[-.6, -1.0] - got[-.6, 1.0], points, places=1, msg=name)
            self.assertAlmostEqual(got[.6, 1.0] - got[.6, -1.0], points, places=1, msg=name)

    def test_doc_bang_diem(self):
        cfg = SimpleNamespace(entry_scorecard_path="scorecard/entry_scorecard.json", sl_atr_mult=6.0, tp_atr_mult=12.0)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(tempfile.gettempdir())                              # duong dan tinh tu thu muc bot, khong phai cwd
        with mock.patch.object(TD, "_CARD", {}, create=True):
            self.assertEqual(len(TD.load_scorecard(cfg)["features"]), len(EM.FEATURES))
            p = card(Path(tempfile.mkdtemp()) / "c.json")
            cfg.entry_scorecard_path, cfg.sl_atr_mult = str(p), 3.0
            with self.assertLogs(TD.log, "WARNING") as lg:
                TD.load_scorecard(cfg)
            self.assertIn("can hoc lai", lg.output[0])
            card(p, good=.9)
            os.utime(p, (1, 1))
            self.assertEqual(max(max(f["points"]) for f in TD.load_scorecard(cfg)["features"]), .9)

    def test_go_sai_che_do_thi_bao_loi_chu_khong_im_lang_tat(self):
        for name, bad in (("ENTRY_SCORECARD", "enfroce"), ("SIGNAL_CANDLES", "demo")):
            with mock.patch.dict(os.environ, {name: bad}), self.assertRaisesRegex(ValueError, name):
                Settings()

    def test_nen_thieu_o_giua_bi_phat_hien(self):
        self.run_round(alpha=-.6)
        self.assertEqual((self.rows[0]["data_gaps"]["expected"], self.rows[0]["data_gaps"]["missing"]), (260, 0))
        k = series(-.0004, n=1500, seed=1)
        holed = {c: np.delete(v, [1400, 1401, 1402]) for c, v in k.items()}
        self.run_round(alpha=-.6, klines={A: holed})
        self.assertEqual(self.rows[0]["data_gaps"]["missing"], 3)


class TestChiBaoTinhDung(unittest.TestCase):
    def df(self, last2, last):
        rows = [(100, 101, 99, 100)] * 40 + [last2, last]
        d = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
        d["volume"] = 1000.0
        d.insert(0, "ts", pd.to_datetime(np.arange(len(d)) * 900, unit="s"))
        return d

    def test_quet_thanh_khoan_bat_duoc(self):
        self.assertEqual(I.liquidity_sweep(self.df((100, 103, 99.5, 101), (101, 101, 99.5, 100)))["swept"], "HIGH")
        self.assertEqual(I.liquidity_sweep(self.df((100, 100.5, 97, 99), (99, 100.5, 99, 100)))["swept"], "LOW")
        self.assertIsNone(I.liquidity_sweep(self.df((100, 101, 99, 100), (100, 101, 99, 100)))["swept"])

    def test_quet_dinh_tru_diem_quet_day_cong_diem(self):
        """Ca khi diem dang am: ban cu cong nguoc dau nen quet dinh lai lam SHORT yeu di."""
        for slope in (-.0004, .0004):
            df = EM.frame(series(slope), 260)
            with mock.patch.object(I, "liquidity_sweep", lambda d: {"swept": None, "bias": 0.0}):
                base = I.technical_score(df)["score"]
            with mock.patch.object(I, "liquidity_sweep", lambda d: {"swept": "HIGH", "bias": -.6}):
                self.assertLess(I.technical_score(df)["score"], base)
            with mock.patch.object(I, "liquidity_sweep", lambda d: {"swept": "LOW", "bias": .6}):
                self.assertGreater(I.technical_score(df)["score"], base)

    def test_coin_gia_rat_nho_khong_bi_lam_tron_sai(self):
        """BOME ~0,00043: lam tron 6 so lam ATR sai toi 13,5% -> SL/TP va khoi luong sai theo."""
        big, tiny = series(-.0004), series(-.0004)
        for c in ("open", "high", "low", "close"):
            tiny[c] = big[c] * 4.3e-6
        a, b = (I.technical_score(EM.frame(k, 260)) for k in (big, tiny))
        for name in ("atr", "ema50", "ema200", "macd_hist", "vwap"):
            self.assertAlmostEqual(b[name] / 4.3e-6 / a[name], 1.0, places=6, msg=name)

    def test_tu_khoa_tin_tuc_khop_theo_tu(self):
        none = ["New trading strategy targets corporate treasuries", "Security firm praises tourism rebound",
                "Critics slam criticism of Netflix second season", "Retail investors buy more shares",
                "Federal Reserve Board announces approval of application"]
        for h in none:
            f = L.news_features([h])
            self.assertEqual((f["macro_risk"], f["crypto_risk"]), (0.0, 0.0), h)
        for h, key in (("Fed holds interest rates steady", "macro_risk"), ("US CPI rises 3%", "macro_risk"),
                       ("Unemployment hits 5%", "macro_risk"), ("Retail sales beat forecasts", "macro_risk"),
                       ("Bridge hacked for $90M", "crypto_risk"), ("SEC delays ETF decision", "crypto_risk"),
                       ("Whales move 4,000 BTC", "crypto_risk"), ("Exchange delisting hits token", "crypto_risk")):
            self.assertLess(L.news_features([h])[key], 0.0, h)


if __name__ == "__main__":
    unittest.main()
