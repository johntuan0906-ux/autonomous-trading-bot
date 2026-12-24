"""Pure pandas/numpy technical indicators + technical momentum score in [-1, +1]."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    out = out.fillna(50.0)
    # flat market (no loss and no gain) -> 50
    flat = (avg_gain == 0) & (avg_loss == 0)
    out[flat] = 50.0
    return out


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """df must have columns high/low/close."""
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def bollinger(close: pd.Series, period: int = 20, mult: float = 2.0) -> tuple:
    """Tra (upper, mid, lower, bandwidth, pct_b). pct_b: vi tri gia trong band 0..1."""
    mid = close.rolling(period).mean()
    std = close.rolling(period).std(ddof=0)
    upper = mid + mult * std
    lower = mid - mult * std
    bw = (upper - lower) / mid.replace(0.0, np.nan)
    pct_b = (close - lower) / (upper - lower).replace(0.0, np.nan)
    return upper, mid, lower, bw, pct_b


def support_resistance(df: pd.DataFrame, lookback: int = 50, tol_pct: float = 0.003) -> dict:
    """S/R: dinh/day cuc bo bi tu choi nhieu lan. Tra {support, resistance, near, dist_pct}."""
    try:
        hi = df["high"].tail(lookback)
        lo = df["low"].tail(lookback)
        close = float(df["close"].iloc[-1])
        h = hi.values
        l = lo.values
        piv_h = [h[i] for i in range(2, len(h) - 2) if h[i] == max(h[i-2:i+3])]
        piv_l = [l[i] for i in range(2, len(l) - 2) if l[i] == min(l[i-2:i+3])]
        res = max(piv_h) if piv_h else float(hi.max())
        sup = min(piv_l) if piv_l else float(lo.min())
        d_res = abs(close - res) / max(res, 1e-9)
        d_sup = abs(close - sup) / max(sup, 1e-9)
        near = "R" if d_res <= tol_pct and d_res <= d_sup else ("S" if d_sup <= tol_pct else None)
        return {"support": round(float(sup), 6), "resistance": round(float(res), 6),
                "near": near, "dist_pct": round(float(min(d_res, d_sup)), 6)}
    except Exception:
        return {"support": 0.0, "resistance": 0.0, "near": None, "dist_pct": 1.0}


def _body(o: float, c: float) -> float:
    return abs(c - o)


def candle_signal(df: pd.DataFrame) -> dict:
    """Nhan dien mau nen Nhat cuoi (uu tien cum 2-3 nen -> pin bar -> marubozu/doji).
    Tra {pattern, bias in [-1,+1]}. Tin cay tang khi o vung S/R + volume."""
    try:
        o = df["open"].tail(3).astype(float).values
        h = df["high"].tail(3).astype(float).values
        l = df["low"].tail(3).astype(float).values
        c = df["close"].tail(3).astype(float).values
        o0, h0, l0, c0 = o[-1], h[-1], l[-1], c[-1]
        rng = max(h0 - l0, 1e-9)
        body = _body(o0, c0)
        upper_w = h0 - max(o0, c0)
        lower_w = min(o0, c0) - l0
        bull = c0 > o0
        # 1) Cum nhieu nen truoc de khong bi MARUBOZU/DOJI nuot
        if len(c) >= 2:
            o1, c1 = o[-2], c[-2]
            if c1 < o1 and bull and c0 >= o1 and o0 <= c1:
                return {"pattern": "BULL_ENGULFING", "bias": 0.7}
            if c1 > o1 and not bull and c0 <= o1 and o0 >= c1:
                return {"pattern": "BEAR_ENGULFING", "bias": -0.7}
        if len(c) >= 3:
            if all(c[i] > o[i] for i in range(3)):
                return {"pattern": "THREE_WHITE", "bias": 0.7}
            if all(c[i] < o[i] for i in range(3)):
                return {"pattern": "THREE_BLACK", "bias": -0.7}
            b1 = _body(o[-2], c[-2]) / max(h[-2] - l[-2], 1e-9)
            if c[-3] < o[-3] and b1 < 0.3 and bull and body / rng > 0.5:
                return {"pattern": "MORNING_STAR", "bias": 0.7}
            if c[-3] > o[-3] and b1 < 0.3 and not bull and body / rng > 0.5:
                return {"pattern": "EVENING_STAR", "bias": -0.7}
        # 2) Pin bar truoc DOJI de than manh râu dai khong bi nuot
        if lower_w / rng > 0.6 and body / rng < 0.35:
            return {"pattern": "HAMMER", "bias": 0.6}
        if upper_w / rng > 0.6 and body / rng < 0.35:
            return {"pattern": "SHOOTING_STAR", "bias": -0.6}
        # 3) Nen don dong luong / trung tinh
        if body / rng > 0.85:
            return {"pattern": "MARUBOZU_BULL" if bull else "MARUBOZU_BEAR",
                    "bias": 0.5 if bull else -0.5}
        if body / rng < 0.1:
            return {"pattern": "DOJI", "bias": 0.0}
        return {"pattern": "NONE", "bias": 0.0}
    except Exception:
        return {"pattern": "NONE", "bias": 0.0}


TF_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "45m": 2_700_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
    "1w": 604_800_000,
}

_TF_UNIT_MS: dict[str, int] = {
    "m": 60_000,
    "h": 3_600_000,
    "d": 86_400_000,
    "w": 604_800_000,
}


def parse_tf_ms(tf: str) -> int:
    """Quy doi chuoi khung thoi gian (1m..1w, ke ca 45m) sang millisecond."""
    raw = str(tf or "").strip()
    if raw in TF_MS:
        return TF_MS[raw]
    low = raw.lower()
    if low in TF_MS:
        return TF_MS[low]
    m = re.match(r"^(\d+)([mhdw])$", low)
    if not m:
        raise ValueError(f"Unsupported timeframe: {tf!r}")
    qty = int(m.group(1))
    if qty <= 0:
        raise ValueError(f"Invalid timeframe quantity: {tf!r}")
    return qty * _TF_UNIT_MS[m.group(2)]


def to_epoch_ms(ts_series: pd.Series) -> np.ndarray:
    """Chuyen cot ts (datetime64, chuoi ISO hoac epoch s/ms/us) sang int64 epoch ms."""
    if pd.api.types.is_datetime64_any_dtype(ts_series):
        s = pd.to_datetime(ts_series, utc=True, errors="coerce")
        return ((s - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta("1ms")).fillna(-1).to_numpy(dtype=np.int64)
    if pd.api.types.is_numeric_dtype(ts_series):
        arr = pd.to_numeric(ts_series, errors="coerce").to_numpy(dtype=np.float64)
        valid = arr[np.isfinite(arr)]
        if len(valid) > 0:
            med = float(np.median(np.abs(valid)))
            if med > 1e14:
                arr = arr // 1000.0
            elif med < 1e11:
                arr = arr * 1000.0
        return np.where(np.isfinite(arr), arr, -1).astype(np.int64)
    s = pd.to_datetime(ts_series, utc=True, errors="coerce")
    return ((s - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta("1ms")).fillna(-1).to_numpy(dtype=np.int64)


def resample_ohlcv(
    df: pd.DataFrame,
    target_tf: str,
    *,
    base_tf: str | None = None,
    drop_incomplete: bool = True,
) -> pd.DataFrame:
    """Tong hop nen sang khung lon hon bang NumPy reduceat (~8.7ms/40 cap), khop Pandas label='left'."""
    cols = ["ts", "open", "high", "low", "close", "volume"]
    for col in cols:
        if col not in df.columns:
            raise ValueError(f"Missing required column: {col}")
    if df.empty:
        return pd.DataFrame(columns=cols)

    ts_ms = to_epoch_ms(df["ts"])
    o = df["open"].to_numpy(dtype=np.float64)
    h = df["high"].to_numpy(dtype=np.float64)
    l = df["low"].to_numpy(dtype=np.float64)
    c = df["close"].to_numpy(dtype=np.float64)
    v = df["volume"].to_numpy(dtype=np.float64)

    if len(ts_ms) > 1 and bool(np.any(ts_ms[1:] < ts_ms[:-1])):
        order = np.argsort(ts_ms, kind="mergesort")
        ts_ms, o, h, l, c, v = ts_ms[order], o[order], h[order], l[order], c[order], v[order]

    bucket_ms = parse_tf_ms(target_tf)
    if base_tf:
        base_ms = parse_tf_ms(base_tf)
    elif len(ts_ms) >= 2:
        diffs = np.diff(ts_ms)
        pos_diffs = diffs[diffs > 0]
        base_ms = int(np.median(pos_diffs)) if len(pos_diffs) > 0 else bucket_ms
    else:
        base_ms = bucket_ms

    if base_ms <= 0 or bucket_ms < base_ms or (bucket_ms % base_ms) != 0:
        raise ValueError(f"Cannot resample {base_ms}ms -> {target_tf} ({bucket_ms}ms)")

    buckets = ts_ms // bucket_ms
    change = np.empty(len(buckets), dtype=bool)
    change[0] = True
    change[1:] = buckets[1:] != buckets[:-1]
    starts = np.flatnonzero(change)
    ends = np.empty_like(starts)
    ends[:-1] = starts[1:] - 1
    ends[-1] = len(buckets) - 1

    out_ts = buckets[starts] * bucket_ms
    out_o = o[starts]
    out_h = np.maximum.reduceat(h, starts)
    out_l = np.minimum.reduceat(l, starts)
    out_c = c[ends]
    out_v = np.add.reduceat(v, starts)

    if drop_incomplete and bucket_ms > base_ms and len(out_ts) > 0:
        if (ts_ms[ends[-1]] + base_ms) < (out_ts[-1] + bucket_ms):
            out_ts = out_ts[:-1]
            out_o = out_o[:-1]
            out_h = out_h[:-1]
            out_l = out_l[:-1]
            out_c = out_c[:-1]
            out_v = out_v[:-1]

    return pd.DataFrame({
        "ts": pd.to_datetime(out_ts, unit="ms"),
        "open": out_o,
        "high": out_h,
        "low": out_l,
        "close": out_c,
        "volume": out_v,
    })


def mtf_trend(
    exchange,
    symbol: str,
    tf_big: str = "1h",
    limit: int = 60,
    *,
    base_df: pd.DataFrame | None = None,
    base_tf: str = "15m",
) -> dict:
    """Xu huong khung lon (EMA50 vs EMA200): uu tien resample cuc bo tu cache base_df de tiet kiem REST weight."""
    try:
        df = None
        if base_df is not None and isinstance(base_df, pd.DataFrame) and "ts" in base_df.columns:
            try:
                rs = resample_ohlcv(base_df, tf_big, base_tf=base_tf, drop_incomplete=True)
                need = max(int(limit or 60), 51)
                if len(rs) >= need:
                    df = rs.tail(max(int(limit or 60), 200)).reset_index(drop=True)
            except Exception:
                df = None
        if df is None:
            if exchange is None:
                return {"bias": 0, "ema50": 0.0, "ema200": 0.0, "close": 0.0}
            df = exchange.fetch_ohlcv(symbol, tf_big, limit)
        if len(df) < 10:
            return {"bias": 0, "ema50": 0.0, "ema200": 0.0, "close": 0.0}
        close = df["close"].astype(float)
        fast_span = 50 if len(df) > 50 else max(2, len(df) // 2)
        slow_span = min(200, len(df))
        e50 = float(ema(close, fast_span).iloc[-1])
        e200 = float(ema(close, slow_span).iloc[-1])
        px = float(close.iloc[-1])
        return {"bias": 1 if e50 > e200 else -1, "ema50": e50, "ema200": e200, "close": px}
    except Exception:
        return {"bias": 0, "ema50": 0.0, "ema200": 0.0, "close": 0.0}


def vwap(df: pd.DataFrame, window: int = 48) -> pd.Series:
    """VWAP cuon theo cua so `window` nen (mac dinh 48 nen = 12h o khung 15m).

    (07/12) Bo cumsum() toan cua so 200 nen vi de troi moc; rolling giu dung neo thanh khoan gan nhat.
    """
    try:
        w = max(1, int(window or 48))
        tp = (df["high"] + df["low"] + df["close"]) / 3.0
        vol = df["volume"].astype(float).replace(0.0, float("nan"))
        return (tp * vol).rolling(w, min_periods=1).sum() / vol.rolling(w, min_periods=1).sum()
    except Exception:
        return df["close"].rolling(20, min_periods=1).mean()


def supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> dict:
    """Supertrend (10, 3.0) nhan qua. Tra {'dir': +1/-1, 'band': float}."""
    try:
        if len(df) < max(period + 2, 12):
            return {"dir": 0, "band": 0.0}
        hi = df["high"].astype(float).to_numpy()
        lo = df["low"].astype(float).to_numpy()
        cl = df["close"].astype(float).to_numpy()
        a = atr(df, period).astype(float).to_numpy()
        hl2 = (hi + lo) / 2.0
        upper = hl2 + float(mult) * a
        lower = hl2 - float(mult) * a
        f_up = upper.copy()
        f_lo = lower.copy()
        st_dir = np.ones(len(df), dtype=int)
        for i in range(1, len(df)):
            f_up[i] = upper[i] if (upper[i] < f_up[i - 1] or cl[i - 1] > f_up[i - 1]) else f_up[i - 1]
            f_lo[i] = lower[i] if (lower[i] > f_lo[i - 1] or cl[i - 1] < f_lo[i - 1]) else f_lo[i - 1]
            if st_dir[i - 1] == 1:
                st_dir[i] = -1 if cl[i] < f_lo[i] else 1
            else:
                st_dir[i] = 1 if cl[i] > f_up[i] else -1
        d = int(st_dir[-1])
        band = float(f_lo[-1] if d == 1 else f_up[-1])
        return {"dir": d, "band": round(band, 6)}
    except Exception:
        return {"dir": 0, "band": 0.0}


def adx_dmi(df: pd.DataFrame, period: int = 14) -> dict:
    """DMI / ADX(14) theo Wilder EWM. Tra {'adx', 'pdi', 'mdi'}."""
    try:
        if len(df) < period + 2:
            return {"adx": 0.0, "pdi": 0.0, "mdi": 0.0}
        hi = df["high"].astype(float)
        lo = df["low"].astype(float)
        up = hi.diff()
        dn = -lo.diff()
        pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
        mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
        atr_s = atr(df, period).replace(0.0, np.nan)
        alpha = 1.0 / max(1, int(period))
        pdi = 100.0 * pdm.ewm(alpha=alpha, adjust=False).mean() / atr_s
        mdi = 100.0 * mdm.ewm(alpha=alpha, adjust=False).mean() / atr_s
        dx = 100.0 * (pdi - mdi).abs() / (pdi + mdi).replace(0.0, np.nan)
        adx_s = dx.ewm(alpha=alpha, adjust=False).mean()
        return {
            "adx": round(float(adx_s.iloc[-1]) if pd.notna(adx_s.iloc[-1]) else 0.0, 2),
            "pdi": round(float(pdi.iloc[-1]) if pd.notna(pdi.iloc[-1]) else 0.0, 2),
            "mdi": round(float(mdi.iloc[-1]) if pd.notna(mdi.iloc[-1]) else 0.0, 2),
        }
    except Exception:
        return {"adx": 0.0, "pdi": 0.0, "mdi": 0.0}


def vwma_trend(df: pd.DataFrame, fast: int = 20, slow: int = 50, slope_bars: int = 3) -> dict:
    """VWMA(20/50) + do doc 3 nen. Tra {'dir': +1/-1/0, 'vwma_fast', 'vwma_slow', 'slope'}."""
    try:
        if len(df) < max(slow, fast + slope_bars) + 1:
            return {"dir": 0, "vwma_fast": 0.0, "vwma_slow": 0.0, "slope": 0.0}
        cl = df["close"].astype(float)
        vol = df["volume"].astype(float)
        vw_f = (cl * vol).rolling(fast).sum() / vol.rolling(fast).sum().replace(0.0, np.nan)
        vw_s = (cl * vol).rolling(slow).sum() / vol.rolling(slow).sum().replace(0.0, np.nan)
        f_now = float(vw_f.iloc[-1])
        s_now = float(vw_s.iloc[-1])
        f_prev = float(vw_f.iloc[-1 - max(1, int(slope_bars))])
        if not (np.isfinite(f_now) and np.isfinite(s_now) and np.isfinite(f_prev)):
            return {"dir": 0, "vwma_fast": 0.0, "vwma_slow": 0.0, "slope": 0.0}
        slope = f_now - f_prev
        d = 1 if (f_now > s_now and slope > 0) else (-1 if (f_now < s_now and slope < 0) else 0)
        return {"dir": d, "vwma_fast": round(f_now, 6), "vwma_slow": round(s_now, 6), "slope": round(slope, 6)}
    except Exception:
        return {"dir": 0, "vwma_fast": 0.0, "vwma_slow": 0.0, "slope": 0.0}


def atr_expansion(df: pd.DataFrame, period: int = 14, ma_period: int = 20) -> dict:
    """Kiem tra bien dong mo rong: ATR(14) > SMA20(ATR(14))."""
    try:
        if len(df) < max(period, ma_period) + 2:
            return {"expanding": True, "atr_ratio": 1.0}
        a = atr(df, period).astype(float)
        a_ma = a.rolling(ma_period).mean().replace(0.0, np.nan)
        now_v = float(a.iloc[-1])
        ma_v = float(a_ma.iloc[-1])
        if not (np.isfinite(now_v) and np.isfinite(ma_v) and ma_v > 0):
            return {"expanding": True, "atr_ratio": 1.0}
        ratio = now_v / ma_v
        return {"expanding": bool(now_v > ma_v), "atr_ratio": round(ratio, 4)}
    except Exception:
        return {"expanding": True, "atr_ratio": 1.0}


def trend_quality_gate(
    direction: str,
    tech: dict,
    *,
    use_supertrend: bool = True,
    adx_min: float = 25.0,
    use_vwma: bool = False,
    use_atr_exp: bool = False,
) -> tuple[bool, str]:
    """Cong chat luong xu huong tat dinh (COMBO_B: Supertrend + ADX>=25; COMBO_E: VWMA + ATR_Exp)."""
    d_up = str(direction or "").upper()
    d_sign = 1 if d_up == "LONG" else (-1 if d_up == "SHORT" else 0)
    t = tech or {}
    if use_supertrend:
        st_dir = int(t.get("supertrend_dir") or 0)
        if st_dir != 0 and d_sign != 0 and st_dir != d_sign:
            return True, f"Supertrend={st_dir:+d} nguoc huong {d_up}"
    if float(adx_min or 0.0) > 0 and t.get("adx") is not None:
        adx_v = float(t.get("adx") or 0.0)
        if adx_v < float(adx_min):
            return True, f"ADX {adx_v:.1f} < {float(adx_min):.1f} (thi truong khong ro xu huong)"
    if use_vwma:
        vw_dir = int(t.get("vwma_dir") or 0)
        if vw_dir != 0 and d_sign != 0 and vw_dir != d_sign:
            return True, f"VWMA={vw_dir:+d} nguoc huong {d_up}"
    if use_atr_exp and t.get("atr_expanding") is False:
        return True, f"ATR dang thu hep (ratio={float(t.get('atr_exp_ratio') or 0.0):.2f} <= 1.0)"
    return False, ""


def liquidity_zones(df: pd.DataFrame, lookback: int = 50, tol_pct: float = 0.0015) -> dict:
    """Equal High/Low — vung tap trung stop orders (muc 6.3). Tra {eq_high, eq_low}."""
    try:
        h = df["high"].tail(lookback).values
        l = df["low"].tail(lookback).values
        piv_h = sorted([h[i] for i in range(2, len(h) - 2) if h[i] == max(h[i-2:i+3])], reverse=True)
        piv_l = sorted([l[i] for i in range(2, len(l) - 2) if l[i] == min(l[i-2:i+3])])
        eq_h = None
        for i in range(len(piv_h) - 1):
            if abs(piv_h[i] - piv_h[i+1]) / max(piv_h[i], 1e-9) <= tol_pct:
                eq_h = float((piv_h[i] + piv_h[i+1]) / 2.0)
                break
        eq_l = None
        for i in range(len(piv_l) - 1):
            if abs(piv_l[i] - piv_l[i+1]) / max(piv_l[i], 1e-9) <= tol_pct:
                eq_l = float((piv_l[i] + piv_l[i+1]) / 2.0)
                break
        return {"eq_high": eq_h, "eq_low": eq_l}
    except Exception:
        return {"eq_high": None, "eq_low": None}


def liquidity_sweep(df: pd.DataFrame) -> dict:
    """Sweep (muc 6.4): nen xuyen high/low 20 nen roi dong quay nguoc trong 1-2 nen.
    Tra {swept: 'HIGH'/'LOW'/None, bias: +1 thu gom buy-side de giam, -1 nguoc lai}."""
    try:
        h = df["high"].values
        l = df["low"].values
        c = df["close"].values
        if len(c) < 22:
            return {"swept": None, "bias": 0.0}
        # (B-102) 20 nen TRUOC nen quet. Ban cu gom ca nen quet (`[-21:-1]`) nen no khong bao gio
        # vuot duoc dinh cua chinh no ⇒ 0/960 lan bat, strategy C chua tung xuat hien.
        prev_h = float(max(h[-22:-2]))
        prev_l = float(min(l[-22:-2]))
        swept_h = bool(h[-2] > prev_h and c[-1] < prev_h)  # quet buy-side roi quay dau
        swept_l = bool(l[-2] < prev_l and c[-1] > prev_l)
        if swept_h and not swept_l:
            return {"swept": "HIGH", "bias": -0.6}
        if swept_l and not swept_h:
            return {"swept": "LOW", "bias": 0.6}
        return {"swept": None, "bias": 0.0}
    except Exception:
        return {"swept": None, "bias": 0.0}


def retest_ok(df: pd.DataFrame, direction: str) -> dict:
    """Retest (muc 5.5/7): sau BOS, gia quay lai vung pha vo + giu duoc (wick cham, than dong ve huong cu).
    Tra {ok: bool}."""
    try:
        h = df["high"].values
        l = df["low"].values
        c = df["close"].values
        if len(c) < 25:
            return {"ok": False}
        if direction == "LONG":
            lvl = float(max(h[-25:-5]))
            touched = bool(min(l[-5:]) <= lvl * 1.002)
            held = bool(c[-1] > lvl * 0.998)
            return {"ok": touched and held}
        lvl = float(min(l[-25:-5]))
        touched = bool(max(h[-5:]) >= lvl * 0.998)
        held = bool(c[-1] < lvl * 1.002)
        return {"ok": touched and held}
    except Exception:
        return {"ok": False}


def market_regime(df: pd.DataFrame) -> dict:
    """Regime 7 trang thai (muc 4): uptrend/downtrend/sideway/breakout/breakdown/compression/high-vol."""
    try:
        c = df["close"].astype(float)
        px = float(c.iloc[-1])
        e50 = float(ema(c, 50).iloc[-1])
        e200 = float(ema(c, min(200, len(c))).iloc[-1])
        hi20 = float(c.tail(20).max())
        lo20 = float(c.tail(20).min())
        rng20 = (hi20 - lo20) / max(px, 1e-9)
        bw_now = None
        try:
            _, _, _, bw, _ = bollinger(c)
            bw_now = float(bw.iloc[-1])
        except Exception:
            pass
        a = float(atr(df).iloc[-1]) / max(px, 1e-9)
        if a > 0.02:
            reg = "HIGH_VOL"
        elif bw_now is not None and bw_now < 0.02 and rng20 < 0.02:
            reg = "COMPRESSION"
        elif px >= hi20 and e50 > e200:
            reg = "BREAKOUT"
        elif px <= lo20 and e50 < e200:
            reg = "BREAKDOWN"
        elif e50 > e200 and rng20 < 0.06:
            reg = "UPTREND"
        elif e50 < e200 and rng20 < 0.06:
            reg = "DOWNTREND"
        else:
            reg = "SIDEWAY"
        bias = 1.0 if reg in ("UPTREND", "BREAKOUT") else (-1.0 if reg in ("DOWNTREND", "BREAKDOWN") else 0.0)
        return {"regime": reg, "bias": bias, "atr_pct": round(a, 6)}
    except Exception:
        return {"regime": "SIDEWAY", "bias": 0.0, "atr_pct": 0.0}


def inside_bar_fakey(df: pd.DataFrame) -> dict:
    """Phat hien bay pha vo gia Inside Bar Fakey nhan qua (R&D Price Action).

    Mother[-3] -> Inside[-2] -> Trigger[-1] quet rau vuot bien Mother roi dong nguoc qua midpoint Inside Bar.
    Tra {'signal': +1/-1/0, 'mother_high': float, 'mother_low': float}.
    """
    try:
        if len(df) < 3:
            return {"signal": 0, "mother_high": 0.0, "mother_low": 0.0}
        h = df["high"].tail(3).astype(float).to_numpy()
        l = df["low"].tail(3).astype(float).to_numpy()
        c = df["close"].tail(3).astype(float).to_numpy()
        if not (np.all(np.isfinite(h)) and np.all(np.isfinite(l)) and np.all(np.isfinite(c))):
            return {"signal": 0, "mother_high": 0.0, "mother_low": 0.0}
        mh, ml = float(h[-3]), float(l[-3])
        if (mh - ml) <= 1e-9 or not (h[-2] <= mh and l[-2] >= ml):
            return {"signal": 0, "mother_high": round(mh, 6), "mother_low": round(ml, 6)}
        ib_mid = 0.5 * (float(h[-2]) + float(l[-2]))
        sig = 0
        if l[-1] < ml and h[-1] <= mh and c[-1] > ib_mid:
            sig = 1
        elif h[-1] > mh and l[-1] >= ml and c[-1] < ib_mid:
            sig = -1
        return {"signal": sig, "mother_high": round(mh, 6), "mother_low": round(ml, 6)}
    except Exception:
        return {"signal": 0, "mother_high": 0.0, "mother_low": 0.0}


def parallel_channel_bounce(df: pd.DataFrame, window: int = 40, tol_atr: float = 0.5) -> dict:
    """Phat hien bat bien kenh gia song song nhan qua (R&D Mean-Reversion).

    Fit hoi quy tuyen tinh tren (window - 1) nen truoc do, chieu sang nen hien tai de tranh bien dang kenh.
    Tra {'signal': +1/-1/0, 'upper': float, 'lower': float, 'slope': float}.
    """
    try:
        w = max(20, int(window or 40))
        if len(df) < w:
            return {"signal": 0, "upper": 0.0, "lower": 0.0, "slope": 0.0}
        sub = df.tail(w)
        op = sub["open"].astype(float).to_numpy()
        hi = sub["high"].astype(float).to_numpy()
        lo = sub["low"].astype(float).to_numpy()
        cl = sub["close"].astype(float).to_numpy()
        a = float(atr(df, 14).iloc[-1])
        if not (np.isfinite(a) and a > 0):
            return {"signal": 0, "upper": 0.0, "lower": 0.0, "slope": 0.0}

        x = np.arange(w - 1, dtype=np.float64)
        y = cl[:-1]
        slope, intercept = np.polyfit(x, y, 1)
        y_hat = intercept + slope * x
        res_hi = hi[:-1] - y_hat
        res_lo = lo[:-1] - y_hat
        up_off = float(np.percentile(res_hi, 90))
        lo_off = float(np.percentile(res_lo, 10))
        width = up_off - lo_off
        if width < 1.5 * a or width > 8.0 * a:
            return {"signal": 0, "upper": 0.0, "lower": 0.0, "slope": round(float(slope), 6)}

        half = max(4, (w - 1) // 2)
        span1 = float(np.max(res_hi[:half]) - np.min(res_lo[:half]))
        span2 = float(np.max(res_hi[half:]) - np.min(res_lo[half:]))
        if span1 <= 0 or span2 <= 0 or abs(span2 - span1) / max(span1, span2) > 0.50:
            return {"signal": 0, "upper": 0.0, "lower": 0.0, "slope": round(float(slope), 6)}

        center_now = float(intercept + slope * (w - 1))
        upper = center_now + up_off
        lower = center_now + lo_off
        mid = 0.5 * (upper + lower)

        sig = 0
        if (lo[-1] <= lower + tol_atr * a or lo[-2] <= lower + tol_atr * a) and cl[-1] > op[-1] and lower < cl[-1] < mid:
            sig = 1
        elif (hi[-1] >= upper - tol_atr * a or hi[-2] >= upper - tol_atr * a) and cl[-1] < op[-1] and mid < cl[-1] < upper:
            sig = -1
        return {
            "signal": sig,
            "upper": round(float(upper), 6),
            "lower": round(float(lower), 6),
            "slope": round(float(slope), 6),
        }
    except Exception:
        return {"signal": 0, "upper": 0.0, "lower": 0.0, "slope": 0.0}


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _sig(x: float) -> float:
    """Lam tron 10 chu so CO NGHIA (B-103). Lam tron 6 chu so sau dau phay lam sai ATR toi 13,5% o
    coin gia ~0,0004 (BOME) ⇒ SL/TP va khoi luong lenh sai theo."""
    return float("%.10g" % float(x))


def technical_score(df: pd.DataFrame, atr_period: int = 14) -> dict:
    """Return dict(score, rsi, ema_fast, ema_slow, macd_hist, atr, atr_pct, close).

    score in [-1, +1]: >0 bullish (Long bias), <0 bearish (Short bias).
    Components:
      trend (EMA50 vs EMA200):            +/- 0.40
      momentum (RSI distance from 50):    +/- up to 0.30
      macd histogram sign:                +/- 0.20
      20-bar breakout:                    +/- 0.10
    """
    if len(df) < 60:
        raise ValueError("Need >= 60 candles for technical_score")
    close = df["close"].astype(float)
    ema50 = ema(close, 50).iloc[-1]
    ema200 = ema(close, 200).iloc[-1] if len(df) >= 200 else ema(close, len(df)).iloc[-1]
    rsi_v = float(rsi(close).iloc[-1])
    _, _, hist = macd(close)
    hist_v = float(hist.iloc[-1])
    atr_v = float(atr(df, atr_period).iloc[-1])
    price = float(close.iloc[-1])
    atr_pct = atr_v / price if price else 0.0

    trend = 0.40 if ema50 > ema200 else -0.40
    momentum = _clamp((rsi_v - 50.0) / 50.0, -1.0, 1.0) * 0.30
    macd_c = 0.20 if hist_v > 0 else -0.20
    hi20 = float(close.tail(20).max())
    lo20 = float(close.tail(20).min())
    if price >= hi20:
        brk = 0.10
    elif price <= lo20:
        brk = -0.10
    else:
        brk = 0.0

    score = _clamp(trend + momentum + macd_c + brk)
    # --- v2 boost: Bollinger + volume-breakout + nen Nhat tai S/R ---
    rsi_overbought = rsi_v > 70
    rsi_oversold = rsi_v < 30
    vol_ratio = 1.0
    vol_confirm = False
    try:
        vol = df["volume"].astype(float) if "volume" in df.columns else None
        if vol is not None and len(vol) >= 20:
            vol_ratio = float(vol.iloc[-1] / max(vol.tail(20).mean(), 1e-9))
            vol_confirm = bool(vol_ratio >= 1.5 and abs(brk) > 0)
    except Exception:
        pass
    bb_bw = bb_pctb = None
    bb_break = 0.0
    try:
        _, _, _, bw, pctb = bollinger(close)
        bb_bw = float(bw.iloc[-1]) if bw is not None else None
        bb_pctb = float(pctb.iloc[-1]) if pctb is not None else None
        if bb_pctb is not None:
            if bb_pctb > 1.0:
                bb_break = 0.10 if vol_confirm else -0.05  # pha band khong volume = bay
            elif bb_pctb < 0.0:
                bb_break = -0.10 if vol_confirm else 0.05
    except Exception:
        pass
    sr = support_resistance(df)
    cs = candle_signal(df)
    # mau nen chi co nghia tai S/R + volume (theo checklist cua user)
    candle_c = 0.0
    if cs["bias"] != 0.0 and sr.get("near") is not None:
        candle_c = float(cs["bias"]) * (0.15 if vol_confirm or vol_ratio >= 1.2 else 0.07)
    # qua mua tai khang cu / qua ban tai ho tro = dao chieu manh hon
    sr_c = 0.0
    if rsi_overbought and sr.get("near") == "R":
        sr_c = -0.10
    elif rsi_oversold and sr.get("near") == "S":
        sr_c = 0.10
    score = _clamp(score + bb_break + candle_c + sr_c)
    # --- v2.2: VWAP + sweep + retest (muc 6/7/9.4) ---
    vwap_bias = 0.0
    try:
        vw = float(vwap(df).iloc[-1])
        vwap_bias = 0.05 if price > vw else (-0.05 if price < vw else 0.0)
        score = _clamp(score + vwap_bias)
    except Exception:
        vw = None
    sw = liquidity_sweep(df)
    sweep_c = 0.0
    # sweep nguoc huong ky thuat = dung lai (fake BOS); thuan huong = cong them
    if sw.get("swept"):
        # (B-102) quet DAY (bias > 0) cong diem, quet DINH tru diem — ban cu dao dau khi score am
        sweep_c = 0.08 if float(sw.get("bias", 0.0)) > 0 else -0.08
        score = _clamp(score + sweep_c)
    lz = liquidity_zones(df)
    st_ind = supertrend(df)
    dmi = adx_dmi(df)
    vwm = vwma_trend(df)
    ax = atr_expansion(df, period=atr_period)
    return {
        "score": round(score, 4),
        "rsi": round(rsi_v, 2),
        "ema50": _sig(ema50),
        "ema200": _sig(ema200),
        "macd_hist": _sig(hist_v),
        "atr": _sig(atr_v),
        "atr_pct": round(atr_pct, 6),
        "close": price,
        "rsi_overbought": bool(rsi_overbought),
        "rsi_oversold": bool(rsi_oversold),
        "vol_ratio": round(float(vol_ratio), 3),
        "vol_confirm": bool(vol_confirm),
        "bb_bandwidth": None if bb_bw is None or bb_bw != bb_bw else round(float(bb_bw), 6),
        "bb_pctb": None if bb_pctb is None or bb_pctb != bb_pctb else round(float(bb_pctb), 4),
        "support": sr.get("support"), "resistance": sr.get("resistance"),
        "near_sr": sr.get("near"),
        "pattern": cs.get("pattern"),
        "pattern_bias": cs.get("bias"),
        "vwap": None if vw is None or vw != vw else _sig(vw),
        "above_vwap": bool(vw is not None and vw == vw and price > vw),
        "sweep": sw.get("swept"), "sweep_bias": sw.get("bias"),
        "eq_high": lz.get("eq_high"), "eq_low": lz.get("eq_low"),
        "supertrend_dir": st_ind.get("dir", 0),
        "adx": dmi.get("adx", 0.0),
        "pdi": dmi.get("pdi", 0.0),
        "mdi": dmi.get("mdi", 0.0),
        "vwma_dir": vwm.get("dir", 0),
        "atr_expanding": bool(ax.get("expanding", True)),
        "atr_exp_ratio": ax.get("atr_ratio", 1.0),
    }
