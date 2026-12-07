"""Derivatives data: OI / funding / liquidation / long-short (muc 10-11 tai lieu).

Nguon: Binance Futures public API (khong can key) + Coinglass RSS (mo ta).
OI/funding la boi canh, KHONG phai tin hieu vao lenh doc lap.

(07/12) Da sua loi tinh nham `oi_chg_24h` tu hieu so 1h `ls_ratio` -> doc `openInterestHist` that,
va cho tat ca request di qua Session co pool + weight/ban guard cua `exchange.py`.
"""
from __future__ import annotations

from pathlib import Path
import time

import requests
from requests.adapters import HTTPAdapter

import exchange as EX

ROOT = Path(__file__).resolve().parent
_SESSION: requests.Session | None = None


def _session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        s = requests.Session()
        ad = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=1)
        s.mount("https://", ad)
        s.mount("http://", ad)
        _SESSION = s
    return _SESSION


def _get_json(url: str, params: dict, *, base_dir=None, timeout: float = 10.0):
    """GET HTTP co kiem soat weight 1M va ghi nhan 418/429 vao api_ban.json."""
    base = Path(base_dir) if base_dir is not None else ROOT
    try:
        r = _session().get(url, params=params, timeout=timeout)
        if r.status_code in (418, 429):
            EX.note_error_ban(base, f"{r.status_code} {r.text[:160]}")
            return None
        used = EX.weight_used(r.headers)
        wait = EX.throttle_seconds(used)
        if wait > 0:
            time.sleep(min(wait, 5.0))
        if r.ok:
            return r.json()
    except Exception:
        pass
    return None


def fetch_oi_funding(symbol_ccxt: str, *, base_dir=None) -> dict:
    """symbol_ccxt dang 'BTC/USDT:USDT' -> OI hien tai + % thay doi OI that (openInterestHist) + funding.
    Tra {oi, oi_chg_24h, oi_chg_4h, funding, fund_annual, ls_ratio}. Loi -> gia tri 0."""
    out = {
        "oi": 0.0,
        "oi_chg_24h": 0.0,
        "oi_chg_4h": 0.0,
        "funding": 0.0,
        "fund_annual": 0.0,
        "ls_ratio": 0.0,
    }
    try:
        base = symbol_ccxt.split("/")[0]
        sym = f"{base}USDT"
        d_oi = _get_json("https://fapi.binance.com/fapi/v1/openInterest", {"symbol": sym}, base_dir=base_dir)
        if isinstance(d_oi, dict):
            out["oi"] = float(d_oi.get("openInterest") or 0.0)

        d_hist = _get_json(
            "https://fapi.binance.com/futures/data/openInterestHist",
            {"symbol": sym, "period": "1h", "limit": 24},
            base_dir=base_dir,
        )
        if isinstance(d_hist, list) and len(d_hist) >= 2:
            vals = [float(x.get("sumOpenInterest") or 0.0) for x in d_hist if float(x.get("sumOpenInterest") or 0.0) > 0]
            if len(vals) >= 2 and vals[0] > 0:
                out["oi_chg_24h"] = round((vals[-1] - vals[0]) / vals[0], 4)
            if len(vals) >= 5 and vals[-5] > 0:
                out["oi_chg_4h"] = round((vals[-1] - vals[-5]) / vals[-5], 4)

        d_prem = _get_json("https://fapi.binance.com/fapi/v1/premiumIndex", {"symbol": sym}, base_dir=base_dir)
        if isinstance(d_prem, dict):
            out["funding"] = float(d_prem.get("lastFundingRate") or 0.0)
            out["fund_annual"] = round(out["funding"] * 3 * 365 * 100, 3)

        d_ls = _get_json(
            "https://fapi.binance.com/futures/data/globalLongShortAccountRatio",
            {"symbol": sym, "period": "1h", "limit": 1},
            base_dir=base_dir,
        )
        if isinstance(d_ls, list) and d_ls:
            out["ls_ratio"] = float(d_ls[-1].get("longShortRatio") or 0.0)
    except Exception:
        pass
    return out


def derivatives_guard(oi: float, funding: float, ls_ratio: float) -> dict:
    """Canh bao cuc doan (muc 11, 27 tai lieu): dong Long + funding cao = de bi short-squeeze
    nguoc lai. Tra {warn: str|None, halve: bool}."""
    if funding >= 0.001 and ls_ratio >= 2.0:
        return {"warn": f"Long dong ({ls_ratio}) + funding cao ({funding}) — de dump",
                "halve": True}
    if funding <= -0.001 and ls_ratio <= 0.5 and ls_ratio > 0:
        return {"warn": f"Short dong ({ls_ratio}) + funding am ({funding}) — de squeeze",
                "halve": True}
    return {"warn": None, "halve": False}


def fetch_liquidations(symbol_ccxt: str, limit: int = 50, *, base_dir=None) -> dict:
    """Lenh thanh ly gan nhat (muc 10.3): Binance forceOrders. Tra {long_liq, short_liq, total, dominance}."""
    out = {"long_liq": 0.0, "short_liq": 0.0, "total": 0.0, "dominance": 0.0}
    try:
        base = symbol_ccxt.split("/")[0]
        sym = f"{base}USDT"
        data = _get_json(
            "https://fapi.binance.com/fapi/v1/forceOrders",
            {"symbol": sym, "limit": min(limit, 100)},
            base_dir=base_dir,
        )
        if isinstance(data, list):
            for o in data:
                q = float(o.get("origQty") or o.get("executedQty") or 0.0)
                px = float(o.get("price") or o.get("avgPrice") or 0.0)
                notional = q * px
                out["total"] += notional
                if str(o.get("side", "")).upper() == "SELL":
                    out["long_liq"] += notional  # Long bi thanh ly = lenh SELL
                else:
                    out["short_liq"] += notional
            tot = out["total"]
            out["dominance"] = round((out["long_liq"] - out["short_liq"]) / max(tot, 1e-9), 3) if tot else 0.0
            for k in ("long_liq", "short_liq", "total"):
                out[k] = round(out[k], 2)
    except Exception:
        pass
    return out
