"""Bang diem vao lenh (B-099): MOI chi bao cung cho diem, trong so hoc tu nen THAT.

Vi sao: truoc day moi chi bao la mot cua chan rieng voi nguong dat tay. Do tren 1,85 trieu diem vao
lenh (151 cap, nen 15m cua san THAT, 10/2022-12/2026, da tru phi) thi luat do khong khac hoa von.
Bang diem cong diem cua 46 dai luong (xu huong, dong luong, vung gia, khoi luong, mua/ban chu dong,
thi truong chung, BTC, bien dong); trong so hoc tu ket qua lenh mo phong DUNG cach bot quan ly
(SL/TP theo ATR, chot mot phan o 1R roi doi SL ve hoa von).

Khong co tin tuc trong bang: diem tin tuc va chi so tam ly chua cho thay giup chon huong, nen tin
tuc giu vai tro CHAN lenh (`sentiment_veto`, `ECON_EVENT_GATE`) o `turbo_demo`.

THUAN TUY: chi numpy/pandas, khong mang, khong import module khac cua bot. `tools/scorecard_train.py`
(hoc) va `turbo_demo` (dung) goi CUNG ham `features()` nen hai ben khong the lech nhau.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

BAR_MS = 900_000                      # nen 15 phut
HOUR_MS = 3_600_000
WINDOW = 260                          # EMA50/200 tinh lai tren 260 nen, dung nhu bot (OHLCV_LIMIT)
MIN_BARS = 700                        # it hon ~7 ngay thi khong cham diem
FULL_BARS = 1500                      # du cho EMA200 khung 1h va % tang 14 ngay
KLINE_COLS = ("ts", "open", "high", "low", "close", "volume", "qvol", "tbuy")

# Co huong: nhan voi chieu lenh (+1 LONG, -1 SHORT) truoc khi tra bang -> hai chieu dung chung bang.
SIGNED = ("score", "trend", "rsi", "macdn", "brk", "pb", "near", "cndl", "vwapd", "sweep", "st", "did",
          "vwma", "struct", "bos", "htf", "h1tr", "btcreg", "btc4", "btc24", "ed", "e5d", "r4", "r24",
          "r72", "tk1", "tk4", "tk24", "pos24", "m24", "m168", "m336")
# Khong huong: noi len luc nao NEN vao lenh, khong noi nen vao chieu nao.
PLAIN = ("adx", "vr", "vc", "bw", "axr", "atrp", "vz", "hv", "comp", "btca", "hour", "dvol", "absr24")
FEATURES = SIGNED + ("rt",) + PLAIN   # rt = retest theo chieu lenh (rtL / rtS)
MARKET = ("m24", "m168", "m336")      # trung vi % tang 24h / 7 ngay / 14 ngay cua MOI cap

GROUPS = {
    "xu huong": ("score", "trend", "st", "did", "vwma", "struct", "bos", "htf", "h1tr", "ed", "e5d", "adx"),
    "dong luong": ("rsi", "macdn", "brk", "pb", "r4", "r24", "r72", "pos24", "absr24"),
    "vung gia": ("near", "cndl", "vwapd", "sweep", "rt"),
    "khoi luong": ("vr", "vc", "vz", "dvol"),
    "mua/ban chu dong": ("tk1", "tk4", "tk24"),
    "thi truong chung": MARKET,
    "BTC": ("btcreg", "btc4", "btc24", "btca"),
    "bien dong": ("atrp", "bw", "axr", "hv", "comp", "hour"),
}
GROUP_OF = {f: g for g, fs in GROUPS.items() for f in fs}


# ---------------------------------------------------------------- nen

def parse_klines(rows, now_ms: float, step_ms: int = BAR_MS) -> dict:
    """Mang tho cua `/fapi/v1/klines` -> dict numpy; BO nen dang hinh thanh."""
    a = np.array([[float(x[i]) for i in (0, 1, 2, 3, 4, 5, 7, 9)] for x in rows], dtype=float).reshape(-1, 8)
    a = a[a[:, 0] + step_ms <= float(now_ms)]
    out = {c: a[:, i] for i, c in enumerate(KLINE_COLS)}
    out["ts"] = out["ts"].astype("int64")
    return out


def merge_klines(old: dict, new: dict, limit: int = FULL_BARS, step_ms: int = BAR_MS) -> dict | None:
    """Ghep phan duoi vao chuoi da co; None neu ho (phai lay lai tu dau)."""
    if not len(new["ts"]):
        return old
    if not len(old["ts"]) or new["ts"][0] > old["ts"][-1] + step_ms:
        return None
    keep = old["ts"] < new["ts"][0]
    return {c: np.concatenate([old[c][keep], new[c]])[-limit:] for c in KLINE_COLS}


def frame(k: dict, n: int | None = None) -> pd.DataFrame:
    """DataFrame giong het `exchange.fetch_ohlcv` (n nen cuoi) cho cac ham chi bao san co cua bot."""
    df = pd.DataFrame({c: k[c] for c in ("open", "high", "low", "close", "volume")})
    df.insert(0, "ts", pd.to_datetime(k["ts"], unit="ms"))
    return (df.tail(n) if n else df).reset_index(drop=True)


# ---------------------------------------------------------------- phep tinh tren chuoi

def _roll(x, n):
    return pd.Series(x).rolling(n)


def _shift(x, n):
    y = np.full(len(x), np.nan)
    y[n:] = x[:-n]
    return y


def _ewm(x, alpha):
    return pd.Series(x).ewm(alpha=alpha, adjust=False).mean().to_numpy()


def _ema(x, span):
    return pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy()


def _ema_window(x, span, width):
    """EMA tinh lai tu dau tren cua so `width` nen — bot chi thay chung do nen."""
    a = 2.0 / (span + 1)
    w = a * (1 - a) ** np.arange(width)
    w[-1] = (1 - a) ** (width - 1)
    y = np.convolve(x, w)[:len(x)]
    y[:width - 1] = np.nan
    return y


def _true_range(h, l, c):
    pc = _shift(c, 1)
    with np.errstate(invalid="ignore"):
        return np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))


def _supertrend(h, l, c, a, mult=3.0):
    mid = (h + l) / 2
    up, lo, px, n = (mid + mult * a).tolist(), (mid - mult * a).tolist(), c.tolist(), len(c)
    d = [1] * n
    fu, fl = up[0], lo[0]
    for i in range(1, n):
        u, w, pc = up[i], lo[i], px[i - 1]
        fu = u if (u < fu or pc > fu) else fu
        fl = w if (w > fl or pc < fl) else fl
        d[i] = (-1 if px[i] < fl else 1) if d[i - 1] == 1 else (1 if px[i] > fu else -1)
    return np.array(d, float)


def _pivots(x, sign):
    """Dinh/day 5 nen, chi tinh khi da xac nhan (2 nen sau). Tra (co, vi tri cuoi, vi tri ap cuoi)."""
    n = len(x)
    win = np.lib.stride_tricks.sliding_window_view(x, 5)
    flag = np.zeros(n, bool)
    flag[2:n - 2] = x[2:n - 2] == (win.max(1) if sign > 0 else win.min(1))
    last = np.maximum.accumulate(np.where(flag, np.arange(n), -1))
    before = np.full(n, -1)
    j = np.flatnonzero(flag)
    before[j[1:]] = j[:-1]
    prev = np.where(last >= 0, before[last], -1)
    last2, prev2 = np.full(n, -1), np.full(n, -1)
    last2[2:], prev2[2:] = last[:-2], prev[:-2]
    return flag, last2, prev2


def _candles(o, h, l, c, bull, rng):
    """Mau nen nhu `indicators.candle_signal` (bias -0,7..+0,7)."""
    o1, c1, h1, l1, o2, c2 = _shift(o, 1), _shift(c, 1), _shift(h, 1), _shift(l, 1), _shift(o, 2), _shift(c, 2)
    top, low = h - np.maximum(o, c), np.minimum(o, c) - l
    b1, br = np.abs(c1 - o1) / np.maximum(h1 - l1, 1e-9), np.abs(c - o) / rng
    with np.errstate(invalid="ignore"):
        return np.select(
            [(c1 < o1) & bull & (c >= o1) & (o <= c1), (c1 > o1) & ~bull & (c <= o1) & (o >= c1),
             bull & (c1 > o1) & (c2 > o2), (c < o) & (c1 < o1) & (c2 < o2),
             (c2 < o2) & (b1 < .3) & bull & (br > .5), (c2 > o2) & (b1 < .3) & ~bull & (br > .5),
             (low / rng > .6) & (br < .35), (top / rng > .6) & (br < .35), br > .85],
            [.7, -.7, .7, -.7, .7, -.7, .6, -.6, np.where(bull, .5, -.5)], 0.0)


# ---------------------------------------------------------------- boi canh chung

def btc_context(k: dict) -> dict:
    """BTC lam "dau tau": gia so voi SMA50 1h, ATR% 1h, % tang 4h/24h (don vi ATR%)."""
    ts, h, l, c = k["ts"], k["high"], k["low"], k["close"]
    end = np.flatnonzero(ts % HOUR_MS == HOUR_MS - BAR_MS)
    hc = c[end]
    first = np.maximum(end - 3, 0)
    hh = np.array([h[a:b + 1].max() for a, b in zip(first, end)])
    hl = np.array([l[a:b + 1].min() for a, b in zip(first, end)])
    a1 = _ewm(_true_range(hh, hl, hc), 1 / 14) / hc
    reg = np.where(hc > _roll(hc, 50).mean().to_numpy(), 1.0, -1.0)
    pos = np.searchsorted(end, np.arange(len(c)), side="right") - 1

    def at_hour(x):
        return np.where(pos >= 50, x[np.maximum(pos, 0)], 0.0)

    a15 = _ewm(_true_range(h, l, c), 1 / 14) / c
    return {"ts": ts, "btcreg": at_hour(reg), "btca": at_hour(a1),
            "btc4": np.nan_to_num((c / _shift(c, 16) - 1) / a15),
            "btc24": np.nan_to_num((c / _shift(c, 96) - 1) / a15)}


def market_context(series: dict, now_ms: float, total: int | None = None, *,
                   min_share: float = 0.6, max_age_ms: float = 2 * HOUR_MS) -> dict:
    """Trung vi % tang 24h / 7 ngay / 14 ngay cua cac cap con moi. `ok`=False khi phu chua du."""
    got = [k["close"] for k in series.values()
           if len(k["ts"]) > 96 and float(now_ms) - float(k["ts"][-1]) <= max_age_ms + BAR_MS]
    need = max(1, int(np.ceil(min_share * float(total if total else max(len(series), 1)))))
    out = {"n": len(got), "need": need, "ok": False}
    for name, back in zip(MARKET, (96, 672, 1344)):
        r = [c[-1] / c[-1 - back] - 1 for c in got if len(c) > back and c[-1 - back] > 0]
        out[name] = float(np.median(r)) if r else 0.0
        if len(r) < need:
            return out
    out["ok"] = True
    return out


# ---------------------------------------------------------------- 46 dai luong

def features(k: dict, btc: dict | None = None, mkt: dict | None = None) -> dict:
    """Moi dai luong tai MOI nen (chi dung qua khu). Dung o bot thi lay phan tu cuoi (`last_row`)."""
    ts = np.asarray(k["ts"], "int64")
    o, h, l, c, v, qv, tb = (np.asarray(k[x], float) for x in KLINE_COLS[1:])
    n = len(c)
    at = np.arange(n)
    f: dict = {}
    with np.errstate(all="ignore"):
        tr = _true_range(h, l, c)
        atr, atr10 = _ewm(tr, 1 / 14), _ewm(tr, 1 / 10)
        e50, e200 = _ema_window(c, 50, WINDOW), _ema_window(c, 200, WINDOW)

        # --- technical_score (indicators.py)
        dlt = np.diff(c, prepend=np.nan)
        nan = np.isnan(dlt)
        gain = _ewm(np.where(nan, np.nan, np.clip(dlt, 0, None)), 1 / 14)
        loss = _ewm(np.where(nan, np.nan, np.clip(-dlt, 0, None)), 1 / 14)
        rsi = np.where(loss == 0, 50.0, 100 - 100 / (1 + gain / loss))
        line = _ema(c, 12) - _ema(c, 26)
        hist = line - _ema(line, 9)
        hi20, lo20 = _roll(c, 20).max().to_numpy(), _roll(c, 20).min().to_numpy()
        brk = np.where(c >= hi20, 1.0, np.where(c <= lo20, -1.0, 0.0))
        vr = v / np.maximum(_roll(v, 20).mean().to_numpy(), 1e-9)
        vc = (vr >= 1.5) & (brk != 0)
        mid, sd = _roll(c, 20).mean().to_numpy(), _roll(c, 20).std(ddof=0).to_numpy()
        pb, bw = (c - (mid - 2 * sd)) / (4 * sd), 4 * sd / mid
        score = np.clip(np.where(e50 > e200, .4, -.4) + np.clip((rsi - 50) / 50, -1, 1) * .3
                        + np.where(hist > 0, .2, -.2) + .1 * brk, -1, 1)
        band = np.where(pb > 1, np.where(vc, .1, -.05), np.where(pb < 0, np.where(vc, -.1, .05), 0.0))
        fh, lh, ph = _pivots(h, 1)
        fl, ll, pl = _pivots(l, -1)

        def level(flag, x, sign):
            r = pd.Series(np.where(flag, x, np.nan)).rolling(46, min_periods=1)
            r = _shift((r.max() if sign > 0 else r.min()).to_numpy(), 2)
            whole = (_roll(x, 50).max() if sign > 0 else _roll(x, 50).min()).to_numpy()
            return np.where(np.isfinite(r), r, whole)

        res, sup = level(fh, h, 1), level(fl, l, -1)
        dr, ds = np.abs(c - res) / res, np.abs(c - sup) / sup
        near = np.where((dr <= .003) & (dr <= ds), -1.0, np.where(ds <= .003, 1.0, 0.0))   # +1 ho tro
        bull, rng = c > o, np.maximum(h - l, 1e-9)
        cndl = _candles(o, h, l, c, bull, rng)
        score = np.clip(score + np.where(np.isnan(pb), 0.0, band)
                        + np.where((cndl != 0) & (near != 0), cndl * np.where(vc | (vr >= 1.2), .15, .07), 0.0)
                        + np.where((rsi > 70) & (near < 0), -.1, np.where((rsi < 30) & (near > 0), .1, 0.0)), -1, 1)
        tp, vv = (h + l + c) / 3, np.where(v == 0, np.nan, v)
        vwap = (pd.Series(tp * vv).rolling(48, min_periods=1).sum()
                / pd.Series(vv).rolling(48, min_periods=1).sum()).to_numpy()
        score = np.clip(score + np.where(c > vwap, .05, np.where(c < vwap, -.05, 0.0)), -1, 1)
        top20, low20 = _shift(_roll(h, 20).max().to_numpy(), 2), _shift(_roll(l, 20).min().to_numpy(), 2)
        swh, swl = (_shift(h, 1) > top20) & (c < top20), (_shift(l, 1) < low20) & (c > low20)
        sweep = np.where(swh & ~swl, -1.0, np.where(swl & ~swh, 1.0, 0.0))
        score = np.clip(score + .08 * sweep, -1, 1)

        # --- xu huong: supertrend, ADX/DMI, VWMA, cau truc, khung lon
        st = _supertrend(h, l, c, atr10)
        up, dn = np.diff(h, prepend=np.nan), -np.diff(l, prepend=np.nan)
        pdi = 100 * _ewm(np.where((up > dn) & (up > 0), up, 0.0), 1 / 14) / atr
        mdi = 100 * _ewm(np.where((dn > up) & (dn > 0), dn, 0.0), 1 / 14) / atr
        adx = _ewm(100 * np.abs(pdi - mdi) / (pdi + mdi), 1 / 14)
        fast = _roll(c * v, 20).sum().to_numpy() / np.maximum(_roll(v, 20).sum().to_numpy(), 1e-12)
        slow = _roll(c * v, 50).sum().to_numpy() / np.maximum(_roll(v, 50).sum().to_numpy(), 1e-12)
        slope = fast - _shift(fast, 3)
        vwma = np.where((fast > slow) & (slope > 0), 1.0, np.where((fast < slow) & (slope < 0), -1.0, 0.0))
        struct = (np.where((ph >= at - 27) & (lh >= 0), np.where(h[lh] > h[ph], .5, -.5), 0.0)
                  + np.where((pl >= at - 27) & (ll >= 0), np.where(l[ll] > l[pl], .5, -.5), 0.0))
        bos = np.where((lh >= at - 27) & (lh >= 0) & (c > h[lh]), 1.0,
                       np.where((ll >= at - 27) & (ll >= 0) & (c < l[ll]), -1.0, 0.0))
        hour = ts // HOUR_MS
        end = np.flatnonzero(np.r_[hour[1:] != hour[:-1], False] | (ts % HOUR_MS == HOUR_MS - BAR_MS))
        hc = c[end]
        pos = np.searchsorted(end, at, side="right") - 1
        big = np.where(_ema_window(hc, 50, 65) > _ema_window(hc, 65, 65), 1.0, -1.0) if len(hc) >= 65 else np.zeros(len(hc))
        long_ = np.sign(_ema_window(hc, 50, WINDOW) - _ema_window(hc, 200, WINDOW)) if len(hc) >= WINDOW else np.zeros(len(hc))
        lvh, lvl = _shift(_roll(h, 20).max().to_numpy(), 5), _shift(_roll(l, 20).min().to_numpy(), 5)
        a, r20 = atr / c, (hi20 - lo20) / c
        r24 = (c / _shift(c, 96) - 1) / a
        l96, h96 = _roll(l, 96).min().to_numpy(), _roll(h, 96).max().to_numpy()

        def taker(m):
            return (_roll(tb, m).sum() / np.maximum(_roll(v, m).sum(), 1e-9)).to_numpy() - .5

        f.update(
            score=score, trend=np.where(e50 > e200, 1.0, -1.0), rsi=rsi - 50, macdn=hist / atr, brk=brk, pb=pb - .5,
            near=near, cndl=cndl, vwapd=(c - vwap) / atr, sweep=sweep, st=st, did=pdi - mdi, vwma=vwma,
            struct=struct, bos=bos,
            htf=np.where(pos >= 65, big[np.maximum(pos, 0)], 0.0) if len(hc) else np.zeros(n),
            h1tr=np.where(pos >= WINDOW, long_[np.maximum(pos, 0)], 0.0) if len(hc) else np.zeros(n),
            ed=(c - e200) / atr, e5d=(c - e50) / atr, r4=(c / _shift(c, 16) - 1) / a, r24=r24,
            r72=(c / _shift(c, 288) - 1) / a, tk1=taker(4), tk4=taker(16), tk24=taker(96),
            pos24=(c - l96) / np.maximum(h96 - l96, 1e-12) - .5,
            rtL=1.0 * ((_roll(l, 5).min().to_numpy() <= lvh * 1.002) & (c > lvh * .998)),
            rtS=1.0 * ((_roll(h, 5).max().to_numpy() >= lvl * .998) & (c < lvl * 1.002)),
            adx=adx, vr=vr, vc=1.0 * vc, bw=bw, axr=atr / _roll(atr, 20).mean().to_numpy(), atrp=a,
            vz=np.log(np.maximum(_roll(v, 16).sum().to_numpy(), 1e-9)
                      / np.maximum(_roll(v, 672).sum().to_numpy() / 42, 1e-9)),
            hv=1.0 * (a > .02), comp=1.0 * ((a <= .02) & (bw < .02) & (r20 < .02)),
            hour=(ts // HOUR_MS % 24).astype(float),
            dvol=np.log10(np.maximum(_roll(qv, 96).sum().to_numpy(), 1)), absr24=np.abs(r24))
    for name in ("btcreg", "btc4", "btc24", "btca"):
        f[name] = np.zeros(n)
    if btc is not None and len(btc["ts"]):
        i = np.searchsorted(btc["ts"], ts, side="right") - 1
        near_in_time = (i >= 0) & (ts - btc["ts"][np.maximum(i, 0)] <= HOUR_MS)
        for name in ("btcreg", "btc4", "btc24", "btca"):
            f[name] = np.where(near_in_time, btc[name][np.maximum(i, 0)], 0.0)
    for name in MARKET:
        f[name] = np.broadcast_to(np.asarray((mkt or {}).get(name, 0.0), float), (n,))
    return {name: np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0) for name, x in f.items()}


def last_row(f: dict) -> dict:
    return {name: float(x[-1]) for name, x in f.items()}


# ---------------------------------------------------------------- bang diem

def oriented(row: dict, name: str, d: float):
    """Gia tri cua dai luong `name` nhin theo chieu lenh d (+1 LONG, -1 SHORT)."""
    if name == "rt":
        return row["rtL"] if d > 0 else row["rtS"]
    return row[name] * d if name in SIGNED else row[name]


def bin_codes(x, edges):
    """Bac cua gia tri. Ep ve float32 nhu luc hoc: -0.7 (64 bit) va -0.7 (32 bit) phai cung mot bac."""
    return np.searchsorted(np.asarray(edges, float), np.asarray(x, "f4").astype(float), side="right")


def load_card(path) -> dict:
    """Doc + KIEM bang diem. Bang sai cau truc phai bao loi ngay, khong duoc cham diem bua."""
    with open(path, encoding="utf-8") as fh:
        card = json.load(fh)
    names = [f["name"] for f in card["features"]]
    if sorted(names) != sorted(FEATURES):
        raise ValueError("bang diem khong khop danh sach dai luong: %s"
                         % sorted(set(names) ^ set(FEATURES)))
    for f in card["features"]:
        if len(f["points"]) != len(f["edges"]) + 1 or f["edges"] != sorted(f["edges"]):
            raise ValueError("bang diem hong o dai luong %s" % f["name"])
        if not np.all(np.isfinite(f["points"])):
            raise ValueError("bang diem co so khong hop le o %s" % f["name"])
    q = card["quantiles"]
    if len(q) != 101 or q != sorted(q):
        raise ValueError("bang diem thieu phan vi (can 101 moc tang dan)")
    return card


def score(card: dict, row: dict) -> dict:
    """Ky vong (don vi R) cho LONG va SHORT + diem tung nhom de giai thich."""
    out: dict = {"parts": {}}
    for side, d in (("LONG", 1.0), ("SHORT", -1.0)):
        total, parts = float(card["intercept"]), dict.fromkeys(GROUPS, 0.0)
        for f in card["features"]:
            p = float(f["points"][int(bin_codes(oriented(row, f["name"], d), f["edges"]))])
            total += p
            parts[GROUP_OF[f["name"]]] += p
        out[side] = total
        out["parts"][side] = parts
    return out


def decide(card: dict, res: dict, direction: str, top_pct: float = 20.0) -> dict:
    """Bang diem co DONG Y vao `direction` khong? Phai hon chieu nguoc lai VA nam trong top `top_pct`%."""
    side = str(direction).upper()
    own, opp = float(res[side]), float(res["SHORT" if side == "LONG" else "LONG"])
    pct = min(max(float(top_pct), 1.0), 100.0)
    thr = float(card["quantiles"][int(round(100 - pct))])
    parts = sorted(((g, round(p, 3)) for g, p in res["parts"][side].items()), key=lambda x: -abs(x[1]))
    info = {"p": round(own, 4), "opp": round(opp, 4), "thr": round(thr, 4), "parts": dict(parts)}
    if own <= opp:
        why = "bang diem nghieng chieu nguoc lai (%+.3fR so voi %+.3fR)" % (own, opp)
    elif own <= thr:
        why = "bang diem %+.3fR chua vuot nguong %+.3fR (top %g%%)" % (own, thr, pct)
    else:
        return {"block": False, "reason": "", "info": info}
    worst = ", ".join("%s %+.3f" % x for x in sorted(parts, key=lambda x: x[1])[:2])
    return {"block": True, "reason": "%s; keo xuong: %s" % (why, worst), "info": info}
