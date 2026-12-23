"""Backtest nhanh (muc 20/26 tai lieu): replay nen lich su 4 cap, so bien the
quan ly lenh (baseline / break-even / partial+trail / wide-stop) va in
WR - Net PF - expectancy - Max DD trong vai phut thay vi cho demo vai ngay.

Chay:  python backtest.py --days 30 --tf 5m --min-alpha 0.05 [--score 60]

Trung thuc ve gioi han:
- Khong co du lieu tin tuc / OI / funding lich su -> cac phan do de 0 (chi cham
  phan ky thuat + quan ly lenh). Ket qua KHONG phai bang chung cho phan sentiment.
- Khop lenh bi quan: neu 1 nen cham ca SL lan TP thi tinh SL truoc.
- Phi 0.05% x 2 chieu (taker) da tru trong PnL.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from indicators import (
    inside_bar_fakey,
    market_regime,
    parallel_channel_bounce,
    parse_tf_ms,
    technical_score,
    to_epoch_ms,
    trend_quality_gate,
)
from learner import signal_score_100, structure_score
from strategy import classify_strategy
from trade_mgmt import FEE_ROUNDTRIP_PCT, SLIPPAGE_PCT, manage, new_trade, trade_result

SYMBOLS = ("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT")

VARIANTS: dict[str, dict] = {
    "V0_baseline_1.5_3": dict(sl_mult=1.5, tp_mult=3.0, partial_at_r=0.0,
                              partial_pct=0.5, be_at_r=0.0, trail_atr_mult=0.0),
    "V1_breakeven_1R": dict(sl_mult=1.5, tp_mult=3.0, partial_at_r=0.0,
                            partial_pct=0.5, be_at_r=1.0, trail_atr_mult=0.0),
    "V2_partial_be_trail": dict(sl_mult=1.5, tp_mult=3.0, partial_at_r=1.0,
                                partial_pct=0.5, be_at_r=1.0, trail_atr_mult=1.0),
    "V3_wide_partial_trail": dict(sl_mult=2.0, tp_mult=4.0, partial_at_r=1.0,
                                  partial_pct=0.5, be_at_r=1.0, trail_atr_mult=1.5),
    # (26/10) So sanh HINH HOC SL/TP theo bang chung do tu chinh bot (tools/atr_quality_probe):
    # bien do THUAN trung vi chi 0.20-0.33R va chi phi 0.10-0.16R ⇒ SL/TP hien tai (14xATR /
    # 69xATR) RONG hon nhieu so voi bien do gia thuc su di.
    "V4_hien_tai_14_69": dict(sl_mult=14.0, tp_mult=69.0, partial_at_r=2.86,
                              partial_pct=0.3, be_at_r=0.0, trail_atr_mult=0.0),
    "V5_hep_6_12": dict(sl_mult=6.0, tp_mult=12.0, partial_at_r=1.0,
                        partial_pct=0.3, be_at_r=0.0, trail_atr_mult=0.0),
    "V6_hep_4_8": dict(sl_mult=4.0, tp_mult=8.0, partial_at_r=1.0,
                       partial_pct=0.3, be_at_r=0.0, trail_atr_mult=0.0),
}


_HEADER_ALIASES = frozenset({
    "ts", "timestamp", "open_time", "opentime", "time", "datetime", "date",
    "open", "o", "high", "h", "low", "l", "close", "c", "volume", "vol", "v",
    "ticker", "symbol", "pair",
})


def _detect_csv_layout(path: Path) -> tuple[str, bool, int]:
    """Phat hien delimiter, header hay headerless, va so dong comment dau file."""
    skip_rows = 0
    first_line = ""
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            s = ln.strip()
            if not s or s.startswith("#") or s.startswith("//"):
                skip_rows += 1
                continue
            first_line = s
            break
    if not first_line:
        raise ValueError(f"Empty CSV/ASCII file: {path}")
    for cand in (",", "\t", ";"):
        if cand in first_line:
            sep = cand
            parts = [p.strip() for p in first_line.split(cand)]
            break
    else:
        sep = r"\s+"
        parts = first_line.split()
    has_header = any(p.lower().strip('"').strip("'") in _HEADER_ALIASES for p in parts)
    return sep, has_header, skip_rows


def load_csv_klines(
    path: str | os.PathLike,
    *,
    timeframe: str | None = None,
    drop_forming: bool = True,
    now_ms: int | None = None,
) -> pd.DataFrame:
    """Nap du lieu lich su CSV/ASCII chuan UTC-ms (ho tro CSV co header, Binance Vision 12 cot, AmiBroker ASCII)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"CSV/ASCII file not found: {p}")

    sep, has_header, skip_rows = _detect_csv_layout(p)
    read_kw: dict = {"sep": sep, "skiprows": skip_rows, "comment": "#"}
    if sep == r"\s+":
        read_kw["engine"] = "python"

    if has_header:
        raw = pd.read_csv(p, **read_kw)
        col_map: dict[str, str] = {}
        for col in raw.columns:
            norm = re.sub(r"[^a-z0-9_]", "", str(col).strip().lower())
            col_map.setdefault(norm, col)

        ts_col = next(
            (col_map[k] for k in ("ts", "timestamp", "open_time", "opentime", "datetime") if k in col_map),
            None,
        )
        if ts_col is not None:
            ts_series = raw[ts_col]
        elif "date" in col_map and "time" in col_map:
            ts_series = raw[col_map["date"]].astype(str).str.strip() + " " + raw[col_map["time"]].astype(str).str.strip()
        elif "date" in col_map:
            ts_series = raw[col_map["date"]]
        elif "time" in col_map:
            ts_series = raw[col_map["time"]]
        else:
            raise ValueError(f"Cannot locate timestamp/date column in {p}: {list(raw.columns)}")

        def _pick(keys: tuple[str, ...]) -> pd.Series | None:
            for k in keys:
                if k in col_map:
                    return raw[col_map[k]]
            return None

        o_s = _pick(("open", "o"))
        h_s = _pick(("high", "h"))
        l_s = _pick(("low", "l"))
        c_s = _pick(("close", "c"))
        v_s = _pick(("volume", "vol", "v"))
        if any(s is None for s in (o_s, h_s, l_s, c_s)):
            raise ValueError(f"Missing OHLC column(s) in {p}: {list(raw.columns)}")
    else:
        raw = pd.read_csv(p, header=None, **read_kw)
        if raw.shape[1] < 5:
            raise ValueError(f"Need >= 5 columns in headerless file {p}, got {raw.shape[1]}")
        idx = 0
        c0 = str(raw.iloc[0, 0]).strip()
        # AmiBroker ASCII co the co cot Ticker dau tien (vd BTCUSDT,2026-12-01,00:15:00,...)
        if re.match(r"^[A-Za-z][A-Za-z0-9_/\-:]*$", c0) and not re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}", c0):
            idx = 1
        if idx + 1 < raw.shape[1] and re.search(r"[-/]", str(raw.iloc[0, idx])) and ":" in str(raw.iloc[0, idx + 1]):
            ts_series = raw.iloc[:, idx].astype(str).str.strip() + " " + raw.iloc[:, idx + 1].astype(str).str.strip()
            ohlc_start = idx + 2
        else:
            ts_series = raw.iloc[:, idx]
            ohlc_start = idx + 1
        if ohlc_start + 4 > raw.shape[1]:
            raise ValueError(f"Not enough OHLC columns in {p}")
        o_s = raw.iloc[:, ohlc_start]
        h_s = raw.iloc[:, ohlc_start + 1]
        l_s = raw.iloc[:, ohlc_start + 2]
        c_s = raw.iloc[:, ohlc_start + 3]
        v_s = raw.iloc[:, ohlc_start + 4] if ohlc_start + 4 < raw.shape[1] else pd.Series(0.0, index=raw.index)

    ts_ms = to_epoch_ms(ts_series)
    o = pd.to_numeric(o_s, errors="coerce").to_numpy(dtype=np.float64)
    h = pd.to_numeric(h_s, errors="coerce").to_numpy(dtype=np.float64)
    l = pd.to_numeric(l_s, errors="coerce").to_numpy(dtype=np.float64)
    c = pd.to_numeric(c_s, errors="coerce").to_numpy(dtype=np.float64)
    v = (
        pd.to_numeric(v_s, errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        if v_s is not None
        else np.zeros(len(ts_ms), dtype=np.float64)
    )

    valid = (
        (ts_ms > 0)
        & np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & np.isfinite(v)
        & (o > 0) & (h > 0) & (l > 0) & (c > 0)
        & (h >= l) & (v >= 0)
    )
    out = pd.DataFrame({
        "_ts_ms": ts_ms[valid],
        "open": o[valid],
        "high": h[valid],
        "low": l[valid],
        "close": c[valid],
        "volume": v[valid],
    })
    out = out.drop_duplicates(subset=["_ts_ms"], keep="last").sort_values("_ts_ms").reset_index(drop=True)

    if drop_forming and timeframe and not out.empty:
        tf_ms = parse_tf_ms(timeframe)
        ref_now = int(now_ms if now_ms is not None else pd.Timestamp.now(tz="UTC").timestamp() * 1000)
        out = out[(out["_ts_ms"] + tf_ms) <= ref_now].reset_index(drop=True)

    if out.empty:
        raise ValueError(f"No valid closed klines remaining after cleaning: {p}")

    out["ts"] = pd.to_datetime(out.pop("_ts_ms"), unit="ms")
    return out[["ts", "open", "high", "low", "close", "volume"]]


def resolve_csv_for_symbol(
    symbol: str,
    csv_path: str = "",
    csv_dir: str = "",
    timeframe: str = "15m",
) -> Path | None:
    """Tim file CSV/ASCII tuong ung voi `symbol` trong `csv_path` hoac `csv_dir`."""
    if csv_path:
        p = Path(csv_path)
        if not p.is_file():
            raise FileNotFoundError(f"CSV file not found: {p}")
        return p
    if not csv_dir:
        return None
    d = Path(csv_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"CSV directory not found: {d}")
    raw = symbol.replace("/", "").split(":")[0].upper()
    base = symbol.split("/")[0].upper()
    tf = str(timeframe or "").strip().lower()
    candidates = [
        f"{raw}_{tf}.csv", f"{raw}-{tf}.csv", f"{raw}.csv",
        f"{raw}_{tf}.txt", f"{raw}.txt",
        f"{base}_{tf}.csv", f"{base}.csv",
    ]
    by_lower = {f.name.lower(): f for f in d.iterdir() if f.is_file()}
    for name in candidates:
        hit = by_lower.get(name.lower())
        if hit is not None:
            return hit
    return None


def fetch_klines(symbol: str, timeframe: str = "5m", days: int = 30,
                 exchange=None) -> pd.DataFrame:
    """Lay nen lich su tu Binance Futures public (phan trang, khong can key)."""
    if exchange is None:
        import ccxt  # type: ignore
        exchange = ccxt.binance({"options": {"defaultType": "future"},
                                 "enableRateLimit": True})
    tf_ms = exchange.parse_timeframe(timeframe) * 1000
    now = exchange.milliseconds()
    since = now - days * 24 * 60 * 60 * 1000
    rows: list = []
    while since < now:
        batch = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not batch:
            break
        rows += batch
        since = batch[-1][0] + tf_ms
        if len(batch) < 1000:
            break
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates(subset=["ts"]).reset_index(drop=True)
    df["ts"] = pd.to_datetime(df["ts"], unit="ms")
    return df



def build_signals(df: pd.DataFrame, atr_period: int = 14, min_alpha: float = 0.05,
                  min_score100: float = 0.0, warmup: int = 210,
                  window: int = 220, mode: str = "baseline") -> list[dict]:
    """Duyet tung nen: technical_score (hoac che do R&D) tren cua so truot -> tin hieu.

    Entry = open cua nen ke tiep (tranh look-ahead).
    """
    out: list[dict] = []
    n = len(df)
    mode_l = str(mode or "baseline").strip().lower()
    for i in range(warmup, n - 1):
        sub = df.iloc[max(0, i - window + 1):i + 1]
        try:
            t = technical_score(sub, atr_period)
        except Exception:
            continue
        if mode_l == "fakey":
            fk = inside_bar_fakey(sub)
            sig = int(fk.get("signal") or 0)
            if sig == 0:
                continue
            alpha = 0.60 * float(sig)
        elif mode_l == "channel_bounce":
            ch = parallel_channel_bounce(sub)
            sig = int(ch.get("signal") or 0)
            if sig == 0:
                continue
            alpha = 0.60 * float(sig)
        else:
            alpha = float(t.get("score", 0.0))
            if abs(alpha) < min_alpha:
                continue
        direction = "LONG" if alpha > 0 else "SHORT"
        if mode_l == "st_adx":
            blocked, _ = trend_quality_gate(direction, t, use_supertrend=True, adx_min=25.0)
            if blocked:
                continue
        d = 1.0 if direction == "LONG" else -1.0
        try:
            st = structure_score(sub)
        except Exception:
            st = {"struct": 0.0, "bos": "NONE"}
        try:
            reg = market_regime(sub)
        except Exception:
            reg = {"regime": "UNKNOWN"}
        reg_name = str(reg.get("regime", "UNKNOWN"))
        ru = reg_name.upper()
        reg_b = 1.0 if "UP" in ru else (-1.0 if "DOWN" in ru else 0.0)
        sc = signal_score_100(
            regime=reg_b * d, htf=0, struct=float(st.get("struct", 0.0)) * d,
            near_sr=t.get("near_sr"),
            pattern_bias=float(t.get("pattern_bias") or 0.0) * d,
            vol_confirm=bool(t.get("vol_confirm")),
            oi=0.0, fund=0.0, news_risk=0.0,
            atr_pct=float(t.get("atr_pct") or 0.005),
            liq_zone=bool(t.get("eq_high") or t.get("eq_low")),
            btc_align=True)
        if min_score100 > 0 and sc["total"] < min_score100:
            continue
        if mode_l == "fakey":
            strat = "PA_INSIDE_BAR_FAKEY"
        elif mode_l == "channel_bounce":
            strat = "PA_CHANNEL_BOUNCE"
        else:
            strat = classify_strategy(
                direction, regime=reg_name, struct=float(st.get("struct", 0.0)),
                bos=str(st.get("bos", "NONE")), retest=False,
                sweep=bool(t.get("sweep")), sweep_bias=float(t.get("sweep_bias") or 0.0),
                near_sr=t.get("near_sr"),
                pattern_bias=float(t.get("pattern_bias") or 0.0),
                vol_confirm=bool(t.get("vol_confirm")), htf=0,
                rsi=float(t.get("rsi") or 50.0))
        out.append({"i": i, "direction": direction, "alpha": round(alpha, 4),
                    "atr": float(t.get("atr") or 0.0),
                    "entry": float(df["open"].iloc[i + 1]),
                    "score100": sc["total"], "strategy": strat,
                    "regime": reg_name, "rsi": float(t.get("rsi") or 50.0)})
    return out


def _group(trades: list[dict], key: str) -> dict:
    """Thong ke rieng theo nhom (pair/direction/strategy/regime) — muc 15/19."""
    out: dict = {}
    for t in trades:
        g = out.setdefault(str(t.get(key) or "?"),
                           {"n": 0, "wins": 0, "net": 0.0, "sum_r": 0.0})
        g["n"] += 1
        g["wins"] += 1 if (t.get("won") or float(t.get("pnl", 0.0)) > 0) else 0
        g["net"] = round(g["net"] + float(t.get("pnl", 0.0)), 4)
        g["sum_r"] = round(g["sum_r"] + float(t.get("r", 0.0)), 4)
    for g in out.values():
        n = max(g["n"], 1)
        g["wr"] = round(g["wins"] / n, 3)
        g["avgR"] = round(g["sum_r"] / n, 3)
    return out


def stats(trades: list[dict], equity: list[float], balance0: float = 1000.0) -> dict:
    """Chi tieu muc 19/25: WR, PF, expectancy R, Max DD, streak, breakdown.

    PnL da tru phi (trade_result) -> net_pf chinh la PF sau chi phi.
    """
    n = len(trades)
    if n == 0:
        return {"n": 0, "wins": 0, "wr": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                "gross_pf": 0.0, "net_pf": 0.0, "net": 0.0, "net_pnl": 0.0,
                "exp_r": 0.0, "max_dd_pct": 0.0, "streak_loss": 0,
                "top3_share": 0.0, "fees": 0.0, "breakeven_fee_bps": None,
                "fee_drag_pct": None, "exit_mix": {}, "by_symbol": {},
                "by_direction": {}, "by_strategy": {}, "by_regime": {}}
    pnls = [float(t.get("pnl", 0.0)) for t in trades]
    rs = [float(t.get("r", 0.0)) for t in trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    gp, gl = sum(wins), abs(sum(losses))
    eq = [float(x) for x in equity] or [balance0]
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100.0)
    streak = cur = 0
    for x in pnls:
        cur = cur + 1 if x < 0 else 0
        streak = max(streak, cur)
    top3 = sum(sorted(wins, reverse=True)[:3])
    pf = round(gp / gl, 3) if gl > 0 else (99.0 if gp > 0 else 0.0)
    total_fees = sum(float(t.get("fee", 0.0)) for t in trades)
    sum_notional = sum(abs(float(t.get("entry") or 0.0) * float(t.get("qty") or 0.0)) for t in trades)
    gross_pnl = sum(pnls) + total_fees
    be_bps = round((gross_pnl / (2.0 * sum_notional)) * 10000.0, 3) if sum_notional > 0.0 else None
    fee_drag = round((total_fees / gross_pnl) * 100.0, 2) if gross_pnl > 0.0 else None
    return {
        "n": n, "wins": len(wins), "losses": len(losses),
        "wr": round(len(wins) / n, 4),
        "avg_win": round(sum(wins) / len(wins), 4) if wins else 0.0,
        "avg_loss": round(gl / len(losses), 4) if losses else 0.0,
        "gross_pf": pf, "net_pf": pf,
        "net": round(sum(pnls), 2), "net_pnl": round(sum(pnls), 2),
        "exp_r": round(sum(rs) / n, 4),
        "avg_win_r": round(sum(r for r in rs if r > 0) / max(len(wins), 1), 3),
        "avg_loss_r": round(abs(sum(r for r in rs if r < 0)) / max(len(losses), 1), 3),
        "max_dd_pct": round(mdd, 2),
        "streak_loss": streak,
        "top3_share": round(top3 / gp, 3) if gp > 0 else 0.0,
        "fees": round(total_fees, 2),
        "breakeven_fee_bps": be_bps,
        "fee_drag_pct": fee_drag,
        "exit_mix": {k: sum(1 for t in trades if str(t.get("exit_reason")) == k)
                     for k in sorted({str(t.get("exit_reason")) for t in trades})},
        "by_symbol": _group(trades, "symbol"),
        "by_direction": _group(trades, "direction"),
        "by_side": _group(trades, "direction"),
        "by_strategy": _group(trades, "strategy"),
        "by_regime": _group(trades, "regime"),
    }


def verdict(st: dict) -> str:
    """Tieu chi 'DAT' muc 26: WR>=35%, Net PF>=1.05, E>0, DD<10%, streak<8, n>=30."""
    if int(st.get("n", 0)) < 30:
        return "REVIEW (<30 lenh)"
    ok = (float(st.get("wr", 0)) >= 0.35 and float(st.get("net_pf", 0)) >= 1.05
          and float(st.get("exp_r", 0)) > 0 and float(st.get("max_dd_pct", 99)) < 10.0
          and int(st.get("streak_loss", 99)) < 8 and float(st.get("top3_share", 1)) < 0.5)
    return "PASS" if ok else "FAIL"



def simulate(df: pd.DataFrame, sigs: list[dict], cfg: dict, *,
             balance0: float = 1000.0, risk_pct: float = 0.005,
             cooldown_bars: int = 5, max_bars: int = 400,
             max_leverage: float = 5.0, mmr: float = 0.005,
             check_liq: bool = True) -> dict:
    """Replay 1 bien the quan ly lenh: toi da 1 vi the tai 1 thoi diem.

    cfg: sl_mult, tp_mult, partial_at_r, partial_pct, be_at_r, trail_atr_mult.
    Kiem tra bi quan theo thu tu `LIQ -> SL -> TP` cho isolated margin (`ATB-P2-03`).
    """
    by_bar: dict[int, dict] = {}
    for s in sigs:
        by_bar.setdefault(int(s["i"]), s)
    trades: list[dict] = []
    equity = [balance0]
    balance = balance0
    t = None
    ref: dict = {}
    bars_open = 0
    last_exit = -10 ** 9
    liq_px = None
    init_margin = 0.0
    n = len(df)
    start = max(0, (min(by_bar) if by_bar else 1) - 1)

    for i in range(start, n):
        row = df.iloc[i]
        hi, lo = float(row["high"]), float(row["low"])

        if t is not None:
            bars_open += 1
            reason, px = None, None
            if t.direction == "LONG":
                if check_liq and liq_px is not None and lo <= liq_px:
                    reason, px = "LIQ", liq_px
                elif lo <= t.sl:
                    reason, px = "SL", t.sl
                elif hi >= t.tp:
                    reason, px = "TP", t.tp
            else:
                if check_liq and liq_px is not None and hi >= liq_px:
                    reason, px = "LIQ", liq_px
                elif hi >= t.sl:
                    reason, px = "SL", t.sl
                elif lo <= t.tp:
                    reason, px = "TP", t.tp
            if reason is None and bars_open >= max_bars:
                reason, px = "TIME", float(row["close"])
            if reason is None:
                mgkw = {k: cfg[k] for k in ("partial_at_r", "partial_pct",
                                            "be_at_r", "trail_atr_mult") if k in cfg}
                mg = manage(t, float(row["close"]), float(t.atr), **mgkw)
                if mg["action"] in ("EXIT_SL", "EXIT_TP"):
                    reason = "SL" if mg["action"] == "EXIT_SL" else "TP"
                    px = t.sl if reason == "SL" else t.tp
            if reason is not None:
                # (26/10) Mo phong TRUOT GIA: chi phi 2 chieu x SLIPPAGE_PCT x notional.
                res = trade_result(t, reason, float(px), slippage_pct=SLIPPAGE_PCT)
                pnl_val = float(res["pnl"])
                if reason == "LIQ" and init_margin > 0.0:
                    pnl_val = max(pnl_val, -init_margin)
                balance += pnl_val
                rec = dict(ref)
                rec.update({"pnl": round(pnl_val, 6), "r": float(res["r"]),
                            "won": bool(pnl_val > 0.0),
                            "exit_reason": "LIQ" if reason == "LIQ" else res["exit_reason"],
                            "partial_done": res["partial_done"],
                            "mfe_r": res["mfe_r"], "qty": t.init_qty,
                            "entry": t.entry, "bars": bars_open,
                            "slippage": float(res.get("slippage") or 0.0),
                            "fee": round(t.init_qty * t.entry * FEE_ROUNDTRIP_PCT, 6)})
                trades.append(rec)
                equity.append(balance)
                last_exit = i
                t, bars_open, ref, liq_px, init_margin = None, 0, {}, None, 0.0
            continue

        sig = by_bar.get(i)
        if sig is None or (i - last_exit) < cooldown_bars or i + 1 >= n:
            continue
        atr = float(sig.get("atr") or 0.0)
        d = 1.0 if sig["direction"] == "LONG" else -1.0
        entry = float(df["open"].iloc[i + 1])
        dist = float(cfg["sl_mult"]) * atr
        if atr <= 0 or dist <= 0 or entry <= 0:
            continue
        sl = entry - d * dist
        tp = entry + d * float(cfg["tp_mult"]) * atr
        qty = min((balance * risk_pct) / dist, (balance * max_leverage) / entry)
        if qty <= 0:
            continue
        lev = max(1.0, float(max_leverage))
        init_margin = (entry * qty) / lev
        liq_px = (entry * (1.0 - (1.0 / lev) + float(mmr))
                  if sig["direction"] == "LONG"
                  else entry * (1.0 + (1.0 / lev) - float(mmr)))
        t = new_trade(str(sig.get("symbol", "?")), sig["direction"], entry, qty, sl, tp)
        t.atr = atr
        ref = {"symbol": sig.get("symbol", "?"), "direction": sig["direction"],
               "strategy": sig.get("strategy", "NONE"),
               "regime": sig.get("regime", "?"), "alpha": sig.get("alpha"),
               "score100": sig.get("score100"), "i": i}

    return {"trades": trades, "equity": equity,
            "stats": stats(trades, equity, balance0)}


def _simulate_multi(df: pd.DataFrame, sigs: list[dict], cfg: dict, *,
                    balance0: float = 1000.0, risk_pct: float = 0.005,
                    max_bars: int = 400) -> dict:
    """Nhu simulate() nhung cho phep nhieu tin hieu cung luc (moi tin hieu 1 'slot').

    Tao ra nhieu lenh hon de co mau thong ke (mo phong che do turbo demo).
    """
    syms = sorted({str(s.get("symbol")) for s in sigs})
    seen: list[dict] = []
    for sym in syms:
        sub = [s for s in sigs if str(s.get("symbol")) == sym]
        seen.extend(sub)
    return simulate(df, seen, cfg, balance0=balance0, risk_pct=risk_pct,
                    cooldown_bars=0, max_bars=max_bars)


def _sanitize_finite(obj):
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"non-finite float in run card: {obj}")
        return obj
    if isinstance(obj, dict):
        return {str(k): _sanitize_finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_finite(x) for x in obj]
    return obj


