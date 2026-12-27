"""Hoc lai bang diem vao lenh (`scorecard/entry_scorecard.json`) tu nen THAT cua Binance (B-099).

    python tools/scorecard_train.py download --data D:/atb_klines              # ~3 phut, ~400 MB
    python tools/scorecard_train.py train    --data D:/atb_klines              # cham ngoai mau, KHONG ghi
    python tools/scorecard_train.py train    --data D:/atb_klines --write      # ghi bang diem moi

Cach lam (khong co buoc nao nhin thay tuong lai):
- Nen 15m tu kho cong khai data.binance.vision, KHONG phai nen san demo (khoi luong demo la gia).
- Cu 2 gio moi cap lay mot diem; moi diem mo phong CA HAI chieu LONG/SHORT dung cach bot quan ly:
  vao o gia mo nen sau, SL `--sl` ATR, chot `--partial` o 1R roi doi SL ve hoa von +0,1%, TP `--tp`
  ATR, trong cung mot nen tinh cham SL truoc, giu toi da 14 ngay, tru phi + truot gia hai chieu.
- Moi dai luong chia 16 bac; moi bac mot so diem (hoi quy ridge) -> doc duoc, khong phai hop den.
- CHAM NGOAI MAU: hoc tren qua khu, cach 14 ngay, cham nua nam ke tiep; lap lai cho tung nua nam.
  `--write` bi TU CHOI neu lenh duoc bang diem dong y khong hon lenh khong dong y mot cach ro rang.

Nen chay lai moi ~6 thang, hoac khi doi SL_ATR_MULT / TP_ATR_MULT / PARTIAL_*.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import io
import json
import multiprocessing as mp
import sys
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import entry_model as EM          # noqa: E402

CARD = ROOT / "scorecard" / "entry_scorecard.json"
DAY_MS = 86_400_000
STEP, HOLD = 8, 1344                  # moi 2 gio mot diem; giu toi da 14 ngay
FEE, SLIP, BE = 0.0005, 0.0002, 0.001
BINS = 16
RIDGE = 0.01                          # phat = RIDGE x so dong
GAP_MS = 14 * DAY_MS                  # khoang cach hoc -> cham (bang thoi gian giu lenh toi da)
BASE_URL = "https://data.binance.vision/data/futures/um"


# ---------------------------------------------------------------- tai nen

def _months(first: str, last: str) -> list:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y}-{m:02d}" <= last:
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _fetch(sym: str, kind: str, tag: str):
    """1 file zip -> mang so; None = san khong co (cap chua niem yet), loi mang thi nem loi."""
    url = f"{BASE_URL}/{kind}/klines/{sym}/15m/{sym}-15m-{tag}.zip"
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=30) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(1 + k)
        except OSError:
            time.sleep(1 + k)
    else:
        raise RuntimeError(f"khong tai duoc {url}")
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = z.namelist()
    if len(names) != 1 or z.getinfo(names[0]).file_size > 5_000_000:
        raise RuntimeError(f"file la: {url}")
    rows = [r for r in csv.reader(io.TextIOWrapper(z.open(names[0]), "ascii")) if r and r[0].isdigit()]
    return np.array([[float(r[i]) for i in (0, 1, 2, 3, 4, 5, 7, 9)] for r in rows]).reshape(-1, 8)


def download(data: Path, symbols: list, first: str, today: dt.date) -> int:
    data.mkdir(parents=True, exist_ok=True)
    month = today.strftime("%Y-%m")
    files = [("monthly", m) for m in _months(first, month) if m < month]
    files += [("daily", f"{month}-{d:02d}") for d in range(1, today.day)]

    def one(sym: str):
        parts = [x for x in (_fetch(sym, k, t) for k, t in files) if x is not None and len(x)]
        if not parts:
            return sym, 0
        a = np.concatenate(parts)
        a = a[np.unique(a[:, 0], return_index=True)[1]]
        np.savez(data / f"{sym}.npz", ts=a[:, 0].astype("int64"),
                 **{c: a[:, i] for i, c in enumerate(EM.KLINE_COLS) if i})
        return sym, len(a)

    bad = 0
    with cf.ThreadPoolExecutor(20) as ex:
        jobs = {ex.submit(one, s): s for s in symbols}
        for i, j in enumerate(cf.as_completed(jobs), 1):
            try:
                print(f"{i}/{len(symbols)} {jobs[j]}: {j.result()[1]:,} nen", flush=True)
            except Exception as e:  # noqa: BLE001
                bad += 1
                print(f"{i}/{len(symbols)} {jobs[j]}: LOI {str(e)[:120]}", flush=True)
    return bad


DEFAULT_BOT_SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT",
    "ADAUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT", "LTCUSDT", "NEARUSDT",
    "UNIUSDT", "ATOMUSDT", "APTUSDT", "ARBUSDT", "OPUSDT", "SUIUSDT",
    "INJUSDT", "FILUSDT", "ETCUSDT", "AAVEUSDT", "TIAUSDT", "WLDUSDT",
)


def bot_symbols() -> list:
    try:
        from config import Settings
        cfg = Settings()
        names = {s.split(":")[0].replace("/", "") for s in tuple(cfg.symbols) + tuple(cfg.extra_symbols)}
        return sorted(names | {"BTCUSDT"})
    except Exception:  # noqa: BLE001
        return list(DEFAULT_BOT_SYMBOLS)


# ---------------------------------------------------------------- ket qua lenh mo phong

def outcome(k: dict, entry, dist, idx, d: int, rr: float, partial: float):
    """R rong + so nen giu cua lenh vao tai open[i+1]; `dist` = khoang cach SL (gia)."""
    h, l, c = k["high"], k["low"], k["close"]
    view = np.lib.stride_tricks.sliding_window_view
    hw, lw, col = view(h, HOLD), view(l, HOLD), np.arange(HOLD)[None, :]
    out, bars = np.zeros(len(idx), "f4"), np.zeros(len(idx), "i4")

    def first(m):
        i = m.argmax(1)
        i[~m[np.arange(len(i)), i]] = HOLD
        return i

    for s in range(0, len(idx), 1024):
        q = slice(s, s + 1024)
        j, e, w = idx[q] + 1, entry[q][:, None], dist[q][:, None]
        up, dn = (hw[j] - e) / w, (e - lw[j]) / w
        fav, adv = (up, dn) if d > 0 else (dn, up)
        t_sl, t_1r, t_tp = first(adv >= 1), first(fav >= 1), first(fav >= rr)
        won = t_1r < t_sl
        be = BE * e[:, 0] / w[:, 0]
        t_be = first((adv >= -be[:, None]) & (col > t_1r[:, None]))
        last = (c[j + HOLD - 1] - e[:, 0]) / w[:, 0] * d
        rest = np.where(t_tp < t_be, rr, np.where(t_be < HOLD, be, last))
        r = np.where(won, partial + (1 - partial) * rest, np.where(t_sl < HOLD, -1.0, last))
        out[q] = r - 2 * (FEE + SLIP) * e[:, 0] / w[:, 0]
        bars[q] = np.minimum(np.where(won, np.minimum(t_tp, t_be), t_sl), HOLD)
    return out, bars


def _one_symbol(job):
    path, btc, sl, tp, partial = job
    k = {c: v for c, v in np.load(path).items()}
    ts, parts = k["ts"], []
    cuts = np.r_[0, np.flatnonzero(np.diff(ts) != EM.BAR_MS) + 1, len(ts)]       # doan lien tuc
    for a, b in zip(cuts[:-1], cuts[1:]):
        if b - a < EM.MIN_BARS + HOLD + 10:
            continue
        w = {c: v[a:b] for c, v in k.items()}
        f = EM.features(w, btc)
        idx = np.arange(EM.MIN_BARS + zlib.crc32(path.stem.encode()) % STEP, b - a - HOLD - 1, STEP)
        atr = f["atrp"] * w["close"]
        idx = idx[(atr[idx] > 0) & (w["volume"][idx] > 0)]
        entry, dist = w["open"][idx + 1], sl * atr[idx]
        row = {n: f[n][idx].astype("f4") for n in EM.FEATURES + ("rtL", "rtS")
               if n != "rt" and n not in EM.MARKET}
        for side, d in (("L", 1), ("S", -1)):
            row["R" + side], row["B" + side] = outcome(w, entry, dist, idx, d, tp / sl, partial)
        row["ts"], row["sym"] = w["ts"][idx], np.full(len(idx), zlib.crc32(path.stem.encode()), "u4")
        parts.append(row)
    return {n: np.concatenate([p[n] for p in parts]) for n in parts[0]} if parts else None


def market_medians(paths: list, grid) -> dict:
    """Trung vi % tang 24h / 7 ngay / 14 ngay cua moi cap, tai tung nen cua BTC."""
    m = np.full((len(grid), len(paths)), np.nan, "f4")
    for j, p in enumerate(paths):
        z = np.load(p)
        i = np.searchsorted(grid, z["ts"])
        ok = i < len(grid)
        ok[ok] &= grid[i[ok]] == z["ts"][ok]
        m[i[ok], j] = z["close"][ok]
    out = {}
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name, back in zip(EM.MARKET, (96, 672, 1344)):
            r = np.full(m.shape, np.nan, "f4")
            r[back:] = m[back:] / m[:-back] - 1
            out[name] = np.nan_to_num(np.nanmedian(r, axis=1))
    return out


def build(data: Path, procs: int, sl: float, tp: float, partial: float) -> dict:
    paths = sorted(data.glob("*.npz"))
    b = {c: v for c, v in np.load(data / "BTCUSDT.npz").items()}
    btc = EM.btc_context(b)
    with mp.Pool(procs) as pool:
        rows = [r for r in pool.map(_one_symbol, [(p, btc, sl, tp, partial) for p in paths], chunksize=1) if r]
    a = {n: np.concatenate([r[n] for r in rows]) for n in rows[0]}
    a = {n: v[np.argsort(a["ts"], kind="stable")] for n, v in a.items()}
    med = market_medians(paths, b["ts"])
    i = np.minimum(np.searchsorted(b["ts"], a["ts"]), len(b["ts"]) - 1)
    for n in EM.MARKET:
        a[n] = np.where(b["ts"][i] == a["ts"], med[n][i], 0.0).astype("f4")
    a["pairs"] = len(rows)
    return a


# ---------------------------------------------------------------- hoc

def bin_edges(x):
    """Moc chia bac. Dai luong it gia tri (-1/0/+1...) thi moi gia tri mot bac: chia theo phan vi se
    gop mat chi bao hiem khi bat (quet thanh khoan, bien dong cao) vao chung voi "khong co gi"."""
    u = np.unique(x)
    if len(u) <= BINS:
        return (u[:-1] + u[1:]) / 2
    return np.unique(np.quantile(x, np.linspace(0, 1, BINS + 1)[1:-1]))


def design(a: dict, edge_until: float):
    """Ma tran bac (F x 2N): N dong LONG roi N dong SHORT. Moc bac lay tu du lieu TRUOC `edge_until`."""
    early = np.r_[a["ts"], a["ts"]] < edge_until
    codes, edges = np.zeros((len(EM.FEATURES), 2 * len(a["ts"])), "u1"), {}
    for j, n in enumerate(EM.FEATURES):
        x = np.concatenate([np.asarray(EM.oriented(a, n, d), "f4") for d in (1.0, -1.0)])
        edges[n] = bin_edges(x[early].astype(float))
        codes[j] = EM.bin_codes(x, edges[n])
    return codes, edges


def fit(codes, rows, y):
    """Ridge tren bien gia (1 bac = 1 cot) -> (diem[F, BINS], he so chan)."""
    f, z, t = codes.shape[0], codes[:, rows], y[rows].astype(float)
    n = f * BINS + 1
    xx, xy = np.zeros((n, n)), np.zeros(n)
    for i in range(f):
        a = slice(i * BINS, (i + 1) * BINS)
        xx[a, -1] = xx[-1, a] = np.bincount(z[i], minlength=BINS)
        xy[a] = np.bincount(z[i], t, BINS)
        zi = z[i].astype("i4") * BINS
        for j in range(i, f):
            b = slice(j * BINS, (j + 1) * BINS)
            h = np.bincount(zi + z[j], minlength=BINS * BINS).reshape(BINS, BINS)
            xx[a, b], xx[b, a] = h, h.T
    xx[-1, -1], xy[-1] = len(rows), t.sum()
    pen = np.eye(n) * RIDGE * len(rows)
    pen[-1, -1] = 0
    w = np.linalg.solve(xx + pen, xy)
    pts, icpt = w[:-1].reshape(f, BINS), float(w[-1])
    for i in range(f):                       # dua ve trung binh 0 de doc: diem = hon/kem mat bang chung
        m = float(np.bincount(z[i], minlength=BINS) @ pts[i]) / len(rows)
        pts[i] -= m
        icpt += m
    return pts, icpt


def predict(codes, rows, pts, icpt):
    return sum(pts[i][codes[i][rows]] for i in range(codes.shape[0])) + icpt


def ci(r, w, draws=600):
    """Khoang tin cay 90% cua trung binh, lay mau lai theo TUAN (lenh cung tuan khong doc lap)."""
    u, inv = np.unique(w, return_inverse=True)
    s, n = np.bincount(inv, r), np.bincount(inv)
    k = np.random.default_rng(5).integers(0, len(u), (draws, len(u)))
    m = s[k].sum(1) / n[k].sum(1)
    return float(np.quantile(m, .05)), float(np.quantile(m, .95))


def gap_ci(r, yes, no, w, draws=2000):
    """Trung binh r[yes] - r[no] + khoang tin cay 90% theo tuan."""
    u, inv = np.unique(w, return_inverse=True)
    k = np.random.default_rng(3).integers(0, len(u), (draws, len(u)))

    def part(m):
        return np.bincount(inv[m], r[m], len(u))[k].sum(1) / np.maximum(np.bincount(inv[m], minlength=len(u))[k].sum(1), 1)

    v = part(yes) - part(no)
    return float(r[yes].mean() - r[no].mean()), float(np.quantile(v, .05)), float(np.quantile(v, .95))


def walk_forward(a: dict, codes, y, starts: list, top: float) -> dict:
    """Hoc tren qua khu, cham tung nua nam. So sanh trong CUNG luat xu huong cua bot (Supertrend + ADX)."""
    ts, n = a["ts"], len(a["ts"])
    d = np.where(a["score"] > 0, 1, -1)
    r = np.where(d > 0, a["RL"], a["RS"])
    rule = (a["st"] * d > 0) & (a["adx"] >= 25) & (a["atrp"] < .02)
    agree, seen, half = np.zeros(n, bool), np.zeros(n, bool), np.full(n, -1)
    for i, (lo, hi) in enumerate(zip(starts[:-1], starts[1:])):
        past, test = np.flatnonzero(ts < lo - GAP_MS), np.flatnonzero((ts >= lo) & (ts < hi))
        if len(past) < 50_000 or not len(test):
            continue
        rows = np.r_[past, past + n]
        pts, icpt = fit(codes, rows, y)
        p = predict(codes, rows, pts, icpt)
        thr = np.quantile(np.maximum(p[:len(past)], p[len(past):]), 1 - top / 100)
        pl, ps = predict(codes, test, pts, icpt), predict(codes, test + n, pts, icpt)
        own, opp = np.where(d[test] > 0, pl, ps), np.where(d[test] > 0, ps, pl)
        agree[test], seen[test], half[test] = (own > opp) & (own > thr), True, i
    rows_out, wk = [], ts // (7 * DAY_MS)
    yes, no = rule & seen & agree, rule & seen & ~agree
    for i in range(len(starts) - 1):
        x, z = yes & (half == i), no & (half == i)
        if x.any() and z.any():
            rows_out.append({"from": str(np.datetime64(int(starts[i]), "ms"))[:10], "n": int(x.sum()),
                             "er_agree": round(float(r[x].mean()), 4), "er_other": round(float(r[z].mean()), 4)})
    g, lo, hi = gap_ci(r, yes, no, wk)
    mean, (a1, a2) = float(r[yes].mean()), ci(r[yes], wk[yes])
    return {"top_pct": top, "halves": rows_out, "er_agree": round(mean, 4), "er_agree_ci90": [round(a1, 4), round(a2, 4)],
            "gap": round(g, 4), "gap_ci90": [round(lo, 4), round(hi, 4)], "n_agree": int(yes.sum()), "n_other": int(no.sum())}


def make_card(a: dict, codes, edges: dict, y, oos: dict, args) -> dict:
    n = len(a["ts"])
    rows = np.arange(2 * n)
    pts, icpt = fit(codes, rows, y)
    p = predict(codes, rows, pts, icpt)
    q = np.quantile(np.maximum(p[:n], p[n:]), np.linspace(0, 1, 101))
    day = [str(np.datetime64(int(x), "ms"))[:10] for x in (a["ts"].min(), a["ts"].max())]
    return {
        "version": 1, "trained_at": time.strftime("%Y-%m-%d"), "bar": "15m",
        "data": {"from": day[0], "to": day[1], "pairs": int(a["pairs"]), "points": n, "source": "data.binance.vision"},
        "outcome": {"sl_atr_mult": args.sl, "tp_atr_mult": args.tp, "partial_at_r": 1.0, "partial_pct": args.partial,
                    "fee_side": FEE, "slip_side": SLIP, "max_hold_bars": HOLD},
        "out_of_sample": oos, "intercept": icpt, "quantiles": [float(x) for x in q],
        "features": [{"name": f, "edges": [float(x) for x in edges[f]],
                      "points": [round(float(x), 6) for x in pts[i][:len(edges[f]) + 1]]}
                     for i, f in enumerate(EM.FEATURES)]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("download", "train"))
    ap.add_argument("--data", required=True, help="thu muc chua nen (ngoai repo)")
    ap.add_argument("--start", default="2022-10", help="thang dau (download)")
    ap.add_argument("--symbols", default="", help="danh sach cap cach nhau dau phay; trong = cap cua bot")
    ap.add_argument("--sl", type=float, default=6.0)
    ap.add_argument("--tp", type=float, default=12.0)
    ap.add_argument("--partial", type=float, default=0.3)
    ap.add_argument("--top", type=float, default=20.0, help="%% diem cao nhat duoc vao lenh")
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--write", action="store_true", help="ghi scorecard/entry_scorecard.json")
    args = ap.parse_args(argv)
    data = Path(args.data)
    if args.cmd == "download":
        syms = [s.strip() for s in args.symbols.split(",") if s.strip()] or bot_symbols()
        return 1 if download(data, syms, args.start, dt.datetime.now(dt.timezone.utc).date()) else 0
    t0 = time.time()
    a = build(data, args.procs, args.sl, args.tp, args.partial)
    y = np.r_[a["RL"], a["RS"]]
    first, last = int(a["ts"].min()), int(a["ts"].max())
    starts = [int(np.datetime64(f"{y_}-{m}-01", "ms").astype("int64")) for y_ in range(2020, 2100) for m in ("01", "07")]
    starts = [s for s in starts if first + 365 * DAY_MS < s <= last] + [last + 1]
    codes, edges = design(a, starts[0])
    print(f"{len(a['ts']):,} diem, {a['pairs']} cap, {time.time()-t0:.0f}s; LONG bua {a['RL'].mean():+.3f}R, SHORT bua {a['RS'].mean():+.3f}R")
    oos = walk_forward(a, codes, y, starts, args.top)
    print("CHAM NGOAI MAU (trong luat Supertrend + ADX>=25 cua bot):")
    for h in oos["halves"]:
        print(f"  tu {h['from']}: dong y {h['er_agree']:+.3f}R (n={h['n']:,}) | khong dong y {h['er_other']:+.3f}R")
    print(f"  chung: dong y {oos['er_agree']:+.3f}R {oos['er_agree_ci90']}, hon lenh khong dong y {oos['gap']:+.3f}R {oos['gap_ci90']}")
    good = oos["gap_ci90"][0] > 0 and oos["er_agree"] > 0
    if not args.write:
        print("KHONG ghi (them --write de ghi)." + ("" if good else " Bang diem nay KHONG dat dieu kien ghi."))
        return 0
    if not good:
        print("TU CHOI GHI: ngoai mau, lenh duoc dong y khong hon ro rang lenh khong dong y.")
        return 2
    card = make_card(a, codes, edges, y, oos, args)
    CARD.parent.mkdir(parents=True, exist_ok=True)
    tmp = CARD.with_suffix(".tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
    EM.load_card(tmp)                         # tu kiem truoc khi thay ban cu
    tmp.replace(CARD)
    print(f"da ghi {CARD} ({CARD.stat().st_size/1024:.0f} KB), {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
