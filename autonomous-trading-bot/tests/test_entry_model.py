"""B-099: bang diem vao lenh — dung chi bao cua bot, khong nhin tuong lai, sai cau truc thi bao loi."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import entry_model as EM            # noqa: E402
import indicators as I              # noqa: E402
import learner as L                 # noqa: E402
import scorecard_train as ST        # noqa: E402

CARD = ROOT / "scorecard" / "entry_scorecard.json"
T0 = 1_780_000_200_000 // EM.HOUR_MS * EM.HOUR_MS


def candles(seed: int, n: int = 1500, price: float = 100.0, vol: float = 0.004, drift: float = 0.0) -> dict:
    g = np.random.default_rng(seed)
    c = price * np.exp(np.cumsum(g.normal(drift, vol, n)))
    o = np.r_[price, c[:-1]] * (1 + g.normal(0, vol / 5, n))
    h = np.maximum(o, c) * (1 + np.abs(g.normal(0, vol / 2, n)))
    l = np.minimum(o, c) * (1 - np.abs(g.normal(0, vol / 2, n)))
    v = np.exp(g.normal(8, 0.7, n))
    return {"ts": T0 + np.arange(n) * EM.BAR_MS, "open": o, "high": h, "low": l, "close": c, "volume": v,
            "qvol": v * c, "tbuy": v * np.clip(g.normal(.5, .08, n), .05, .95)}


class TestCungMotChiBao(unittest.TestCase):
    """Bang diem hoc tren `features()`; bot dung `indicators`/`learner`. Hai ben phai ra CUNG so."""

    def test_trung_voi_ham_cua_bot(self):
        hit = dict.fromkeys(("sweep", "near", "cndl", "vc", "bos", "struct", "rt"), 0)
        for seed in range(60):
            n = 1300 + seed * 3
            k = candles(seed, n, vol=(.0015, .004, .009)[seed % 3], drift=(-1e-4, 0, 1e-4)[seed % 3])
            f = EM.last_row(EM.features(k))
            df = EM.frame(k, 260)
            t, st = I.technical_score(df), L.structure_score(df)
            same = {"score": t["score"], "trend": 1.0 if t["ema50"] > t["ema200"] else -1.0,
                    "rsi": t["rsi"] - 50, "st": t["supertrend_dir"], "adx": t["adx"], "vwma": t["vwma_dir"],
                    "vr": t["vol_ratio"], "vc": float(t["vol_confirm"]), "cndl": t["pattern_bias"],
                    "near": {"S": 1.0, "R": -1.0}.get(t["near_sr"], 0.0), "atrp": t["atr_pct"],
                    "sweep": float(np.sign(t["sweep_bias"])), "struct": st["struct"],
                    "bos": {"BOS_UP": 1.0, "BOS_DOWN": -1.0}.get(st["bos"], 0.0),
                    "htf": float(I.mtf_trend(None, "X", "1h", 60, base_df=df, base_tf="15m")["bias"]),
                    "rtL": float(I.retest_ok(df, "LONG")["ok"]), "rtS": float(I.retest_ok(df, "SHORT")["ok"])}
            for name, want in same.items():
                tol = {"adx": .06, "rsi": .02, "vr": .002, "score": 2e-4}.get(name, 1e-5)
                self.assertAlmostEqual(f[name], want, delta=tol, msg="%s seed=%d" % (name, seed))
            for name in hit:
                hit[name] += bool(f["rtL"] or f["rtS"]) if name == "rt" else f[name] != 0
        self.assertTrue(all(hit.values()), "co chi bao khong bao gio bat trong 60 mau: %s" % hit)

    def test_khong_nhin_tuong_lai(self):
        k, b = candles(3), candles(4)
        full = EM.features(k, EM.btc_context(b), {"m24": .01, "m168": .02, "m336": -.03})
        for cut in (1100, 1333):
            part = EM.features({c: v[:cut] for c, v in k.items()},
                               EM.btc_context({c: v[:cut] for c, v in b.items()}),
                               {"m24": .01, "m168": .02, "m336": -.03})
            for name in part:
                self.assertAlmostEqual(float(part[name][-1]), float(full[name][cut - 1]), places=7, msg=name)

    def test_moi_dai_luong_deu_co_nhom_va_khong_trung(self):
        self.assertEqual(sorted(EM.GROUP_OF), sorted(EM.FEATURES))
        self.assertEqual(len(EM.FEATURES), len(set(EM.FEATURES)))


class TestNen(unittest.TestCase):
    def rows(self, k, a, b):
        return [[int(k["ts"][i]), *("%.10f" % k[c][i] for c in ("open", "high", "low", "close", "volume")),
                 int(k["ts"][i]) + EM.BAR_MS - 1, "%.10f" % k["qvol"][i], 9, "%.10f" % k["tbuy"][i], "0", "0"]
                for i in range(a, b)]

    def test_bo_nen_dang_hinh_thanh(self):
        k = candles(1, 10)
        now = k["ts"][-1] + EM.BAR_MS - 1                  # con 1 mili giay nua nen cuoi moi dong
        got = EM.parse_klines(self.rows(k, 0, 10), now)
        self.assertEqual(len(got["ts"]), 9)
        self.assertAlmostEqual(got["tbuy"][-1], k["tbuy"][8], places=6)
        self.assertAlmostEqual(got["qvol"][-1], k["qvol"][8], places=4)
        self.assertEqual(len(EM.parse_klines(self.rows(k, 0, 10), now + 1)["ts"]), 10)

    def test_ghep_duoi_va_phat_hien_ho(self):
        k = candles(2, 60)
        cut = lambda a, b: {c: v[a:b] for c, v in k.items()}                        # noqa: E731
        got = EM.merge_klines(cut(0, 50), cut(47, 55), limit=52)
        self.assertEqual(list(got["ts"]), list(k["ts"][3:55]))
        self.assertTrue(np.array_equal(got["close"], k["close"][3:55]))
        self.assertIsNone(EM.merge_klines(cut(0, 50), cut(51, 60)))                 # thieu nen thu 50
        self.assertIsNotNone(EM.merge_klines(cut(0, 50), cut(50, 60)))


class TestToanThiTruong(unittest.TestCase):
    def test_trung_vi_va_do_phu(self):
        ks = {}
        for i, up in enumerate((.10, .20, -.30)):
            k = candles(i, 1400)
            k["close"] = np.where(np.arange(1400) < 1400 - 96, 1.0, 1.0 + up)
            ks["C%d" % i] = k
        now = float(ks["C0"]["ts"][-1] + EM.BAR_MS)
        m = EM.market_context(ks, now, total=5)
        self.assertTrue(m["ok"])
        self.assertAlmostEqual(m["m24"], .10)
        self.assertFalse(EM.market_context(ks, now, total=6)["ok"], "3/6 cap < 60%% thi chua duoc cham")
        self.assertFalse(EM.market_context(ks, now + 3 * EM.HOUR_MS, total=3)["ok"], "nen cu 3 gio khong duoc tinh")

    def test_btc_tre_mot_nen_van_dung_so_gan_nhat(self):
        b, k = candles(7), candles(8)
        ctx = EM.btc_context({c: v[:-1] for c, v in b.items()})
        f = EM.features(k, ctx)
        self.assertNotEqual(f["btc24"][-1], 0.0)
        self.assertEqual(f["btc24"][-1], ctx["btc24"][-1])
        old = EM.btc_context({c: v[:-6] for c, v in b.items()})
        self.assertEqual(EM.features(k, old)["btc24"][-1], 0.0, "BTC cu hon 1 gio thi khong duoc dung")


class TestBangDiem(unittest.TestCase):
    def setUp(self):
        self.card = EM.load_card(CARD)
        self.row = EM.last_row(EM.features(candles(11), EM.btc_context(candles(12)),
                                           {"m24": -.02, "m168": -.05, "m336": -.08}))

    def _save(self, card):
        p = Path(tempfile.mkdtemp()) / "c.json"
        p.write_text(json.dumps(card), encoding="utf-8")
        return p

    def test_bang_di_kem_dat_kiem_dinh_ngoai_mau(self):
        o = self.card["out_of_sample"]
        self.assertGreater(o["gap_ci90"][0], 0, "lenh duoc dong y phai hon ro rang lenh khong dong y")
        self.assertGreater(o["er_agree_ci90"][0], 0)
        self.assertEqual((self.card["outcome"]["sl_atr_mult"], self.card["outcome"]["tp_atr_mult"]), (6.0, 12.0))
        self.assertGreater(self.card["data"]["points"], 1_000_000)

    def test_bang_hong_thi_bao_loi(self):
        def broken(change):
            c = copy.deepcopy(self.card)
            change(c)
            return self._save(c)
        for name, change in {
            "thieu dai luong": lambda c: c["features"].pop(),
            "ten la": lambda c: c["features"][0].update(name="khong_co"),
            "lech so bac": lambda c: c["features"][0]["points"].pop(),
            "moc khong tang": lambda c: c["features"][2]["edges"].reverse(),
            "so khong hop le": lambda c: c["features"][0]["points"].__setitem__(0, float("nan")),
            "phan vi lon xon": lambda c: c["quantiles"].reverse(),
        }.items():
            with self.assertRaises(ValueError, msg=name):
                EM.load_card(broken(change))

    def test_hai_chieu_doi_xung(self):
        """Lat dau moi dai luong co huong (va doi rtL/rtS) thi diem LONG va SHORT phai doi cho nhau."""
        flip = {n: -v if n in EM.SIGNED else v for n, v in self.row.items()}
        flip["rtL"], flip["rtS"] = self.row["rtS"], self.row["rtL"]
        a, b = EM.score(self.card, self.row), EM.score(self.card, flip)
        self.assertAlmostEqual(a["LONG"], b["SHORT"], places=9)
        self.assertAlmostEqual(a["SHORT"], b["LONG"], places=9)
        self.assertNotAlmostEqual(a["LONG"], a["SHORT"], places=4)

    def test_tong_diem_nhom_bang_diem_chung(self):
        r = EM.score(self.card, self.row)
        for side in ("LONG", "SHORT"):
            self.assertAlmostEqual(sum(r["parts"][side].values()) + self.card["intercept"], r[side], places=9)

    def test_cham_giong_luc_hoc(self):
        """Cham tung dong o bot phai bang cham ca ma tran luc hoc."""
        f = EM.features(candles(21), EM.btc_context(candles(22)), {"m24": .01, "m168": -.02, "m336": .05})
        idx = np.arange(1100, 1500, 37)
        a = {n: f[n][idx].astype("f4") for n in f}
        a["ts"] = np.arange(len(idx))
        codes = np.stack([EM.bin_codes(np.concatenate([np.asarray(EM.oriented(a, x["name"], d), "f4") for d in (1., -1.)]),
                                       x["edges"]) for x in self.card["features"]]).astype("u1")
        pts = np.zeros((len(codes), ST.BINS))
        for i, x in enumerate(self.card["features"]):
            pts[i, :len(x["points"])] = x["points"]
        p = ST.predict(codes, np.arange(2 * len(idx)), pts, self.card["intercept"])
        for j, i in enumerate(idx):
            r = EM.score(self.card, {n: float(f[n][i]) for n in f})
            self.assertAlmostEqual(r["LONG"], p[j], places=6)
            self.assertAlmostEqual(r["SHORT"], p[len(idx) + j], places=6)

    def test_so_64_bit_va_32_bit_vao_cung_bac(self):
        e = [float(np.float32(-.7)), float(np.float32(.7))]
        for x in (-.7, .7):
            self.assertEqual(int(EM.bin_codes(x, e)), int(EM.bin_codes(np.float32(x), e)), x)

    def test_quyet_dinh(self):
        thr = self.card["quantiles"][80]
        parts = {s: dict.fromkeys(EM.GROUPS, 0.0) for s in ("LONG", "SHORT")}
        r = lambda lo, sh: {"LONG": lo, "SHORT": sh, "parts": parts}                 # noqa: E731
        self.assertFalse(EM.decide(self.card, r(thr + .01, 0), "LONG", 20)["block"])
        self.assertTrue(EM.decide(self.card, r(thr - .001, 0), "LONG", 20)["block"], "duoi nguong")
        self.assertTrue(EM.decide(self.card, r(thr + .01, thr + .02), "LONG", 20)["block"], "chieu kia tot hon")
        self.assertFalse(EM.decide(self.card, r(thr + .01, thr + .02), "SHORT", 20)["block"])
        self.assertTrue(EM.decide(self.card, r(thr + .01, 0), "LONG", 5)["block"], "top 5% kho hon top 20%")
        out = EM.decide(self.card, r(-.1, .3), "LONG", 20)
        self.assertIn("nguoc lai", out["reason"])
        self.assertEqual(out["info"]["thr"], round(thr, 4))


class TestHocBang(unittest.TestCase):
    def test_ket_qua_lenh_mo_phong(self):
        n = ST.HOLD + 5
        def run(moves, d):
            c = np.full(n, 100.0)
            for i, p in moves:
                c[i:] = p
            k = {"high": c.copy(), "low": c.copy(), "close": c, "open": c}
            r, b = ST.outcome(k, np.array([100.0]), np.array([5.0]), np.array([0]), d, 2.0, .3)
            return float(r[0]), int(b[0])
        cost = 2 * (ST.FEE + ST.SLIP) * 100 / 5
        for d in (1, -1):
            up = lambda x: 100 + d * x                                               # noqa: E731
            self.assertAlmostEqual(run([(3, up(-5))], d)[0], -1 - cost, places=5)
            self.assertAlmostEqual(run([(3, up(5)), (9, up(10))], d)[0], .3 + .7 * 2 - cost, places=5)
            self.assertAlmostEqual(run([(3, up(5)), (9, up(0))], d)[0], .3 + .7 * .02 - cost, places=5)
            self.assertAlmostEqual(run([(3, up(2))], d)[0], .4 - cost, places=5)     # het 14 ngay
            self.assertEqual(run([(3, up(-5))], d)[1], 2)

    def test_chi_bao_hiem_khi_bat_van_co_bac_rieng(self):
        x = np.r_[np.zeros(950), np.ones(25), -np.ones(25)]
        e = ST.bin_edges(x)
        self.assertEqual(len({int(EM.bin_codes(v, e)) for v in (-1, 0, 1)}), 3)
        self.assertEqual(len(ST.bin_edges(np.random.default_rng(1).normal(size=5000))), ST.BINS - 1)

    def test_hoc_ra_dung_dai_luong_co_ich(self):
        g = np.random.default_rng(5)
        codes = g.integers(0, ST.BINS, (3, 40_000)).astype("u1")
        y = np.where(codes[1] >= 8, .3, -.3) + g.normal(0, 1, 40_000)
        pts, icpt = ST.fit(codes, np.arange(40_000), y)
        self.assertGreater(pts[1, 8:].min() - pts[1, :8].max(), .3)
        self.assertLess(np.abs(pts[[0, 2]]).max(), .1)
        self.assertAlmostEqual(icpt, y.mean(), delta=.02)

    def market(self, effect: float):
        """60.000 diem gia; `effect` = R cong cho lenh cung chieu voi r24 (0 = thuan ngau nhien)."""
        g, n = np.random.default_rng(8), 60_000
        a = {x: g.normal(size=n).astype("f4") for x in EM.FEATURES if x != "rt"}
        day = np.r_[g.integers(0, 480, 52_000), g.integers(500, 900, n - 52_000)]
        a.update(rtL=np.zeros(n, "f4"), rtS=np.zeros(n, "f4"), ts=np.sort(day) * ST.DAY_MS,
                 RL=g.normal(0, 1, n), RS=g.normal(0, 1, n), adx=np.full(n, 30.0), atrp=np.full(n, .01))
        a["RL"] = a["RL"] + effect * np.sign(a["r24"])
        a["RS"] = a["RS"] - effect * np.sign(a["r24"])
        starts = [500 * ST.DAY_MS, 700 * ST.DAY_MS, 900 * ST.DAY_MS]
        return a, ST.design(a, starts[0])[0], starts

    def test_co_tin_hieu_that_thi_nhan_ra(self):
        a, codes, starts = self.market(.5)
        o = ST.walk_forward(a, codes, np.r_[a["RL"], a["RS"]], starts, 20.0)
        self.assertGreater(o["gap_ci90"][0], .3)
        self.assertGreater(o["er_agree_ci90"][0], .3)
        self.assertGreater(min(h["er_agree"] for h in o["halves"]), .3)

    def test_ket_qua_nhieu_thi_tu_choi_ghi(self):
        """Du lieu ngau nhien: cham ngoai mau khong duoc ra "dong y hon ro rang"."""
        a, codes, starts = self.market(0.0)
        n = len(a["ts"])
        o = ST.walk_forward(a, codes, np.r_[a["RL"], a["RS"]], starts, 20.0)
        self.assertEqual(len(o["halves"]), 2)
        self.assertLess(o["gap_ci90"][0], 0)

        seen, real = [], ST.fit
        with mock.patch.object(ST, "fit", lambda c, rows, y: seen.append(a["ts"][rows % n].max()) or real(c, rows, y)):
            ST.walk_forward(a, codes, np.r_[a["RL"], a["RS"]], [490 * ST.DAY_MS, 900 * ST.DAY_MS], 20.0)
        self.assertLess(seen[0], (490 - 14) * ST.DAY_MS, "lenh hoc phai DONG xong truoc khi doan cham bat dau")

    def test_khong_dat_kiem_dinh_thi_khong_ghi_de(self):
        d = Path(tempfile.mkdtemp())
        a = {"ts": np.arange(900) * ST.DAY_MS + 1_700_000_000_000, "RL": np.zeros(900), "RS": np.zeros(900), "pairs": 1}
        bad = {"halves": [], "er_agree": .05, "er_agree_ci90": [-.01, .1], "gap": .02, "gap_ci90": [-.01, .05]}
        for er, gap, rc in ((.05, -.01, 2), (-.05, .01, 2), (.05, .01, 0)):
            oos = dict(bad, er_agree=er, gap_ci90=[gap, .1])
            with mock.patch.multiple(ST, build=lambda *_: a, design=lambda *_: (None, {}), CARD=d / "card.json",
                                     walk_forward=lambda *_, o=oos: o,
                                     make_card=lambda *_: json.loads(CARD.read_text(encoding="utf-8"))):
                self.assertEqual(ST.main(["train", "--data", str(d), "--write"]), rc, (er, gap))
            self.assertEqual((d / "card.json").exists(), rc == 0)


if __name__ == "__main__":
    unittest.main()