def build_run_card(args_dict: dict, frames: dict, results: dict,
                   *, root_dir: Path | None = None) -> dict:
    """Run Card bat bien cho backtest (`ATB-P1-02`): hash code, data, cost_model, limitations."""
    root = Path(root_dir) if root_dir else Path(__file__).resolve().parent
    code_h = hashlib.sha256()
    for fname in ("backtest.py", "indicators.py", "trade_mgmt.py", "strategy.py", "learner.py"):
        fp = root / fname
        code_h.update(fname.encode("utf-8"))
        if fp.is_file():
            code_h.update(fp.read_bytes())
    data_hashes: dict[str, str] = {}
    for sym, df in sorted((frames or {}).items()):
        dh = hashlib.sha256()
        if df is not None and len(df):
            dh.update(str(len(df)).encode("utf-8"))
            if "ts" in df.columns:
                dh.update(str(df["ts"].iloc[0]).encode("utf-8"))
                dh.update(str(df["ts"].iloc[-1]).encode("utf-8"))
            cols = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
            if cols:
                dh.update(df[cols].to_numpy(dtype="float64", copy=False).tobytes())
        data_hashes[str(sym)] = dh.hexdigest()[:16]
    summary = {}
    for name, val in (results or {}).items():
        st = (val or {}).get("stats") or {}
        summary[str(name)] = {
            "n": int(st.get("n") or 0),
            "wr": st.get("wr"),
            "net_pf": st.get("net_pf"),
            "exp_r": st.get("exp_r"),
            "max_dd_pct": st.get("max_dd_pct"),
            "breakeven_fee_bps": st.get("breakeven_fee_bps"),
            "verdict": (val or {}).get("verdict"),
        }
    return _sanitize_finite({
        "schema_ver": "bt_run_card_v1",
        "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_sha256": code_h.hexdigest()[:16],
        "data_sha256": data_hashes,
        "cost_model": {
            "fee_roundtrip_pct": float(FEE_ROUNDTRIP_PCT),
            "slippage_pct": float(SLIPPAGE_PCT),
        },
        "limitations": [
            "no_historical_news",
            "no_historical_oi_funding",
            "pessimistic_intrabar_liq_sl_first",
            "single_slot_per_symbol",
        ],
        "args": dict(args_dict or {}),
        "summary": summary,
    })


def write_run_card(card: dict, out_path: str | Path) -> Path:
    """Ghi Run Card atomic voi `allow_nan=False` canh `backtest_result.json`."""
    p = Path(out_path)
    card_path = p.with_name(p.stem + ".run_card.json")
    payload = json.dumps(_sanitize_finite(card), ensure_ascii=False, indent=1, allow_nan=False)
    card_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = card_path.with_suffix(card_path.suffix + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(card_path)
    return card_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Backtest nhanh 4 cap Binance Futures")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--tf", default="5m")
    ap.add_argument("--min-alpha", type=float, default=0.05)
    ap.add_argument("--score", type=float, default=0.0, help="nguong score100 toi thieu")
    ap.add_argument("--symbols", default=",".join(SYMBOLS))
    ap.add_argument("--risk", type=float, default=0.005, help="risk/lệnh (0.005 = 0.5%)")
    ap.add_argument("--balance", type=float, default=1000.0)
    ap.add_argument("--csv", default="", help="duong dan file CSV/ASCII cho 1 symbol (0 API)")
    ap.add_argument("--csv-dir", default="", help="thu muc chua file <SYMBOL>_<TF>.csv (0 API)")
    ap.add_argument("--mode", default="baseline",
                    choices=("baseline", "fakey", "channel_bounce", "st_adx"),
                    help="che do sinh tin hieu backtest")
    ap.add_argument("--validate", action="store_true",
                    help="chay kiem dinh thong ke (bootstrap Sharpe CI, permutation MaxDD, 4 cua so, ATB-P2-02)")
    ap.add_argument("--out", default="logs/backtest_result.json")
    args = ap.parse_args(argv)

    ex = None
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    frames: dict[str, pd.DataFrame] = {}
    for sym in symbols:
        try:
            csv_file = resolve_csv_for_symbol(sym, args.csv, args.csv_dir, args.tf)
            if csv_file is not None:
                df = load_csv_klines(csv_file, timeframe=args.tf)
                src_tag = f"CSV {csv_file.name}"
            else:
                if ex is None:
                    try:
                        import ccxt  # type: ignore
                        ex = ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})
                    except Exception as exc:  # pragma: no cover
                        print(f"[FAIL] khong import duoc ccxt: {exc}")
                        return 2
                df = fetch_klines(sym, args.tf, args.days, exchange=ex)
                src_tag = f"{args.days} ngay"
            if len(df) > 300:
                frames[sym] = df
                print(f"[OK] {sym}: {len(df)} nen ({args.tf}, {src_tag})")
            else:
                print(f"[SKIP] {sym}: chi {len(df)} nen")
        except Exception as exc:
            print(f"[FAIL] {sym}: {exc}")

    if not frames:
        print("[FAIL] khong co du lieu")
        return 2

    rows = []
    full: dict = {}
    sig_cache: dict[str, list[dict]] = {}
    for sym, df in frames.items():
        sigs = build_signals(df, min_alpha=args.min_alpha, min_score100=args.score, mode=args.mode)
        for s in sigs:
            s["symbol"] = sym
        sig_cache[sym] = sigs
        print(f"    {sym}: {len(sigs)} tin hieu (alpha>={args.min_alpha})")

    for name, cfg in VARIANTS.items():
        all_trades: list[dict] = []
        eq = [args.balance]
        bal = args.balance
        per_sym: dict = {}
        for sym, df in frames.items():
            res = simulate(df, sig_cache[sym], cfg, balance0=bal, risk_pct=args.risk)
            per_sym[sym] = res["stats"]
            all_trades += res["trades"]
            bal = max(0.0, bal + sum(t["pnl"] for t in res["trades"]))
            eq += res["equity"][1:]
        st = stats(all_trades, eq, args.balance)
        v = verdict(st)
        entry_res: dict = {"stats": st, "verdict": v, "by_pair": per_sym}
        if args.validate:
            tools_dir = str(Path(__file__).resolve().parent / "tools")
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            import stress_harness as SH
            pnls = [float(t.get("pnl") or 0.0) for t in all_trades]
            entry_res["validation"] = {
                "sharpe_ci": SH.bootstrap_sharpe_ci(pnls),
                "dd_perm": SH.dd_permutation_pvalue(pnls, args.balance),
                "windows": SH.window_consistency(all_trades, n_windows=4),
            }
        rows.append((name, st, v, per_sym))
        full[name] = entry_res

    print("\n" + "=" * 96)
    print(f"BACKTEST {args.tf} | mode={args.mode} | {args.days} ngay | min_alpha={args.min_alpha} "
          f"| score>={args.score} | risk={args.risk:.2%}")
    print("=" * 96)
    hdr = (f"{'variant':24} {'n':>5} {'WR%':>6} {'PF':>6} {'E(R)':>7} "
           f"{'net$':>9} {'DD%':>6} {'streak':>6} {'verdict':>17}")
    print(hdr)
    print("-" * 96)
    for name, st, v, _ in rows:
        print(f"{name:24} {st['n']:>5} {st['wr'] * 100:>6.1f} {st['net_pf']:>6.2f} "
              f"{st['exp_r']:>7.3f} {st['net']:>9.2f} {st['max_dd_pct']:>6.2f} "
              f"{st['streak_loss']:>6} {v:>17}")
    print("-" * 96)
    best = max(rows, key=lambda r: (r[1]["net_pf"], r[1]["exp_r"]))
    print(f"BEST: {best[0]}  WR={best[1]['wr'] * 100:.1f}%  PF={best[1]['net_pf']} "
          f"E={best[1]['exp_r']}R  verdict={best[2]}")
    bs = best[1]
    for key in ("by_symbol", "by_direction", "by_strategy", "by_regime"):
        if bs.get(key):
            print(f"  {key}: " + " | ".join(
                f"{k}: n={v['n']} WR={v['wr'] * 100:.0f}% avgR={v['avgR']}"
                for k, v in sorted(bs[key].items())))
    print(f"  exit_mix: {bs.get('exit_mix')}")
    if bs.get("breakeven_fee_bps") is not None:
        print(f"  fee_edge: breakeven={bs['breakeven_fee_bps']:.2f} bps/chieu | drag={bs.get('fee_drag_pct')}%")
    if args.validate and full.get(best[0], {}).get("validation"):
        val = full[best[0]]["validation"]
        ci, dp, wc = val["sharpe_ci"], val["dd_perm"], val["windows"]
        print(f"  validate: Sharpe_CI=[{ci.get('p05')},{ci.get('p95')}] P(>0)={ci.get('prob_positive')} "
              f"| DD_p={dp.get('p_value_dd')} | win={wc.get('positive_windows')}/{wc.get('n_windows')}")

    try:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"args": vars(args), "results": full}, f,
                      ensure_ascii=False, indent=1)
        rc_path = write_run_card(build_run_card(vars(args), frames, full), args.out)
        print(f"[OK] da luu {args.out} (+ run_card: {rc_path.name})")
    except Exception as exc:  # pragma: no cover
        print(f"[WARN] khong luu duoc {args.out}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


