"""agents.py — tang multi-AI agent (Phase 1: CHI CO VAN, offline-testable).

Vi sao thiet ke nhu vay (doc ky truoc khi mo rong):
- Moi quyet dinh TIEN (qty, SL/TP, veto, kill-switch, tran risk) van do cac ham
  TAT DINH quyet dinh (risk.py / portfolio.py / turbo_demo.py). Agent KHONG duoc
  sua chung, khong duoc mo/dong lenh, khong duoc doi trong so.
- Provider INJECTABLE: StubProvider (offline, tat dinh, khong mang) |
  OpenAIProvider | AnthropicProvider (REST qua `requests` co san; thieu key ->
  tu dong quay ve stub). Nho vay: test suite khong bao gio cham mang, va bot van
  chay y nguyen khi chua co API key (Phase 1).
- Moi cau tra loi phai la JSON dung schema {"action", "confidence", "reasons",
  "risk_flags"}; sai/khong doc duoc -> NO_OPINION (fail-open, khong nem loi).
- Guardrail bat buoc: cache TTL, timeout, tran so cuoc goi/ngay, tran chi phi/ngay,
  circuit breaker khi loi lien tiep. Loi -> NO_OPINION, khong bao gio lam chet
  vong lap trading.
- shadow=True (mac dinh Phase 1): quyet dinh chi duoc GHI NHAN vao journal
  (event=AGENT) de do luong, khong anh huong hanh vi bot.

CLI:
    python agents.py --selftest          # chay stub offline + in quyet dinh
    python agents.py --stats             # trang thai ngan sach/chi phi + dem AGENT
"""
from __future__ import annotations

import argparse
import concurrent.futures as _fut
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

# Tu nap .env (giong config.py): neu khong, chay `python agents.py ...` hoac import
# rieng module se KHONG thay COPILOT_GITHUB_TOKEN/OPENAI_API_KEY -> provider that
# bao "No authentication information found" (da gap that 01/10/2026).
_DOTENV_LOADED = False
try:  # pragma: no cover - phu thuoc moi truong
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()
    _DOTENV_LOADED = True
except Exception:  # noqa: BLE001
    pass

ACTIONS = ("ALLOW", "VETO", "NO_OPINION")
ROLES = ("macro", "critic", "review", "reflect", "arbiter")
# Hoi dong (council) = 2 vong + chu toa: macro -> critic (da doc y kien macro) -> arbiter.
COUNCIL_ROLES = ("macro", "critic", "arbiter")
# Hoi dong NHIEU MODEL THAT (kiem chung qua Copilot CLI headless, 01/10/2026).
# 5 model con lai trong model picker (gpt-5.3-codex, gpt-5.6-luna, gpt-6-luna,
# grok-4.7, mai-code-1.1-flash) van o trang thai cho cap quyen headless -> treo
# roi tu fail-open ve NO_OPINION; KHONG dua vao danh sach mac dinh nay.
COUNCIL_MULTI_MODELS = ("claude-sonnet-5.5", "claude-sonnet-5", "claude-haiku-4.5",
                       "gemini-3.8-flash", "grok-4.6", "kimi-k3", "gpt-5.6-terra")
STATE_PATH = "logs/agent_state.json"
JOURNAL_PATH = "logs/journal.jsonl"
# (09/12, B-083) Khoa CHUNG cho moi instance AgentBudget cung tro 1 file state.
# `multi_model_council` tao 2 instance (`budget` + `hard_budget`) va chay song song
# nhieu luong; khong co khoa + khong doc lai file thi `save()` (ghi NGUYEN dict) cua
# instance nay se XOA cap nhat cua instance kia.
_STATE_LOCK = threading.RLock()
# (05/10) Session-level: provider nao bi "het" (ALL model abstain) -> cam den khi restart.
_PROVIDER_BLOCKED: dict = {}  # name -> True (session block) | "pause:<ts>" | "date:YYYY-MM-DD"
# (08/10) Provider da PAUSE 1 lan trong session nay chua (lan 2 exhausted -> block han).
_PROVIDER_PAUSED_BEFORE: dict = {}  # tag -> True
PROPOSALS_PATH = "logs/agent_proposals.jsonl"
# Phase 3: chi cho phep de xuat trong PHAM VI nay — moi thu khac bi tu choi.
PROPOSAL_TYPES = ("block_strategy", "unblock_strategy", "watch_strategy", "none")
PROPOSAL_TARGETS = ("A_TREND_PULLBACK", "B_BREAKOUT_RETEST", "C_LIQ_SWEEP_RECLAIM",
                    "D_RANGE_REVERSAL")
# Tu khoa cam: de xuat cham vao risk/size/SL/TP/leverage => REJECT ngay.
FORBIDDEN_TERMS = ("risk", "size", "qty", "quantity", "sl_", "tp_", "stoploss",
                   "takeprofit", "leverage", "kill", "max_total", "margin",
                   "balance", "capital")

# USD / 1 trieu token (in, out) — uoc luong de chan chi phi, khong phai hoa don.
PRICES: dict = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "qwen3.8-27b": (0.50, 3.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "stub-rules": (0.0, 0.0),
}
DEFAULT_PRICE = (1.00, 3.00)   # model la -> tinh gia cao cho an toan


def approx_tokens(text) -> int:
    """Uoc luong token (1 token ~ 4 ky tu) — dung cho tran chi phi."""
    return max(1, len(str(text or "")) // 4)


def price_of(model: str) -> tuple:
    m = str(model or "")
    for k, v in PRICES.items():
        if k in m:
            return v
    return DEFAULT_PRICE


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = price_of(model)
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 8)


def _f(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _cache_key(role: str, model: str, payload: dict) -> str:
    raw = json.dumps([role, model, payload], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


# ---- (08/10) RETRY loi tam thoi (429/5xx/timeout) truoc khi NO_OPINION --------------
# Hoc tu AutoResearch ("up to three attempts for temporary network errors, 429, 5xx")
# va OmniRoute (quota-aware auto-fallback): 429/5xx thuong la quota/treo TAM THOI,
# thu lai 1-2 lan se co phieu thay vi mat phieu vo co. Loi vinh vien (401 invalid key,
# 400 bad request) -> fail NGAY de khong dot them nguyen sach (dung vu Muse 401).
_TRANSIENT_MARKS = ("429", "500", "502", "503", "504", "timeout", "timed out",
                    "connection", "too many requests", "rate limit", "temporar",
                    # (17/11) ECONNRESET/EPIPE/socket hang up: gateway/ISP cat ket noi giua
                    # ECONNRESET ... (Request ID: ...)` — TRUOC day chi retry 0,3s x2 nen
                    # cau dao provider bat va hoi dong "im lang" (dung lop B-051/B-052).
                    "econnreset", "connection reset", "connection aborted", "econnrefused",
                    "epipe", "socket hang up", "network is unreachable",
                    "getaddrinfo", "name resolution")
_RETRY_SLEEP_SEC = 0.3
_RETRY_SLEEP_CAP = 8.0          # (17/11) backoff luy thua, tran 8s


def _backoff_sleep(attempt: int, base: float = _RETRY_SLEEP_SEC,
                   cap: float = _RETRY_SLEEP_CAP) -> float:
    """Thoi gian cho truoc lan thu `attempt` (1-based): base*2^(attempt-1), tran `cap`.

    Vi sao (17/11): nghi 0,3s co dinh khong du cho gateway/ISP mo lai ket noi (ECONNRESET
    thuong keo dai vai giay) ⇒ 2 lan thu lien tiep deu that bai ⇒ `AgentBudget` TAT provider
    va hoi dong mat 1 giong ma khong ai biet vi sao.
    """
    try:
        return min(float(cap), max(0.0, float(base) * (2 ** max(0, int(attempt) - 1))))
    except (TypeError, ValueError):
        return _RETRY_SLEEP_SEC

# (08/10) Chi dan CUC CHAT cho lan "sua JSON" (xem AgentLayer.vote): model tra van ban
# thay vi JSON -> hoi lai 1 lan voi rang buoc nay (re hon fine-tune, hoat dong moi provider).
_STRICT_SUFFIX = (
    "\n\nQUAN TRONG: TRA VE DUY NHAT 1 JSON, khong van ban, khong markdown, dung schema: "
    '{"action":"ALLOW|VETO|NO_OPINION","confidence":0..1,"reasons":["..."],'
    '"risk_flags":["..."]}')


def _is_transient_error(e: BaseException) -> bool:
    try:  # pragma: no cover - phu thuoc requests
        import requests
        if isinstance(e, requests.exceptions.Timeout):
            return True
        if isinstance(e, requests.exceptions.ConnectionError):
            return True
        if isinstance(e, requests.exceptions.HTTPError):
            code = int(getattr(getattr(e, "response", None), "status_code", 0) or 0)
            return code == 429 or code >= 500
    except Exception:  # noqa: BLE001
        pass
    return any(m in str(e).lower() for m in _TRANSIENT_MARKS)


def _raise_http(r) -> None:
    """(09/12, B-082) Nem loi HTTP nhung message phai cho MA + THAN phan hoi len TRUOC.

    Vi sao: `raise_for_status()` chi sinh `401 Client Error: Unauthorized for url: <URL>`,
    trong khi `note` cua phieu bi cat **120 ky tu** (`AgentLayer.vote`) => URL dai an het
    cho, con than phan hoi — thu DUY NHAT noi "key sai" hay "sai region/endpoint" — bi vut.
    Do that 07/12: seat `qwencloud/qwen3.8-27b` tra 401 nhung journal chi co `ERR`,
    khong co ma AUTH, nguoi van hanh khong biet phai sua gi.

    Giu NGUYEN loai `HTTPError` + `response` de `_is_transient_error` van dung
    (429/5xx -> retry; 401/403 -> khong retry). Doi tuong gia lap (test/Proxy) nem loi
    khong phai HTTPError, hoac khong co than phan hoi -> giu nguyen loi cu.
    """
    try:
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001 — chi dinh tuyen loi, khong nuot
        import requests
        code = int(getattr(r, "status_code", 0) or 0)
        body = " ".join(str(getattr(r, "text", "") or "").split())[:200]
        if code >= 400 and body and isinstance(e, requests.exceptions.HTTPError):
            raise requests.exceptions.HTTPError(
                "HTTP %d: %s" % (code, body),
                response=getattr(e, "response", None) or r,
                request=getattr(e, "request", None)) from e
        raise


def _complete_with_retry(provider, system: str, user: str, *, timeout: float = 8.0,
                         attempts: int = 2, sleep_sec: float = _RETRY_SLEEP_SEC):
    """Goi provider.complete; loi tam thoi -> thu lai (`attempts` lan). Loi vinh vien -> nem ngay."""
    _assert_io_unlocked("provider.complete")
    last: BaseException | None = None
    for i in range(max(1, int(attempts))):
        try:
            return provider.complete(system, user, timeout=timeout), i + 1
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 >= attempts or not _is_transient_error(e):
                raise
            time.sleep(_backoff_sleep(i + 1, sleep_sec))
    raise last  # pragma: no cover


def classify_provider_error(rc: int, text: str = "") -> str:
    """Phan loai ket qua 1 lan goi provider -> ma MAY doc duoc (ham THUAN TUY).

    Ma tra ve:
      - OK                 : thanh cong
      - MODEL_GATED        : model khong nam trong goi tai khoan
      - MODEL_FORMAT       : dinh dang ten model sai
      - GRAMMAR_UNSUPPORTED: server local/gateway khong ho tro json_schema / gbnf
      - GUARDRAIL_BLOCKED  : bi bo loc noi dung cua provider chan
      - AUTH               : HTTP 401 / 403 / thieu hoac sai API key / chua dang nhap
      - PAYMENT            : HTTP 402 / het credit (phai nap, khong tu reset)
      - QUOTA              : het quota chu ky / thang
      - RATE               : HTTP 429 / rate limit tam thoi
      - NETWORK            : loi mang / DNS / reset ket noi
      - ERR                : loi chua phan loai

    Ghi chu (B-051, B-052, B-082 + H-05):
    - HTTP 401/403 tu `_raise_http` ("HTTP 401: ...") va "Invalid API-key provided"
      phai ve AUTH de phan biet ro voi ERR va chan retry lap lai vo nghia.
    - HTTP 402 / payment required tach thanh PAYMENT thay vi QUOTA.
    - Loi grammar/schema cua llamafile tach thanh GRAMMAR_UNSUPPORTED de ha mode sach.
    - Loi content filter/guardrail tach thanh GUARDRAIL_BLOCKED.
    - Loi mang/DNS/ECONNRESET tach thanh NETWORK (zero-spend retry ladder SC-09).
    - Loi thieu goi model cli ("not available") -> MODEL_GATED.
    """
    t = str(text or "").lower()
    if "payment required" in t or "402" in t or "insufficient credit" in t \
            or "billing" in t or "out of credits" in t:
        return "PAYMENT"
    if "not available" in t:
        return "MODEL_GATED"
    if "invalid model format" in t or "model format" in t:
        return "MODEL_FORMAT"
    if any(m in t for m in ("content_filter", "content management policy", "guardrail", "safety_ratings")):
        return "GUARDRAIL_BLOCKED"
    if rc == 0:
        if "exceeded your monthly quota" in t or "insufficient quota" in t:
            return "QUOTA"
        return "OK"
    if any(m in t for m in ("gbnf", "bad response_format", "unsupported response_format", "json_schema unsupported", "grammar parse", "invalid grammar")):
        return "GRAMMAR_UNSUPPORTED"
    if ("no authentication information" in t or "not logged in" in t
            or "authentication" in t and "token" in t
            or "unauthorized" in t or "invalid api-key" in t or "invalid api key" in t
            or "http 401" in t or "http 403" in t
            or "401 client error" in t or "403 client error" in t):
        return "AUTH"
    if "exceeded your monthly quota" in t or "quota" in t:
        return "QUOTA"
    if "rate limit" in t or "429" in t or "too many requests" in t:
        return "RATE"
    if any(m in t for m in ("econnreset", "connection reset", "connection aborted",
                            "econnrefused", "epipe", "socket hang up",
                            "network is unreachable", "getaddrinfo", "name resolution",
                            "cannot connect to api", "connection error")):
        return "NETWORK"
    return "ERR"


def parse_decision(text: str, *, role: str = "", agent: str = "") -> dict:
    """Doc JSON agent tra ve -> dict chuan hoa. Sai -> NO_OPINION (fail-open).

    Chap nhan ca truong hop model tra ve van ban co JSON lan trong
    (lay doan {...} dau tien). Khong bao gio nem loi.
    """
    out = {"action": "NO_OPINION", "confidence": 0.0, "reasons": [],
           "risk_flags": [], "parse": "fail"}
    raw = str(text or "").strip()
    if not raw:
        return out
    data = None
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        i, j = raw.find("{"), raw.rfind("}")
        if 0 <= i < j:
            try:
                data = json.loads(raw[i:j + 1])
            except Exception:  # noqa: BLE001
                data = None
    if not isinstance(data, dict):
        return out
    act = str(data.get("action") or data.get("verdict") or "").strip().upper()
    act = act.replace(" ", "_")
    if act not in ACTIONS:
        act = {"BLOCK": "VETO", "BLOCKED": "VETO", "NO": "VETO", "YES": "ALLOW",
               "PASS": "ALLOW", "HOLD": "NO_OPINION", "NONE": "NO_OPINION"}.get(act,
                                                                               "NO_OPINION")
    reasons = data.get("reasons") or data.get("reason") or []
    if isinstance(reasons, str):
        reasons = [reasons]
    flags = data.get("risk_flags") or data.get("flags") or []
    if isinstance(flags, str):
        flags = [flags]
    return {
        "action": act,
        "confidence": max(0.0, min(1.0, _f(data.get("confidence"), 0.0))),
        "reasons": _clean_reasons(reasons),
        "risk_flags": [str(x)[:60] for x in list(flags)[:6]],
        "parse": "ok",
        "role": role, "agent": agent,
    }


@dataclass
class Decision:
    """Ket qua 1 lan 'xin y kien' agent (chi de doc/ghi nhan)."""

    role: str
    agent: str
    action: str = "NO_OPINION"
    confidence: float = 0.0
    reasons: list = field(default_factory=list)
    risk_flags: list = field(default_factory=list)
    provider: str = "stub"
    model: str = ""
    shadow: bool = True
    cache_hit: bool = False
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    ts: float = field(default_factory=time.time)
    note: str = ""
    # Van ban goc tu provider (cat bot) — Phase 3 can doc lai JSON de xuat.
    raw_text: str = ""
    prompt_hash: str = ""
    ctx_schema_ver: str = ""
    ctx_elided_chars: int = 0
    pg_findings: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


# ---- Provider (injectable) -----------------------------------------------------

class StubProvider:
    """Provider OFFLINE tat dinh — dung luat don gian, khong goi mang.

    Vai tro: (1) cho test suite chay khong can key/mang; (2) la phuong an du phong
    khi thieu key (Phase 2) => van co y kien 'co ly' thay vi im lang.
    """

    name = "stub"

    def __init__(self, model: str = "stub-rules"):
        self.model = model
        self.calls = 0

    def complete(self, system: str, user: str, *, timeout: float = 5.0) -> dict:
        self.calls += 1
        feats: dict = {}
        i, j = str(user).find("{"), str(user).rfind("}")
        if 0 <= i < j:
            try:
                feats = json.loads(str(user)[i:j + 1]) or {}
            except Exception:  # noqa: BLE001
                feats = {}
        role = str(feats.get("role") or "")
        news = _f(feats.get("news_score"))
        urg = _i(feats.get("urgent_bearish"))
        rsi = _f(feats.get("rsi"), 50.0)
        atr_pct = _f(feats.get("atr_pct"))
        alpha = _f(feats.get("alpha"))
        direction = str(feats.get("direction") or "").upper()
        flags: list = []
        action, conf, why = "NO_OPINION", 0.0, []

        if news <= -0.5:
            action, conf = "VETO", min(0.9, 0.5 + abs(news) / 2)
            why.append(f"news_score {news:+.2f} rat tieu cuc")
            flags.append("macro_negative")
        if role == "macro" and urg >= 20:
            action, conf = "VETO", max(conf, 0.7)
            why.append(f"{urg} tin khan cap vi mo")
            flags.append("urgent_macro")
        if role == "critic":
            # (05/10) EMA crossover + trend analysis (StubProvider nang cao)
            ema_diff = _f(feats.get("ema_diff"), 0.0)
            vol_ratio = _f(feats.get("vol_ratio"), 1.0)
            pattern = str(feats.get("pattern") or "")
            if direction == "LONG":
                if ema_diff < -0.005:
                    action, conf = "VETO", max(conf, 0.55)
                    why.append(f"LONG nhung EMA crossover giam (ema_diff={ema_diff:.4f})")
                    flags.append("ema_bearish")
                if pattern and "double_top" in pattern:
                    action, conf = "VETO", max(conf, 0.6)
                    why.append("LONG gap double_top - kha nang dao chieu cao")
                    flags.append("bearish_pattern")
            if direction == "SHORT":
                if ema_diff > 0.005:
                    action, conf = "VETO", max(conf, 0.55)
                    why.append(f"SHORT nhung EMA crossover tang (ema_diff={ema_diff:.4f})")
                    flags.append("ema_bullish")
                if pattern and "double_bottom" in pattern:
                    action, conf = "VETO", max(conf, 0.6)
                    why.append("SHORT gap double_bottom - kha nang dao chieu cao")
                    flags.append("bullish_pattern")
            if vol_ratio < 0.5:
                why.append(f"vol_ratio {vol_ratio:.2f} thap - thanh khoan yeu")
                flags.append("low_volume")
            if direction == "LONG" and rsi >= 75:
                action, conf = "VETO", max(conf, 0.5)
                why.append(f"LONG nhung RSI {rsi:.0f} qua mua")
                flags.append("overbought")
            if direction == "SHORT" and rsi <= 25:
                action, conf = "VETO", max(conf, 0.5)
                why.append(f"SHORT nhung RSI {rsi:.0f} qua ban")
                flags.append("oversold")
            if atr_pct >= 0.05:
                action, conf = "VETO", max(conf, 0.5)
                why.append(f"ATR {atr_pct:.1%} bien dong qua cao")
                flags.append("high_volatility")
            if abs(alpha) < 0.06:
                why.append(f"alpha {alpha:+.3f} qua mong")
        if role == "review":
            r_mult = _f(feats.get("r_multiple"))
            won = bool(feats.get("won"))
            if won and r_mult >= 0.5:
                action, conf = "ALLOW", 0.6
                why.append(f"thang {r_mult:+.2f}R — setup nay nen uu tien lap lai")
            elif (not won) and r_mult <= -0.9:
                action, conf = "VETO", 0.6
                why.append(f"thua {r_mult:+.2f}R (SL day du) — tranh lap lai setup tuong tu")
            else:
                why.append(f"ket qua {r_mult:+.2f}R — chua du de ket luan")
        if role == "reflect":
            st = feats.get("by_strategy") or {}
            for tgt, sv in st.items():
                n = _i(sv.get("n"))
                avg = _f(sv.get("avg_r"))
                if n >= _i(feats.get("reflect_min_n"), 20) and avg <= -0.05:
                    action, conf = "VETO", 0.6
                    why.append(f"{tgt}: n={n}, avgR={avg:+.3f} -> de xuat block_strategy")
                    flags.append("propose_block:" + str(tgt))
            if action == "NO_OPINION":
                why.append("khong nhom nao du bang chung am de de xuat")
        if action == "NO_OPINION" and news >= 0.2 and abs(alpha) >= 0.1:
            action, conf = "ALLOW", 0.5
            why = [f"news {news:+.2f} ho tro, alpha {alpha:+.3f}"]
        if role == "reflect":
            props = [{"type": "block_strategy", "target": f.split(":", 1)[1],
                      "reason": w, "evidence": {}}
                     for f, w in zip(flags, why)
                     if str(f).startswith("propose_block:")]
            text = json.dumps({"proposals": props, "confidence": round(conf, 2),
                               "reasons": why or ["khong de xuat gi"]},
                              ensure_ascii=False)
        else:
            text = json.dumps({"action": action, "confidence": round(conf, 2),
                               "reasons": why or ["khong du du lieu de ket luan"],
                               "risk_flags": flags}, ensure_ascii=False)
        return {"text": text, "tokens_in": approx_tokens(system + user),
                "tokens_out": approx_tokens(text)}
# ---- Phase 3: de xuat chinh strategy (PHAI qua gate TAT DINH) -----------------

def parse_proposals(text: str, role: str = "reflect") -> dict:
    """Doc JSON de xuat tu agent -> {"proposals": [...], "reasons", "confidence"}.

    Chap nhan JSON lan trong van ban; moi proposal duoc chuan hoa ve
    {"type", "target", "value", "reason", "evidence"}. Khong bao gio nem loi.
    """
    out = {"proposals": [], "reasons": [], "confidence": 0.0, "parse": "fail"}
    raw = str(text or "").strip()
    if not raw:
        return out
    data = None
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        i, j = raw.find("{"), raw.rfind("}")
        if 0 <= i < j:
            try:
                data = json.loads(raw[i:j + 1])
            except Exception:  # noqa: BLE001
                data = None
    if not isinstance(data, dict):
        return out
    props = data.get("proposals") or data.get("proposal") or []
    if isinstance(props, dict):
        props = [props]
    norm: list = []
    for p in list(props)[:10]:
        if isinstance(p, str):
            norm.append({"type": p.strip().lower(), "target": "", "value": None,
                         "reason": "", "evidence": {}})
            continue
        if not isinstance(p, dict):
            continue
        norm.append({
            "type": str(p.get("type") or p.get("action") or "").strip().lower(),
            "target": str(p.get("target") or p.get("strategy") or "").strip().upper(),
            "value": p.get("value"),
            "reason": str(p.get("reason") or "")[:200],
            "evidence": p.get("evidence") if isinstance(p.get("evidence"), dict) else {},
        })
    reasons = data.get("reasons") or []
    if isinstance(reasons, str):
        reasons = [reasons]
    return {"proposals": norm,
            "reasons": [str(x)[:200] for x in list(reasons)[:5]],
            "confidence": max(0.0, min(1.0, _f(data.get("confidence"), 0.0))),
            "parse": "ok", "role": role}


def build_digest(journal: str = JOURNAL_PATH, blocked=()) -> dict:
    """Tong hop hieu qua THEO STRATEGY (tat dinh) lam du lieu cho agent phan tich.

    Dung dung cach ghep cap cua monitor_report (OPEN+CLOSE theo FIFO) de so lieu
    khop bao cao; KHONG gui du lieu tai khoan / thong tin nhay cam.
    """
    try:
        from monitor_report import load_journal, match_pairs
        opens, closes = load_journal(journal)
        pairs, still = match_pairs(opens, closes)
    except Exception:  # noqa: BLE001
        return {"n": 0, "by_strategy": {}, "current_block": list(blocked),
                "note": "loi doc journal"}
    agg: dict = {}
    dirs: dict = {}
    for o, c in pairs:
        s = str((o or {}).get("strategy") or "NONE").upper()
        a = agg.setdefault(s, {"n": 0, "wins": 0, "sum_r": 0.0})
        a["n"] += 1
        a["wins"] += 1 if c.get("won") else 0
        a["sum_r"] = round(a["sum_r"] + _f(c.get("r")), 4)
        d = str(c.get("direction") or "?").upper()
        dd = dirs.setdefault(d, {"n": 0, "sum_r": 0.0})
        dd["n"] += 1
        dd["sum_r"] = round(dd["sum_r"] + _f(c.get("r")), 4)
    by_strat = {k: {"n": v["n"], "wr": round(100.0 * v["wins"] / max(v["n"], 1), 1),
                    "avg_r": round(v["sum_r"] / max(v["n"], 1), 3), "sum_r": v["sum_r"]}
                for k, v in agg.items()}
    sums = [v["sum_r"] for v in agg.values()]
    return {"n": sum(v["n"] for v in agg.values()),
            "sum_r": round(sum(sums), 3),
            "by_strategy": by_strat,
            "by_direction": {k: {"n": v["n"], "avg_r": round(v["sum_r"] / max(v["n"], 1), 3)}
                             for k, v in dirs.items()},
            "current_block": [str(x) for x in (blocked or [])],
            "open_positions": len(still)}


def validate_proposals(props: list, digest: dict, *, min_n: int = 20,
                       min_abs_r: float = 0.05, max_accept: int = 2) -> list:
    """GATE TAT DINH cho de xuat (ly do Phase 3 an toan).

    Agent co the noi gi cung duoc, nhung de xuat chi duoc CHAP NHAN khi:
      * type nam trong PROPOSAL_TYPES (khac -> REJECT);
      * khong cham risk/size/SL/TP/leverage (FORBIDDEN_TERMS -> REJECT);
      * target hop le;
      * block:  n >= min_n VA avg_r <= -min_abs_r;
      * unblock: dang bi chan VA (avg_r >= +min_abs_r hoac n < 5);
      * toi da max_accept de xuat duoc chap nhan moi lan.
    """
    out: list = []
    accepted = 0
    stats = (digest or {}).get("by_strategy") or {}
    blocked = [str(x).upper() for x in (digest or {}).get("current_block") or []]
    for p in props or []:
        rec = dict(p)
        typ = str(p.get("type") or "").lower()
        tgt = str(p.get("target") or "").upper()
        blob = json.dumps(p, ensure_ascii=False).lower()
        st = stats.get(tgt) or {}
        n = _i(st.get("n"))
        avg = _f(st.get("avg_r"))
        why = ""
        if typ not in PROPOSAL_TYPES:
            why = f"type '{typ}' khong nam trong allowlist {PROPOSAL_TYPES}"
        elif any(t in blob for t in FORBIDDEN_TERMS):
            why = "de xuat cham vao risk/size/SL/TP/leverage (ngoai pham vi Phase 3)"
        elif typ in ("block_strategy", "unblock_strategy") and tgt not in PROPOSAL_TARGETS:
            why = f"target '{tgt}' khong hop le"
        elif typ == "block_strategy" and n < min_n:
            why = f"chua du mau: n={n} < {min_n}"
        elif typ == "block_strategy" and avg > -min_abs_r:
            why = f"avgR {avg:+.3f} chua du am (can <= -{min_abs_r})"
        elif typ == "block_strategy" and tgt in blocked:
            why = "target dang bi chan san"
        elif typ == "unblock_strategy" and tgt not in blocked:
            why = "target khong bi chan -> khong co gi de mo"
        elif typ == "unblock_strategy" and n >= 5 and avg < min_abs_r:
            why = f"avgR {avg:+.3f} chua du duong (can >= +{min_abs_r})"
        elif typ in ("block_strategy", "unblock_strategy") and accepted >= max_accept:
            why = f"vuot tran {max_accept} de xuat duoc chap nhan moi lan"
        rec["status"] = "REJECTED" if why else "ACCEPTED"
        rec["why"] = why or ("du bang chung, trong pham vi cho phep"
                             if typ != "none" else "khong de xuat gi")
        if not why and typ != "none":
            accepted += 1
        rec["digest_evidence"] = {"n": n, "avg_r": avg}
        out.append(rec)
    return out


class OpenAIProvider:
    """REST /v1/chat/completions — KHONG can SDK `openai` (dung `requests`)."""

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini", api_key: str = "",
                 base_url: str = "https://api.openai.com/v1"):
        self.model = model
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = os.getenv("OPENAI_BASE_URL", base_url)

    def complete(self, system: str, user: str, *, timeout: float = 6.0) -> dict:
        if not self.api_key:
            raise RuntimeError("thieu OPENAI_API_KEY")
        import requests  # da co trong dependencies
        r = requests.post(
            self.base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json"},
            json={"model": self.model, "temperature": 0.0, "max_tokens": 160,
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=timeout)
        r.raise_for_status()
        js = r.json()
        usage = js.get("usage") or {}
        return {"text": str((js.get("choices") or [{}])[0].get("message", {})
                            .get("content") or "").strip(),
                "tokens_in": _i(usage.get("prompt_tokens"), approx_tokens(system + user)),
                "tokens_out": _i(usage.get("completion_tokens"), 60)}


class AnthropicProvider:
    """REST /v1/messages — KHONG can SDK `anthropic` (dung `requests`)."""

    name = "anthropic"

    def __init__(self, model: str = "claude-3-5-haiku", api_key: str = "",
                 base_url: str = "https://api.anthropic.com/v1"):
        self.model = model
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        self.base_url = os.getenv("ANTHROPIC_BASE_URL", base_url)

    def complete(self, system: str, user: str, *, timeout: float = 6.0) -> dict:
        if not self.api_key:
            raise RuntimeError("thieu ANTHROPIC_API_KEY")
        import requests  # da co
        r = requests.post(
            self.base_url.rstrip("/") + "/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                     "Content-Type": "application/json"},
            json={"model": self.model, "max_tokens": 160, "temperature": 0.0,
                  "system": system, "messages": [{"role": "user", "content": user}]},
            timeout=timeout)
        r.raise_for_status()
        js = r.json()
        usage = js.get("usage") or {}
        parts = js.get("content") or []
        txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        return {"text": txt.strip(),
                "tokens_in": _i(usage.get("input_tokens"), approx_tokens(system + user)),
                "tokens_out": _i(usage.get("output_tokens"), 60)}


# ---- Phase 2 provider: dung subscription Copilot (khong can API key rieng) ----

# Shim do extension Copilot Chat dat vao PATH khi CHUA cai CLI that: no hoi
# "Install GitHub Copilot CLI? (y/N)" -> neu khong phat hien se TREO bot. Chan som.
_SHIM_MARKS = ("Cannot find GitHub Copilot CLI", "Install GitHub Copilot CLI?")
CLI_HINT = ("chay `npm install -g @github/copilot` roi `copilot login` "
            "(hoac dat COPILOT_GITHUB_TOKEN = PAT v2 co quyen 'Copilot Requests')")


def _subprocess_runner(cmd: list, timeout: float, cwd=None, env=None) -> tuple:
    """Chay lenh ngoai (injectable de test khong can subprocess that).

    stdin=DEVNULL -> CLI khong the hoi interactive => khong the treo bot.
    encoding='utf-8' + errors='replace': CLI (Copilot) tra van ban UTF-8 (tieng
    Viet, emoji...); mac dinh cua Windows la cp1252 -> tung gay UnicodeDecodeError
    lam hong ca luot vote (da gap that 01/10/2026).

    (05/10) creationflags=CREATE_NO_WINDOW tren Windows: bot chay duoi pythonw
    (KHONG co console) nen khi spawn con (node/copilot CLI), Windows tu mo 1 cua so
    console cho con -> nguoi dung thay "pop-up node" nhay len roi bien mat moi lan
    co vote. Flag nay cho con chay ngam, khong con cua so nao.

    (12/10) Dung chung `winproc.hide_kwargs()` (them ca SW_HIDE) de moi tien trinh
    con trong du an co cung mot cach an cua so.
    """
    try:
        import winproc
        return winproc.run_tree(cmd, timeout=timeout, cwd=cwd, env=env)
    except ImportError:
        import subprocess
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        return p.returncode, p.stdout or "", p.stderr or ""


def _extract_text(raw) -> str:
    """Lay phan van ban tu output CLI/bridge (JSON, JSONL hoac text thuong).

    Quy uoc:
      * JSON co field van ban ("response"/"text"/...) -> tra field do;
      * JSON la QUYET DINH (co "action"/"verdict") -> tra nguyen chuoi JSON;
      * JSONL (copilot --output-format json: moi dong 1 JSON) -> lay dong CUOI
        co field van ban / quyet dinh;
      * JSON khac (vi du {} rong) -> "" (provider se coi la loi).
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    if "\n" in s:                      # JSONL / log lan van ban: quet dong bat dau bang {
        jsonish = [l.strip() for l in s.splitlines() if l.strip().startswith("{")]
        if jsonish:
            for line in reversed(jsonish):
                t = _extract_text(line)
                if t:
                    return t
            return ""                  # co JSON nhung khong co van ban -> coi nhu rong
        return s                       # van ban nhieu dong thuan -> giu nguyen
    if s.startswith("{"):
        try:
            js = json.loads(s)
        except Exception:  # noqa: BLE001
            return s
        for k in ("response", "text", "content", "message", "output", "result",
                  "data"):
            v = js.get(k) if isinstance(js, dict) else None
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, dict):
                for k2 in ("text", "content"):
                    if isinstance(v.get(k2), str) and v[k2].strip():
                        return v[k2].strip()
        if isinstance(js, dict) and ("action" in js or "verdict" in js
                                     or "proposals" in js or "proposal" in js):
            return s          # JSON quyet dinh HOAC JSON de xuat (Phase 3)
        return ""
    return s


def _resolve_exe(name: str) -> str:
    """Tim duong dan THAT cua executable (vd `node`).

    Vi sao: supervisor spawn turbo bang pythonw -> tien trinh con KHONG co PATH day
    du (khong thay `C:\\Program Files\\nodejs`) => `node` bao WinError 2, agent luon
    NO_OPINION moi vong. Thu tu: duong dan da cho -> PATH -> vi tri chuan Windows.
    """
    p = str(name or "").strip()
    if not p:
        return p
    if os.sep in p or (os.altsep and os.altsep in p):
        return p                                  # da la duong dan (tuong doi/tuyet doi)
    found = shutil.which(p)
    if found:
        return found
    pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
    appdata = os.environ.get("APPDATA") or ""
    for cand in (os.path.join(pf, "nodejs", p + ".exe"),
                 os.path.join(appdata, "npm", p + ".cmd"),
                 os.path.join(appdata, "npm", p)):
        if cand and os.path.exists(cand):
            return cand
    return p


def _split_cmd(s: str) -> list:
    """Tach chuoi lenh thanh argv, TON TRONG nhay kep (duong dan Windows co space).

    Vi sao can: `AGENT_COPILOT_BIN=node C:\\...\\npm-loader.js` chay duoc khi co
    PATH day du, nhung tien trinh pythonw (do supervisor spawn) khong co `node`
    trong PATH -> loi `[WinError 2] The system cannot find the file specified`
    (agent luon NO_OPINION). Dat duong dan TUYET DOI thi lai co khoang trang
    ("C:\\Program Files\\nodejs\\node.exe") -> phai co nhay kep, va str.split()
    se cat sai. Ham nay cat dung ca hai truong hop.
    """
    out: list = []
    cur = ""
    q = False
    for ch in str(s or ""):
        if ch == '"':
            q = not q
            continue
        if ch == " " and not q:
            if cur:
                out.append(cur)
                cur = ""
            continue
        cur += ch
    if cur:
        out.append(cur)
    return out


#: (06/11, B-040) Goi npm => wrapper `.cmd`. Tren Windows, `copilot.cmd`/`qwen.cmd`
#: chuyen tiep tham so qua **cmd.exe**, ma cmd.exe PHA dau nhay kep trong prompt ⇒
#: chuoi JSON `{"action":"VETO"}` bien thanh lenh shell:
#:   do that 06/11: `copilot -p '...{"action":"VETO"}...'` ->
#:   `rc=255: 'VETO' is not recognized as an internal or external command`
#: ⇒ MOI cuoc goi that bai ⇒ 5 loi lien tiep ⇒ cau dao TAT provider `copilot`
#: ⇒ hoi dong mat 1 giong (va nguoi van hanh tuong "Copilot het quota").
#: Goi thang `node <npm-loader.js>` thi argv duoc truyen NGUYEN VEN (khong qua cmd.exe).
NPM_LOADERS = {
    "copilot": ("@github/copilot",),
    "qwen": ("@qwen-code/qwen-code", "@qwen-code/qwen-code-core"),
}


def _npm_loader_cmd(cmd: list) -> list:
    """Doi wrapper `.cmd`/`.bat` cua npm thanh `[node, <npm-loader.js>]` (argv nguyen ven).

    Chi doi khi TIM THAY `node_modules/<pkg>/npm-loader.js` that; khong thay -> tra
    nguyen `cmd` (khong lam hong cach cai khac / OS khac). Ham THUAN TUY (chi doc file).
    """
    if not cmd:
        return cmd
    head = str(cmd[0])
    low = head.lower()
    if not (low.endswith(".cmd") or low.endswith(".bat")):
        return cmd
    stem = os.path.splitext(os.path.basename(head))[0].lower()
    pkgs = NPM_LOADERS.get(stem)
    if not pkgs:
        return cmd
    base = os.path.dirname(head)
    for up in (base, os.path.dirname(base)):
        if not up:
            continue
        for pkg in pkgs:
            loader = os.path.join(up, "node_modules", *pkg.split("/"), "npm-loader.js")
            if os.path.isfile(loader):
                node = _resolve_exe("node") or "node"
                return [node, loader] + list(cmd[1:])
    return cmd


class CopilotCliProvider:
    """GitHub Copilot CLI (chinh thuc) o che do PROGRAMMATIC: `copilot -p <prompt>`.

    Uu diem: dung subscription Copilot (Pro/Business...) — khong can API key rieng,
    khong can SDK openai/anthropic. Nhuoc diem: ton "AI credits" cua goi, va day la
    CLI agentic nen phai chan tool + timeout chat.

    Bao mat: cwd = thu muc tam (khong quet repo), stdin dong, timeout cung.
    """

    name = "copilot_cli"

    def __init__(self, model: str = "", bin_path: str = "copilot",
                 args: list | None = None, runner=None, cwd: str | None = None,
                 env: dict | None = None):
        self.model = model or ""
        # bin_path co the gom NHIEU token: "node C:\\...\\npm-loader.js" hoac
        # duong dan tuyet doi co khoang trang: "\"C:\\Program Files\\nodejs\\node.exe\" C:\\..".
        # Vi sao can: tren Windows, `copilot.cmd` (wrapper cua npm) chuyen tiep
        # tham so qua cmd.exe -> DAU NGOAC KEP trong prompt JSON bi pha; goi thang
        # `node npm-loader.js` thi argv duoc truyen nguyen ven.
        self._base = _split_cmd(bin_path) or ["copilot"]
        self._base[0] = _resolve_exe(self._base[0])
        # (06/11, B-040) `.cmd` cua npm pha dau nhay trong prompt -> goi thang loader
        self._base = _npm_loader_cmd(self._base)
        self.bin = self._base[0]
        self.args = list(args or ["-p", "{prompt}"])
        self._runner = runner or _subprocess_runner
        self.cwd = cwd
        self.env = env

    def _build_cmd(self, prompt: str) -> list:
        """Thay {prompt}/{model} bang replace (khong dung format -> tranh vo JSON {})."""
        out: list = []
        has_model_flag = False
        for a in self.args:
            a = str(a)
            if "{prompt}" in a:
                out.append(a.replace("{prompt}", prompt))
            elif "{model}" in a:
                out.append(a.replace("{model}", self.model))
                has_model_flag = True
            else:
                if a in ("--model", "-m"):
                    has_model_flag = True
                out.append(a)
        if self.model and not has_model_flag:
            out += ["--model", self.model]
        return list(self._base) + out

    def complete(self, system: str, user: str, *, timeout: float = 20.0) -> dict:
        prompt = f"{system}\n\n{user}"
        cmd = self._build_cmd(prompt)
        rc, out, err = self._runner(cmd, timeout, cwd=self.cwd, env=self.env)
        blob = f"{out}\n{err}"
        if any(m in blob for m in _SHIM_MARKS):
            raise RuntimeError(f"Copilot CLI chua duoc cai that (chi co shim): {CLI_HINT}")
        if rc != 0 and not str(out).strip():
            raise RuntimeError(f"copilot CLI rc={rc}: {str(err).strip()[:200]}")
        text = _extract_text(out)
        if not text:
            raise RuntimeError(f"copilot CLI khong tra van ban (rc={rc}): "
                               f"{str(err).strip()[:160]}")
        return {"text": text, "tokens_in": approx_tokens(prompt),
                "tokens_out": approx_tokens(text)}


class QwenCliProvider:
    """Qwen Code (QwenLM/qwen-code) o che do HEADLESS: `qwen -p <prompt>`.

    API key rieng, dung model Qwen hoac moi provider OpenAI-compatible da cau hinh
    trong qwen-code (auth o ~/.qwen/.env + `--auth-type`). Giong CopilotCliProvider:
    shell-out + timeout + cwd tam (khong quet repo) + stdin dong.
    """

    name = "qwen_cli"

    def __init__(self, model: str = "", bin_path: str = "qwen",
                 args: list | None = None, runner=None, cwd: str | None = None,
                 env: dict | None = None):
        # Strip tien to 'qwen/' (chi dung cho dinh tuyen council) truoc khi dua vao CLI.
        if str(model or "").startswith(QWEN_PREFIX):
            model = str(model)[len(QWEN_PREFIX):]
        self.model = model or ""
        self._base = _split_cmd(bin_path) or ["qwen"]
        self._base[0] = _resolve_exe(self._base[0])
        # (06/11, B-040) cung lop loi wrapper `.cmd` nhu CopilotCliProvider
        self._base = _npm_loader_cmd(self._base)
        self.bin = self._base[0]
        self.args = list(args or ["-p", "{prompt}"])
        self._runner = runner or _subprocess_runner
        self.cwd = cwd
        self.env = env

    def _build_cmd(self, prompt: str) -> list:
        out: list = []
        has_model_flag = False
        for a in self.args:
            a = str(a)
            if "{prompt}" in a:
                out.append(a.replace("{prompt}", prompt))
            elif "{model}" in a:
                out.append(a.replace("{model}", self.model))
                has_model_flag = True
            else:
                if a in ("--model", "-m"):
                    has_model_flag = True
                out.append(a)
        if self.model and not has_model_flag:
            out += ["--model", self.model]
        return list(self._base) + out

    def complete(self, system: str, user: str, *, timeout: float = 20.0) -> dict:
        prompt = f"{system}\n\n{user}"
        cmd = self._build_cmd(prompt)
        rc, out, err = self._runner(cmd, timeout, cwd=self.cwd, env=self.env)
        if rc != 0 and not str(out).strip():
            raise RuntimeError(f"qwen CLI rc={rc}: {str(err).strip()[:200]}")
        text = _extract_text(out)
        if not text:
            raise RuntimeError(f"qwen CLI khong tra van ban (rc={rc}): "
                               f"{str(err).strip()[:160]}")
        return {"text": text, "tokens_in": approx_tokens(prompt),
                "tokens_out": approx_tokens(text)}


class MuseCliProvider:
    """Muse Code (Meta) o che do HEADLESS: `muse exec "<prompt>"`.

    (08/10) Cach dung APP Muse trong hoi dong: Muse Code la coding agent cua Meta
    (dev.meta.ai/docs/muse-code), cung 1 binary chay interactive HOAC headless.
    Can 1 lan xac thuc: `muse login` (browser) HOAC dat META_API_KEY (API key Meta).
    Truoc khi co credential -> fail-open NO_OPINION (bot van chay binh thuong).

    An toan: `--disable-approval` (giu sandbox) + `--max-model-steps 2` de CLI
    khong chay tool/lap vo han trong phien vote.
    """

    name = "muse_cli"

    def __init__(self, model: str = "", bin_path: str = "muse",
                 args: list | None = None, runner=None, cwd: str | None = None,
                 env: dict | None = None):
        if str(model or "").startswith(MUSE_CLI_PREFIX):
            model = str(model)[len(MUSE_CLI_PREFIX):]
        self.model = model or ""
        self._base = _split_cmd(bin_path) or ["muse"]
        self._base[0] = _resolve_exe(self._base[0])
        self.bin = self._base[0]
        self.args = list(args or ["exec", "{prompt}"])
        self._runner = runner or _subprocess_runner
        self.cwd = cwd
        self.env = env

    def _build_cmd(self, prompt: str) -> list:
        out: list = []
        has_model_flag = False
        for a in self.args:
            a = str(a)
            if "{prompt}" in a:
                out.append(a.replace("{prompt}", prompt))
            elif "{model}" in a:
                out.append(a.replace("{model}", self.model))
                has_model_flag = True
            else:
                if a in ("--model", "-m"):
                    has_model_flag = True
                out.append(a)
        if self.model and not has_model_flag:
            out += ["--model", self.model]
        return list(self._base) + out

    def complete(self, system: str, user: str, *, timeout: float = 60.0) -> dict:
        prompt = f"{system}\n\n{user}"
        cmd = self._build_cmd(prompt)
        rc, out, err = self._runner(cmd, timeout, cwd=self.cwd, env=self.env)
        blob = f"{out}\n{err}"
        if "missing meta credentials" in blob.lower() or "run `muse login`" in blob:
            raise RuntimeError("muse CLI chua dang nhap: chay `muse login` 1 lan "
                               "hoac dat META_API_KEY")
        if rc != 0 and not str(out).strip():
            raise RuntimeError(f"muse CLI rc={rc}: {str(err).strip()[:200]}")
        text = _extract_text(out)
        if not text:
            raise RuntimeError(f"muse CLI khong tra van ban (rc={rc}): "
                               f"{str(err).strip()[:160]}")
        return {"text": text, "tokens_in": approx_tokens(prompt),
                "tokens_out": approx_tokens(text)}


class VscodeLmProvider:
    """Cau noi toi VS Code Language Model API (`vscode.lm`) qua bridge localhost.

    Extension `vscode_lm_bridge/` (kem repo) chay trong VS Code va goi
    `vscode.lm.selectChatModels()` -> dung subscription Copilot cua ban. Python chi
    POST JSON toi 127.0.0.1 => khong can SDK, khong can API key.

    Luu y (tai lieu VS Code): API nay co rate-limit, VS Code hien thi ro extension
    nao dung model nao, va khong nen dung cho integration test.
    """

    name = "vscode_lm"

    def __init__(self, url: str = "http://127.0.0.1:8765/complete", token: str = "",
                 model: str = "", http_fn=None):
        self.url = url
        self.token = token
        self.model = model or ""
        self._http = http_fn or self._requests_post

    @staticmethod
    def _requests_post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
        import requests
        r = requests.post(url, json=payload, headers=headers, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def complete(self, system: str, user: str, *, timeout: float = 8.0) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        js = self._http(self.url, {"system": system, "prompt": user,
                                   "model": self.model}, headers, timeout)
        text = _extract_text(json.dumps(js, ensure_ascii=False)
                             if isinstance(js, dict) else str(js))
        if not text:
            raise RuntimeError("bridge vscode_lm tra rong")
        return {"text": text, "tokens_in": approx_tokens(system + user),
                "tokens_out": approx_tokens(text)}


LOCAL_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["ALLOW", "VETO", "NO_OPINION"]},
        "confidence": {"type": "number"},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "risk_flags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["action", "confidence"],
}


def json_body(base: dict, mode: str) -> dict:
    """Them rang buoc JSON vao body theo `mode` (THUAN TUY -> test duoc).

    mode: 'schema' (chat nhat, json_schema) | 'object' (json_object) | 'off'.

    (15/10) Vi sao: model local 3B do duoc `parse=ok` nhung `raw_text` la **vi du JSON
    lap lai** (no dang "day" dinh dang chu khong phan tich lenh) => phieu rong thong tin
    va `value_r` am. Rang buoc GIAI MA la cach di truc tiep nhat — `outlines`,
    `llamafile` (GBNF), `JustVugg/colibri` (c/grammar.h) deu lam dung viec nay.
    """
    b = dict(base)
    if str(mode) == "schema":
        b["response_format"] = {"type": "json_schema",
                                "json_schema": {"name": "decision", "strict": True,
                                                "schema": LOCAL_JSON_SCHEMA}}
    elif str(mode) == "object":
        b["response_format"] = {"type": "json_object"}
    return b


class OpenAICompatProvider:
    """Endpoint 'OpenAI-compatible' bat ky (Azure/OpenRouter/Ollama/vLLM...).

    Dung khi muon BYOK (base_url + key + model tu env). Khong lien quan Copilot.
    """

    name = "openai_compatible"

    def __init__(self, model: str = "", api_key: str = "", base_url: str = "",
                 json_mode: bool = False, max_tokens: int = 160,
                 extra_body: dict | None = None):
        self.model = model or os.getenv("AGENT_COMPAT_MODEL", "")
        self.api_key = (api_key or os.getenv("AGENT_COMPAT_API_KEY")
                        or os.getenv("OPENAI_API_KEY", ""))
        self.base_url = (base_url or os.getenv("AGENT_COMPAT_BASE_URL")
                         or os.getenv("OPENAI_BASE_URL", ""))
        # (15/10) Chi bat cho model LOCAL (llamafile): ep JSON theo schema de model 3B
        # khong con "lap lai vi du dinh dang" thay vi tra loi.
        self.json_mode = bool(json_mode)
        self.json_mode_used = "off"          # de chan doan: che do nao chay duoc
        self.max_tokens = max(1, _i(max_tokens, 160))
        self.extra_body = dict(extra_body or {})

    def complete(self, system: str, user: str, *, timeout: float = 8.0) -> dict:
        if not self.base_url:
            raise RuntimeError("thieu AGENT_COMPAT_BASE_URL")
        if not self.model:
            raise RuntimeError("thieu AGENT_COMPAT_MODEL")
        import requests
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        base = {"model": self.model, "temperature": 0.0, "max_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        base.update(self.extra_body)
        url = self.base_url.rstrip("/") + "/chat/completions"
        # (15/10) Thu tu GIAM DAN do chat: json_schema -> json_object -> khong rang buoc.
        # Server cu/khac khong hieu `response_format` se tra 400 -> tu ha cap thay vi
        # lam hoi dong mat phieu. Loi KHAC 400/404/422 = loi that -> nem ra ngay.
        modes = ["schema", "object", "off"] if self.json_mode else ["off"]
        r = None
        for mode in modes:
            _assert_io_unlocked("openai_compat.complete")
            r = requests.post(url, headers=headers, json=json_body(base, mode),
                              timeout=timeout)
            # `getattr`: mot so doi tuong gia lap (test/Proxy) chi co raise_for_status/json.
            code = int(getattr(r, "status_code", 200) or 200)
            if code < 400:
                self.json_mode_used = mode
                break
            if code not in (400, 404, 422):
                _raise_http(r)
        _raise_http(r)
        js = r.json()
        usage = js.get("usage") or {}
        txt = str((js.get("choices") or [{}])[0].get("message", {}).get("content") or "")
        return {"text": txt.strip(),
                "tokens_in": _i(usage.get("prompt_tokens"), approx_tokens(system + user)),
                "tokens_out": _i(usage.get("completion_tokens"), 60)}


class QwenCloudProvider(OpenAICompatProvider):
    """QwenCloud route with separate auth, reasoning settings and breaker identity."""

    name = "qwencloud"

    def __init__(self, model: str, api_key: str, base_url: str,
                 max_tokens: int = 512, reasoning_effort: str = "medium"):
        super().__init__(model=model, api_key=api_key, base_url=base_url,
                         json_mode=True, max_tokens=max_tokens,
                         extra_body={"reasoning": {"effort": reasoning_effort}})


GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_PREFIX = "gemini/"


def _resolve_gemini_bearer(api_key: str = "", *, use_adc: bool = False) -> str:
    """Resolve Gemini bearer token: explicit key -> GEMINI_API_KEY/GOOGLE_API_KEY -> optional ADC."""
    key = (str(api_key or "").strip()
           or os.getenv("GEMINI_API_KEY", "").strip()
           or os.getenv("GOOGLE_API_KEY", "").strip())
    if key:
        return key
    if not use_adc:
        return ""
    tok = os.getenv("CLOUDSDK_AUTH_ACCESS_TOKEN", "").strip()
    if tok:
        return tok
    try:  # pragma: no cover - optional google-auth dependency for Vertex AI ADC
        import google.auth  # type: ignore
        from google.auth.transport.requests import Request  # type: ignore
        creds, _proj = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not getattr(creds, "valid", False):
            creds.refresh(Request())
        return str(getattr(creds, "token", "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


class GeminiApiProvider(OpenAICompatProvider):
    """Google Gemini OpenAI-compatible route (AI Studio or Vertex AI ADC)."""

    name = "gemini"

    def __init__(self, model: str = "", api_key: str = "",
                 base_url: str = GEMINI_OPENAI_BASE_URL,
                 max_tokens: int = 1024, reasoning_effort: str = "low",
                 use_adc: bool = False):
        clean_model = (str(model or "")[len(GEMINI_PREFIX):]
                       if str(model or "").startswith(GEMINI_PREFIX)
                       else str(model or "")).strip()
        self.use_adc = bool(use_adc)
        eff = str(reasoning_effort or "").strip().lower()
        extra = ({"reasoning_effort": eff}
                 if eff and eff not in ("off", "none", "0", "false")
                 else {})
        super().__init__(model=clean_model,
                         api_key=_resolve_gemini_bearer(api_key, use_adc=self.use_adc),
                         base_url=(str(base_url or "").strip() or GEMINI_OPENAI_BASE_URL),
                         json_mode=True,
                         max_tokens=max_tokens,
                         extra_body=extra)

    def complete(self, system: str, user: str, *, timeout: float = 45.0) -> dict:
        if not self.api_key and self.use_adc:
            self.api_key = _resolve_gemini_bearer("", use_adc=True)
        if not self.api_key:
            raise RuntimeError("thieu GEMINI_API_KEY (hoac GOOGLE_API_KEY / ADC)")
        try:
            return super().complete(system, user, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            resp = getattr(e, "response", None)
            code = int(getattr(resp, "status_code", 0) or 0)
            msg = str(e).lower()
            if (code == 400 and "reasoning_effort" in self.extra_body
                    and ("reasoning_effort" in msg or "thinking" in msg)):
                prev = dict(self.extra_body)
                self.extra_body = {k: v for k, v in prev.items() if k != "reasoning_effort"}
                try:
                    return super().complete(system, user, timeout=timeout)
                finally:
                    self.extra_body = prev
            raise




MUSE_ENDPOINT = "https://api.meta.ai/v1/chat/completions"
MUSE_PREFIX = "muse/"
QWEN_PREFIX = "qwen/"
QWENCLOUD_PREFIX = "qwencloud/"
MUSE_CLI_PREFIX = "muse-cli/"
LOCAL_PREFIX = "local/"
ANTIGRAVITY_PREFIX = "antigravity/"


class AntigravityCliProvider:
    """Antigravity CLI, prompt đơn trong sandbox và project tạm."""

    name = "antigravity_cli"

    def __init__(self, model: str = "", bin_path: str = "agy", runner=None,
                 cwd: str | None = None, env: dict | None = None):
        self.model = (str(model)[len(ANTIGRAVITY_PREFIX):]
                      if str(model or "").startswith(ANTIGRAVITY_PREFIX)
                      else str(model or ""))
        self._base = _split_cmd(bin_path) or ["agy"]
        self._base[0] = _resolve_exe(self._base[0])
        self._runner = runner or _subprocess_runner
        self.cwd = cwd or os.getenv("TEMP") or os.getenv("TMP") or None
        self.env = env

    def complete(self, system: str, user: str, *, timeout: float = 30.0) -> dict:
        prompt = f"{system}\n\n{user}"
        cmd = self._base + ["--print", prompt, "--model", self.model,
                            "--output-format", "json", "--print-timeout",
                            f"{max(1, int(timeout))}s", "--sandbox", "--mode", "plan"]
        rc, out, err = self._runner(cmd, timeout, cwd=self.cwd, env=self.env)
        if rc != 0 and not str(out).strip():
            raise RuntimeError(f"antigravity CLI rc={rc}: {str(err).strip()[:200]}")
        text = _extract_text(out)
        if not text:
            raise RuntimeError(f"antigravity CLI khong tra van ban (rc={rc}): "
                               f"{str(err).strip()[:160]}")
        return {"text": text, "tokens_in": approx_tokens(prompt),
                "tokens_out": approx_tokens(text)}


class MuseProvider:
    """Model `muse/...` qua Meta Model API (MUSE_API_KEY), OpenAI-compatible.

    Lay key tai https://dev.meta.ai -> API Keys. Dinh dang giong OpenAI:
    POST /chat/completions voi Bearer token.
    """

    name = "muse"

    def __init__(self, model: str = "", api_key: str = "", url: str = MUSE_ENDPOINT):
        # (08/10) Strip tien to 'muse/' (chi dung cho dinh tuyen council): API Meta
        # nhan ten model THUONG (muse-spark-1.3), khong co tien to.
        if str(model or "").startswith(MUSE_PREFIX):
            model = str(model)[len(MUSE_PREFIX):]
        self.model = model
        self.api_key = (api_key or os.getenv("MUSE_API_KEY", "")).strip()
        self.url = url

    def complete(self, system: str, user: str, *, timeout: float = 8.0) -> dict:
        if not self.api_key:
            raise RuntimeError("thieu MUSE_API_KEY")
        import requests
        r = requests.post(self.url, timeout=timeout,
                          headers={"Authorization": "Bearer " + self.api_key,
                                   "Content-Type": "application/json"},
                          json={"model": self.model, "temperature": 0.0,
                                "max_tokens": 160,
                                "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": user}]})
        r.raise_for_status()
        js = r.json()
        usage = js.get("usage") or {}
        txt = str((js.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
        return {"text": txt,
                "tokens_in": _i(usage.get("prompt_tokens"), approx_tokens(system + user)),
                "tokens_out": _i(usage.get("completion_tokens"), approx_tokens(txt))}


_PROVIDERS = {"stub": StubProvider, "openai": OpenAIProvider,
              "muse": MuseProvider, "muse_cli": MuseCliProvider,
              "qwen_cli": QwenCliProvider, "gemini": GeminiApiProvider,
              "anthropic": AnthropicProvider, "copilot_cli": CopilotCliProvider,
              "vscode_lm": VscodeLmProvider, "openai_compatible": OpenAICompatProvider}


def build_provider(cfg=None, log=None):
    """Tao provider theo `cfg.agent_provider`. Loi/thieu key -> stub (fail-open).

    'copilot_cli' va 'vscode_lm' KHONG can API key (dung subscription Copilot);
    chung chi can CLI da cai / bridge dang chay — neu khong, loi duoc bat o
    `vote()` va tra NO_OPINION (bot van chay binh thuong).
    """
    name = str(getattr(cfg, "agent_provider", "stub") or "stub").lower()
    model = str(getattr(cfg, "agent_model", "") or "")
    if name == "gemini":
        try:
            p = GeminiApiProvider(
                model=model or "gemini-2.5-flash",
                api_key=str(getattr(cfg, "agent_gemini_api_key", "") or ""),
                base_url=str(getattr(cfg, "agent_gemini_base_url",
                                     GEMINI_OPENAI_BASE_URL) or GEMINI_OPENAI_BASE_URL),
                max_tokens=_i(getattr(cfg, "agent_gemini_max_tokens", 1024), 1024),
                reasoning_effort=str(getattr(cfg, "agent_gemini_reasoning_effort", "low") or "low"),
                use_adc=bool(getattr(cfg, "agent_gemini_use_adc", False)))
            if not p.api_key:
                if log:
                    log.warning("agents: gemini thieu GEMINI_API_KEY/GOOGLE_API_KEY/ADC -> stub")
                return StubProvider()
            return p
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: gemini loi (%s) -> stub", e)
            return StubProvider()
    if name == "antigravity":
        try:
            return AntigravityCliProvider(
                model=model,
                bin_path=str(getattr(cfg, "agent_antigravity_bin", "agy") or "agy"))
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: antigravity loi (%s) -> stub", e)
            return StubProvider()
    if name in ("copilot_cli", "vscode_lm", "qwen_cli", "muse_cli"):
        try:
            if name == "copilot_cli":
                args = _split_cmd(getattr(cfg, "agent_copilot_args", "")) or None
                return CopilotCliProvider(
                    model=model, bin_path=str(getattr(cfg, "agent_copilot_bin",
                                                      "copilot") or "copilot"),
                    args=args)
            if name == "qwen_cli":
                args = _split_cmd(getattr(cfg, "agent_qwen_args", "")) or None
                return QwenCliProvider(
                    model=model, bin_path=str(getattr(cfg, "agent_qwen_bin",
                                                      "qwen") or "qwen"),
                    args=args)
            if name == "muse_cli":
                args = _split_cmd(getattr(cfg, "agent_muse_cli_args", "")) or None
                return MuseCliProvider(
                    model=model, bin_path=str(getattr(cfg, "agent_muse_cli_bin",
                                                      "muse") or "muse"),
                    args=args)
            return VscodeLmProvider(
                url=str(getattr(cfg, "agent_vscode_lm_url",
                                "http://127.0.0.1:8765/complete")),
                token=str(getattr(cfg, "agent_vscode_lm_token", "") or ""),
                model=model)
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: khong tao duoc provider %s (%s) -> stub", name, e)
            return StubProvider()
    if name == "openai_compatible":
        try:
            p = OpenAICompatProvider(model=model)
            if not p.base_url or not p.model:
                if log:
                    log.warning("agents: openai_compatible thieu base_url/model -> stub")
                return StubProvider()
            return p
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: openai_compatible loi (%s) -> stub", e)
            return StubProvider()
    if name == "muse":
        try:
            p = MuseProvider(model=model or "muse-spark-1.3")
            if not p.api_key:
                if log:
                    log.warning("agents: muse thieu MUSE_API_KEY -> stub")
                return StubProvider()
            return p
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: muse loi (%s) -> stub", e)
            return StubProvider()
    cls = _PROVIDERS.get(name)
    if cls is None or cls is StubProvider:
        return StubProvider(model=model or "stub-rules")
    try:
        default_model = "gpt-4o-mini" if name == "openai" else "claude-3-5-haiku"
        p = cls(model=model or default_model)
        if not getattr(p, "api_key", ""):
            if log:
                log.warning("agents: %s thieu API key -> dung stub offline", name)
            return StubProvider()
        return p
    except Exception as e:  # noqa: BLE001
        if log:
            log.warning("agents: khong tao duoc provider %s (%s) -> stub", name, e)
        return StubProvider()

import contextlib
import hermes_guards as HG

_IO_LOCK_GUARD = HG.IoLockGuard()
_STUCK_GATE = HG.StuckCallGate()
DEFAULT_MAX_LOOPS = 6

_REDACT_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{6,}", re.IGNORECASE)
_REDACT_QS_RE = re.compile(r"([?&](?:api_key|token|key|secret)=)[^&\s]+", re.IGNORECASE)
_REDACT_BOT_RE = re.compile(r"/bot[0-9]+:[A-Za-z0-9_\-]+")
_REDACT_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
_REDACT_AIZA_RE = re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b")
_REDACT_YA29_RE = re.compile(r"\bya29\.[0-9A-Za-z_\-.]{16,}\b")


def _redact_secrets(text: str) -> str:
    """Xoa Bearer token, ?api_key=, /bot<token>, sk-..., AIza..., ya29.... khoi thong bao loi (`SC-08`)."""
    s = str(text or "")
    s = _REDACT_BOT_RE.sub("/bot<token>", s)
    s = _REDACT_QS_RE.sub(r"\1<redacted>", s)
    s = _REDACT_BEARER_RE.sub(r"\1<redacted>", s)
    s = _REDACT_SK_RE.sub("sk-<redacted>", s)
    s = _REDACT_AIZA_RE.sub("AIza<redacted>", s)
    s = _REDACT_YA29_RE.sub("ya29.<redacted>", s)
    return s


def _assert_io_unlocked(op_name: str = "network_io") -> None:
    _IO_LOCK_GUARD.assert_no_lock_held(op_name)


@contextlib.contextmanager
def _hold_state_lock():
    with _STATE_LOCK:
        with _IO_LOCK_GUARD.hold("_STATE_LOCK"):
            yield


def _clean_reasons(reasons) -> list:
    """Chuan hoa `reasons` va loc `<memory-context>` neu model echo ra (`H-02`)."""
    raw_list = [reasons] if isinstance(reasons, str) else list(reasons or [])
    out = []
    for x in raw_list[:5]:
        s = str(x)
        try:
            import prompt_guard as _PG
            s = _PG.strip_memory_fence(s)
        except Exception:  # noqa: BLE001
            pass
        out.append(s[:160])
    return out


def is_one_shot_request(messages: list | None = None, *, multi_round: bool = False) -> bool:
    """True neu cuoc goi la one-shot don le (khong bat cache-write header dat 1.25x-2x, `H-01`)."""
    if multi_round:
        return False
    return len(list(messages or [])) <= 2


def build_prompt_cache_plan(role: str, *, multi_round: bool = False,
                            messages: list | None = None) -> dict:
    """Ke hoach cache prompt 3 tang: bat cache prefix chi khi goi da vong (`H-01`)."""
    one_shot = is_one_shot_request(messages, multi_round=multi_round)
    return {
        "role": str(role or "critic"),
        "one_shot": one_shot,
        "cache_system": not one_shot,
    }


# ---- Ngan sach / circuit breaker ----------------------------------------------

class AgentBudget:
    """Tran cuoc goi + chi phi theo ngay (UTC), circuit breaker khi loi lien tiep.

    State luu file (mac dinh logs/agent_state.json) de cuoc goi va chi phi KHONG
    bi reset khi supervisor spawn lai (giong kill-switch cua risk.py).
    """

    def __init__(self, path: str = STATE_PATH, daily_calls: int = 200,
                 daily_budget_usd: float = 1.0, max_errors: int = 5,
                 now_fn=time.time):
        self.path = str(path)
        self.daily_calls = max(1, int(daily_calls))
        self.daily_budget_usd = max(0.0, float(daily_budget_usd))
        self.max_errors = max(1, int(max_errors))
        self._now = now_fn
        # (09/12, B-083) True khi `save()` that bai: RAM moi hon dia, lan `_sync()` sau
        # phai HOP NHAT chu khong ghi de — neu khong se mat dem loi vua tang.
        self._dirty = False
        self.state = self._load()
        self._roll()

    # -- state
    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            self._dirty = False
        except Exception:  # noqa: BLE001
            self._dirty = True

    def day(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self._now()))

    def _roll(self) -> None:
        """Sang ngay moi -> reset calls/cost/errors/disabled/hold (KHONG reset khi cung ngay)."""
        with _hold_state_lock():
            if str(self.state.get("day")) != self.day():
                self.state = {"day": self.day(), "calls": 0, "cost_usd": 0.0,
                              "errors": 0, "disabled": "", "last_ts": 0.0}
                self.save()

    def _sync(self) -> None:
        """(09/12, B-083) Nap lai state TU FILE (duoi khoa chung) truoc khi dung/mutate."""
        with _hold_state_lock():
            fresh = self._load()
            if fresh:
                if not self._dirty:
                    self.state = fresh
                else:
                    r_day = str(self.state.get("day") or "")
                    d_day = str(fresh.get("day") or "")
                    if r_day and d_day and r_day != d_day:
                        if r_day < d_day:
                            self.state = dict(fresh)
                            self._dirty = False
                    else:
                        self.state = self._merge(fresh)
            self._roll()

    def _merge(self, disk: dict) -> dict:
        """Hop nhat RAM (moi hon, chua ghi xuong duoc) voi dia: dem lay MAX, dau tat UNION."""
        ram = self.state
        out = dict(disk)
        out["day"] = ram.get("day") or disk.get("day")
        for k in ("calls", "errors"):
            out[k] = max(_i(ram.get(k)), _i(disk.get(k)))
        out["cost_usd"] = max(_f(ram.get("cost_usd")), _f(disk.get("cost_usd")))
        out["last_ts"] = max(_f(ram.get("last_ts")), _f(disk.get("last_ts")))
        eb = dict(disk.get("errors_by") or {})
        for p, v in (ram.get("errors_by") or {}).items():
            eb[str(p)] = max(_i(v), _i(eb.get(str(p))))
        if eb:
            out["errors_by"] = eb
        db = dict(disk.get("disabled_by") or {})
        db.update(ram.get("disabled_by") or {})
        if db:
            out["disabled_by"] = db
        hub = dict(disk.get("hold_until_by") or {})
        for p, v in (ram.get("hold_until_by") or {}).items():
            hub[str(p)] = max(_f(v), _f(hub.get(str(p))))
        if hub:
            out["hold_until_by"] = hub
        hrb = dict(disk.get("hold_reason_by") or {})
        hrb.update(ram.get("hold_reason_by") or {})
        if hrb:
            out["hold_reason_by"] = hrb
        hpb = dict(disk.get("hold_probe_by") or {})
        hpb.update(ram.get("hold_probe_by") or {})
        if hpb:
            out["hold_probe_by"] = hpb
        ub = dict(disk.get("unreachable_by") or {})
        for p, v in (ram.get("unreachable_by") or {}).items():
            ub[str(p)] = max(_i(v), _i(ub.get(str(p))))
        if ub:
            out["unreachable_by"] = ub
        out["disabled"] = str(ram.get("disabled") or disk.get("disabled") or "")
        return out

    # -- queries
    def calls(self) -> int:
        self._roll()
        return _i(self.state.get("calls"))

    def cost(self) -> float:
        self._roll()
        return _f(self.state.get("cost_usd"))

    def disabled(self) -> str:
        self._roll()
        return str(self.state.get("disabled") or "")

    def provider_hold(self, provider: str) -> str:
        """Ly do provider dang bi HOLD theo cua so Retry-After/Auth/Billing (`SC-02`)."""
        self._roll()
        p = str(provider or "")
        until = _f((self.state.get("hold_until_by") or {}).get(p), 0.0)
        if until <= 0.0:
            return ""
        reason = str((self.state.get("hold_reason_by") or {}).get(p) or "quota/auth hold")
        now_t = float(self._now())
        if now_t < until:
            return f"{reason} (con {int(until - now_t)}s)"
        probe = dict((self.state.get("hold_probe_by") or {}).get(p) or {})
        if not probe.get("allow", True):
            return f"{reason} (can xu ly)"
        if probe.get("probed"):
            return f"{reason} (da dung 1 luot probe)"
        return ""

    def hold_provider(self, provider: str, *, reason: str = "", hold_until: float = 0.0,
                      hold_seconds: float = 0.0, allow_probe: bool = True) -> float:
        """Dat cua so HOLD cho 1 provider (`429` theo Retry-After+60s hoac `401/402` khoa ngay)."""
        p = str(provider or "")
        if not p:
            return 0.0
        with _hold_state_lock():
            self._sync()
            now_t = float(self._now())
            until = float(hold_until or 0.0)
            if until <= 0.0:
                until = now_t + max(60.0, float(hold_seconds or 0.0))
            hub = self.state.setdefault("hold_until_by", {})
            hub[p] = max(_f(hub.get(p), 0.0), until)
            self.state.setdefault("hold_reason_by", {})[p] = _redact_secrets(reason)[:120]
            self.state.setdefault("hold_probe_by", {})[p] = {
                "allow": bool(allow_probe), "probed": False}
            self.save()
            return hub[p]

    def can_spend(self, est_cost: float = 0.0, provider: str = "") -> tuple:
        """(ok, ly_do). ok=False thi KHONG goi provider."""
        self._sync()
        if self.disabled():                     # tat TOAN CUC (nguoi van hanh / loi noi bo)
            return False, f"agent dang TAT: {self.disabled()}"
        if provider:
            why = self.provider_disabled(provider)
            if why:
                return False, f"provider '{provider}' dang TAT: {why}"
            with _hold_state_lock():
                p = str(provider)
                until = _f((self.state.get("hold_until_by") or {}).get(p), 0.0)
                if until > 0.0:
                    now_t = float(self._now())
                    reason = str((self.state.get("hold_reason_by") or {}).get(p) or "hold")
                    if now_t < until:
                        return False, f"provider '{p}' dang HOLD ({int(until - now_t)}s): {reason}"
                    probe = self.state.setdefault("hold_probe_by", {}).setdefault(
                        p, {"allow": True, "probed": False})
                    if not probe.get("allow", True):
                        return False, f"provider '{p}' dang HOLD (can xu ly): {reason}"
                    if probe.get("probed"):
                        return False, f"provider '{p}' dang HOLD (da dung 1 luot probe): {reason}"
                    probe["probed"] = True
                    self.save()
        if self.calls() >= self.daily_calls:
            return False, f"het tran cuoc goi/ngay ({self.daily_calls})"
        if self.cost() + max(0.0, float(est_cost)) > self.daily_budget_usd:
            return False, (f"het ngan sach/ngay (${self.cost():.4f}/"
                           f"${self.daily_budget_usd:.2f})")
        return True, ""

    def provider_disabled(self, provider: str) -> str:
        """Ly do provider nay bi TAT (rong = dang dung duoc)."""
        self._roll()
        return str((self.state.get("disabled_by") or {}).get(str(provider)) or "")

    # -- mutations
    def note(self, *, cost: float = 0.0, ok: bool = True, reason: str = "",
             provider: str = "") -> None:
        """Ghi 1 cuoc goi. `provider` -> dem loi RIENG cho provider do."""
        with _hold_state_lock():
            self._sync()
            self.state["calls"] = self.calls() + 1
            self.state["cost_usd"] = round(self.cost() + max(0.0, float(cost)), 8)
            self.state["last_ts"] = self._now()
            clean_reason = _redact_secrets(reason)
            if ok:
                self.state["errors"] = 0
                if provider:
                    p = str(provider)
                    self.state.setdefault("errors_by", {})[p] = 0
                    (self.state.get("hold_until_by") or {}).pop(p, None)
                    (self.state.get("hold_reason_by") or {}).pop(p, None)
                    (self.state.get("hold_probe_by") or {}).pop(p, None)
                    (self.state.get("unreachable_by") or {}).pop(p, None)
            else:
                self.state["errors"] = _i(self.state.get("errors")) + 1
                if provider:
                    p = str(provider)
                    eb = self.state.setdefault("errors_by", {})
                    eb[p] = _i(eb.get(p)) + 1
                    if eb[p] >= self.max_errors:
                        self.state.setdefault("disabled_by", {})[p] = (
                            "loi lien tiep %d lan (%s)" % (eb[p], clean_reason))[:120]
                elif self.state["errors"] >= self.max_errors:
                    self.state["disabled"] = (
                        f"loi lien tiep {self.state['errors']} lan ({clean_reason})")[:120]
            self.save()

    def disable(self, reason: str) -> None:
        with _hold_state_lock():
            self._sync()
            self.state["disabled"] = _redact_secrets(reason)[:120]
            self.save()

    def enable(self) -> None:
        """Go cau dao: ca toan cuc LAN theo tung provider."""
        with _hold_state_lock():
            self._sync()
            self.state["disabled"] = ""
            self.state["errors"] = 0
            self.state.pop("disabled_by", None)
            self.state.pop("errors_by", None)
            self.state.pop("hold_until_by", None)
            self.state.pop("hold_reason_by", None)
            self.state.pop("hold_probe_by", None)
            self.state.pop("unreachable_by", None)
            self.save()

    def snapshot(self) -> dict:
        self._sync()
        return dict(self.state)


# ---- Prompt ----------------------------------------------------------------

_SYSTEM = {
    "macro": ("Ban la chuyen gia vi mo cho crypto futures. Doc du lieu tin tuc/chi so "
              "duoc cho va tra ve DUY NHAT 1 JSON: {\"action\":\"ALLOW|VETO|NO_OPINION\","
              "\"confidence\":0..1,\"reasons\":[..],\"risk_flags\":[..]}. "
              "Chi VETO khi co ly do vi mo ro rang (tin khan cap / chi so xau)."),
    "critic": ("Ban la nguoi phan bien setup giao dich. Voi du lieu nen/dong luong duoc "
               "cho, chi ra vi sao lenh nay CO THE THUA. Neu payload co 'peer' (y kien "
               "cua agent khac), hay noi RO ban DONG Y hay PHAN DOI va vi sao. "
               "Tra ve DUY NHAT 1 JSON: "
               "{\"action\":\"ALLOW|VETO|NO_OPINION\",\"confidence\":0..1,"
               "\"reasons\":[..],\"risk_flags\":[..]}. Khong bia so lieu."),
    "arbiter": ("Ban la CHU TOA hoi dong (macro + critic da cho y kien trong payload "
                "['council']). Nhiem vu: quyet dinh CUOI CUNG cho lenh nay, co tinh den "
                "ca hai y kien va muc do dong thuan. Uu tien bao toan von: neu co ly do "
                "rui ro ro rang thi VETO. Tra ve DUY NHAT 1 JSON: "
                "{\"action\":\"ALLOW|VETO|NO_OPINION\",\"confidence\":0..1,"
                "\"reasons\":[..],\"risk_flags\":[..]}. Khong bia so lieu."),
    "review": ("Ban rut kinh nghiem sau khi 1 lenh dong. Tra ve DUY NHAT 1 JSON: "
               "{\"action\":\"ALLOW|VETO|NO_OPINION\",\"confidence\":0..1,"
               "\"reasons\":[..],\"risk_flags\":[..]}; reasons la bai hoc cu the, "
               "hanh dong duoc (vi du 'setup A nen tranh khi RSI>70')."),
    "reflect": ("Ban la kiem toan vien hieu suat giao dich. Doc bang thong ke theo "
                "strategy va de xuat toi da 2 thay doi TRONG PHAM VI: chi duoc "
                "block_strategy / unblock_strategy / watch_strategy / none cho cac "
                "target A_TREND_PULLBACK, B_BREAKOUT_RETEST, C_LIQ_SWEEP_RECLAIM, "
                "D_RANGE_REVERSAL. TUYET DOI khong de xuat cham vao risk/size/SL/TP/"
                "leverage/kill-switch. Tra ve DUY NHAT 1 JSON: {\"proposals\":"
                "[{\"type\":\"...\",\"target\":\"...\",\"reason\":\"...\","
                "\"evidence\":{\"n\":..,\"avg_r\":..}}],\"confidence\":0..1,"
                "\"reasons\":[..]}. Neu khong du bang chung thi tra proposals rong."),
}


# (08/10) _SYSTEM_V2: nang cap prompt vai tro theo format PERSONA -> PROCESS ->
# DELIVERABLES -> EVIDENCE (hoc tu agency-agents/mattpocock/addyosmani agent-skills).
# GIU NGUYEN JSON schema cua _SYSTEM cu de parse_decision/StubProvider khong doi.
_SYSTEM_V2 = {
    "macro": (
        "NHAN DANG: Chuyen gia VI MO crypto futures - ghe MACRO cua hoi dong giao dich.\n"
        "QUY TRINH:\n"
        " 1) Doc tin tuc + chi so vi mo (news_score, urgent_bearish, regime) trong payload.\n"
        " 2) Ket luan che do thi truong: RISK-ON / RISK-OFF / NEUTRAL.\n"
        " 3) Ra quyet dinh theo che do do.\n"
        "SAN PHAM - TRA VE DUY NHAT 1 JSON (khong giai thich them):\n"
        ' {"action":"ALLOW|VETO|NO_OPINION","confidence":0..1,"reasons":["..."],'
        '"risk_flags":["..."]}\n'
        "BANG CHUNG: chi VETO khi co LY DO VI MO ro rang (tin khan cap / chi so xau / "
        "che do rui ro); moi risk_flag phai tuong ung 1 du lieu trong payload. "
        "Khong bia so lieu."
    ),
    "critic": (
        "NHAN DANG: Nguoi PHAN BIEN setup giao dich - ghe CRITIC cua hoi dong.\n"
        "QUY TRINH:\n"
        " 1) Doc du lieu nen/dong luong (rsi, atr_pct, ema_diff, vol_ratio, pattern...).\n"
        " 2) Tim 1-3 ly do lenh nay CO THE THUA (khong tim duoc -> ALLOW).\n"
        " 3) Neu payload co 'peer' (y kien agent khac): noi RO DONG Y hay PHAN DOI va vi sao.\n"
        "SAN PHAM - TRA VE DUY NHAT 1 JSON:\n"
        ' {"action":"ALLOW|VETO|NO_OPINION","confidence":0..1,"reasons":["..."],'
        '"risk_flags":["..."]}\n'
        "BANG CHUNG: moi VETO phai kem it nhat 1 risk_flag CU THE (vd RSI qua mua, EMA "
        "nguoc huong, thanh khoan yeu). Khong bia so lieu."
    ),
    "arbiter": (
        "NHAN DANG: CHU TOA hoi dong - quyet dinh CUOI CUNG cho lenh dang xet.\n"
        "QUY TRINH:\n"
        " 1) Doc y kien macro + critic trong payload['council'].\n"
        " 2) Danh gia muc do dong thuan; neu chia phieu thi trong tai theo bang chung.\n"
        " 3) Uu tien BAO TOAN VON: co ly do rui ro ro rang -> VETO.\n"
        "SAN PHAM - TRA VE DUY NHAT 1 JSON:\n"
        ' {"action":"ALLOW|VETO|NO_OPINION","confidence":0..1,"reasons":["..."],'
        '"risk_flags":["..."]}\n'
        "BANG CHUNG: ghi ro y kien nao (macro/critic) duoc uu tien va vi sao. "
        "Khong bia so lieu."
    ),
    "review": (
        "NHAN DANG: Chuyen gia RUT KINH NGHIEM sau khi 1 lenh dong.\n"
        "QUY TRINH: doc ket qua lenh (r_multiple, won, exit_reason, strategy) -> rut bai hoc.\n"
        "SAN PHAM - TRA VE DUY NHAT 1 JSON:\n"
        ' {"action":"ALLOW|VETO|NO_OPINION","confidence":0..1,"reasons":["..."],'
        '"risk_flags":["..."]}\n'
        "BANG CHUNG: reasons phai la bai hoc CU THE, hanh dong duoc "
        "(vi du 'setup A nen tranh khi RSI>70')."
    ),
    "reflect": (
        "NHAN DANG: Kiem toan vien HIEU SUAT giao dich - doc bang thong ke theo strategy.\n"
        "QUY TRINH: doc digest (n/wr/avg_r tung strategy) -> de xuat toi da 2 thay doi "
        "TRONG PHAM VI: block_strategy / unblock_strategy / watch_strategy / none cho cac "
        "target A_TREND_PULLBACK, B_BREAKOUT_RETEST, C_LIQ_SWEEP_RECLAIM, D_RANGE_REVERSAL.\n"
        "SAN PHAM - TRA VE DUY NHAT 1 JSON:\n"
        ' {"proposals":[{"type":"...","target":"...","reason":"...",'
        '"evidence":{"n":..,"avg_r":..}}],"confidence":0..1,"reasons":["..."]}\n'
        "BANG CHUNG: moi proposal phai co evidence n>=20 va avg_r am; khong du -> "
        "proposals rong. TUYET DOI khong de xuat cham vao risk/size/SL/TP/leverage/kill-switch."
    ),
}


_EPISTEMIC_RULE = (
    "\nEPISTEMIC (bat buoc): nhan dinh tu mau nho n<20 PHAI gan nhan [UNVERIFIED n<20] "
    "va ghi ro gioi han mau trong 'reasons'."
)


def _system_prompt(role: str) -> str:
    """Prompt vai tro 3 tang co dinh prefix (`_CALIB_SUFFIX` + schema bat bien) cho prefix cache (`H-01`, `H-03`)."""
    r = str(role)
    base = _SYSTEM_V2.get(r) or _SYSTEM.get(r, _SYSTEM["critic"])
    out = base + "\n" + _CALIB_SUFFIX
    if r in ("review", "reflect"):
        out += _EPISTEMIC_RULE
    return out


CTX_SCHEMA_VER = "v1"


def prompt_version_id(role: str) -> str:
    """SHA-256[:12] cua system prompt theo vai tro (pin A/B trong journal, `ATB-P0-02`)."""
    return hashlib.sha256(_system_prompt(str(role)).encode("utf-8", errors="replace")).hexdigest()[:12]


def build_prompt_with_meta(role: str, payload: dict, max_tokens: int = 1200) -> tuple:
    """`(system, user, findings, meta)` — quet prompt_guard + elide_middle_ex + telemetry (`ATB-P0-02`, `ATB-P1-01`)."""
    system = _system_prompt(str(role))
    clean_payload = {k: v for k, v in (payload or {}).items() if not str(k).startswith("_")}
    findings: list = []
    try:
        from prompt_guard import sanitize_payload
        body_data, findings = sanitize_payload({"role": role, **clean_payload})
    except Exception:  # noqa: BLE001
        body_data = {"role": role, **clean_payload}
    body = json.dumps(body_data, ensure_ascii=False, sort_keys=True, default=str)
    limit = max(200, int(max_tokens) * 4 - len(_CALIB_SUFFIX))
    dropped = 0
    if len(body) > limit:
        body, dropped = HG.elide_middle_ex(body, limit, marker="...(cat bot)...")
    user = ("DU LIEU (JSON):\n" + body + "\n" + _CALIB_SUFFIX
            + "\nTRA VE JSON, KHONG giai thich them.")
    meta = {
        "prompt_hash": prompt_version_id(role),
        "ctx_schema_ver": CTX_SCHEMA_VER,
        "ctx_elided_chars": int(dropped),
        "pg_findings": len(findings or ()),
    }
    return system, user, findings, meta


def build_prompt_checked(role: str, payload: dict, max_tokens: int = 1200) -> tuple:
    """`(system, user, findings)` — quet prompt_guard + cat giua `elide_middle` giu dau & duoi JSON (`H-01`, `H-03`)."""
    system, user, findings, _meta = build_prompt_with_meta(role, payload, max_tokens=max_tokens)
    return system, user, findings


def build_prompt(role: str, payload: dict, max_tokens: int = 1200) -> tuple:
    """(system, user) — payload JSON bi cat theo ngan sach token (giu tuong thich nguoc)."""
    system, user, _findings = build_prompt_checked(role, payload, max_tokens=max_tokens)
    return system, user


# ---- (09/11, B-045) HIEU CHUAN DO TIN: tran confidence khi bang chung it ----------
# Do that tren journal TESTNET: `brier 0.341` (> 0.25 = doan bua) va hoi dong khai
# bao 83% trong khi chi thang 57% ⇒ loi he thong la QUA TU TIN khi mau it. Prompt
# khong du (model co the bo qua loi dan), nen phai CHAN BANG CODE sau khi parse.
CALIB_N_FULL = 20      # n >= 20 mau bang chung moi duoc khai bao > tran
CALIB_CAP = 0.7        # tran confidence khi n < CALIB_N_FULL
_N_EVIDENCE_RE = re.compile(r"n\s*[=:]\s*(\d+)")
_CALIB_SUFFIX = (
    "HIEU CHUAN (bat buoc): (1) neu payload co 'lessons_hint' thi moi nhan dinh phai "
    "trich DUNG bucket + n cua no trong 'reasons'; (2) khong co bang chung (khong co "
    "lessons_hint) thi confidence <= 0.5; (3) n < 20 thi confidence <= 0.7 — "
    "mo hinh KHONG duoc tu tin hon so mau no co.\n"
    "TUOI DU LIEU: neu co 'data_age'/'data_stale' thi phai noi ro nguon nao cu trong "
    "'reasons'; nguon cu thi confidence phai THAP hon (khong danh dong gia tri nhu nhau "
    "cho nen 20 giay va nen 3 gio)."
)


def evidence_n(payload: dict) -> int:
    """So mau BANG CHUNG payload dua ra — doc tu `lessons_hint` (ham THUAN TUY).

    Dinh dang that cua `lessons.hint()`: `"A|B|C|LONG n=42 avgR=-0.312 WR=38%"`.
    Khong parse duoc -> 0 (coi nhu KHONG co bang chung ⇒ bi ha tran, huong an toan).
    """
    n = 0
    for h in (payload or {}).get("lessons_hint") or []:
        text = json.dumps(h, ensure_ascii=False) if isinstance(h, dict) else str(h)
        m = _N_EVIDENCE_RE.search(text)
        if m:
            n = max(n, int(m.group(1)))
    for k in ("evidence_n", "lessons_n", "bucket_n"):
        try:
            n = max(n, int((payload or {}).get(k) or 0))
        except (TypeError, ValueError):
            continue
    return n


def cap_confidence(conf, n_evidence, cap: float = CALIB_CAP,
                   n_full: int = CALIB_N_FULL) -> float:
    """Ha `conf` xuong <= `cap` khi so mau `< n_full` (ham THUAN TUY, test duoc).

    Khong bao gio TANG confidence (chi ha), khong bao gio ra ngoai [0, 1].
    """
    try:
        c = float(conf)
    except (TypeError, ValueError):
        return 0.0
    c = max(0.0, min(1.0, c))
    if int(n_evidence or 0) < int(n_full):
        c = min(c, float(cap))
    return round(c, 4)


# ---- Tang agent -------------------------------------------------------------

class AgentLayer:
    """Goi y kien tu nhieu agent (macro / critic / review) — CHI CO VAN.

    Lop nay KHONG import risk/portfolio/bot: khong the doi hanh vi trading
    (duoc kiem chung bang test). Nguoi goi tu quyet dinh co dung hay khong.
    """

    def __init__(self, cfg=None, provider=None, budget=None, log=None,
                 journal: str = JOURNAL_PATH, state_path: str = STATE_PATH,
                 now_fn=time.time):
        self.cfg = cfg
        self.log = log
        self.journal = journal
        self._now = now_fn
        get = (lambda k, d: getattr(cfg, k, d)) if cfg is not None else (lambda k, d: d)
        self.enabled_flag = bool(get("agents_enabled", False))
        self.shadow = bool(get("agents_shadow", True))
        self.cache_sec = max(0, _i(get("agent_cache_sec", 900)))
        self.timeout = max(1.0, _f(get("agent_timeout_sec", 6.0), 6.0))
        self.max_prompt_tokens = max(200, _i(get("agent_max_prompt_tokens", 1200)))
        self.provider = provider if provider is not None else build_provider(cfg, log)
        self.model = str(getattr(self.provider, "model", "") or "")
        self._role_providers: dict = {}
        self.budget = budget if budget is not None else AgentBudget(
            path=state_path, daily_calls=_i(get("agent_daily_calls", 200)),
            daily_budget_usd=_f(get("agent_daily_budget_usd", 1.0), 1.0),
            max_errors=_i(get("agent_max_errors", 5)), now_fn=now_fn)
        self._cache: dict = {}
        self.logged = 0

    # -- helpers
    def enabled(self) -> bool:
        return bool(self.enabled_flag)

    def _cached(self, key: str):
        item = self._cache.get(key)
        if not item:
            return None
        ts, dec = item
        if self.cache_sec and (self._now() - ts) <= self.cache_sec:
            return dec
        return None

    def stats(self) -> dict:
        return {"enabled": self.enabled(), "shadow": self.shadow,
                "provider": getattr(self.provider, "name", "?"), "model": self.model,
                "budget": self.budget.snapshot(), "logged": self.logged,
                "cache_size": len(self._cache)}

    def _provider_for_role(self, role: str):
        role_provider, role_model, role_base_url, is_route = _effective_role_route(self.cfg, role)
        if not is_route:
            return self.provider, self.model, self.timeout

        provider_name = role_provider or str(
            getattr(self.cfg, "agent_provider", "stub") or "stub")
        model = role_model if role_provider else (role_model or self.model)
        cache_key = (role, provider_name.lower(), model, role_base_url)
        if cache_key not in self._role_providers:
            pname = provider_name.lower()
            if pname == "local":
                base_url = role_base_url or str(getattr(self.cfg, "agent_local_base_url", "") or "")
                api_key = str(getattr(self.cfg, "agent_local_api_key", "") or "local")
                if base_url and model:
                    p = OpenAICompatProvider(
                        model=model, api_key=api_key, base_url=base_url, json_mode=True)
                    p.name = "local"
                    self._role_providers[cache_key] = p
                else:
                    self._role_providers[cache_key] = StubProvider(model=model or "stub-rules")
            elif pname == "openai_compatible" and role_base_url:
                api_key = str(getattr(self.cfg, "agent_local_api_key", "") or "")
                self._role_providers[cache_key] = OpenAICompatProvider(
                    model=model, api_key=api_key, base_url=role_base_url)
            else:
                role_cfg = _CfgOverride(self.cfg, agent_provider=provider_name,
                                        agent_model=model)
                self._role_providers[cache_key] = build_provider(role_cfg, self.log)
        provider = self._role_providers[cache_key]
        timeout_model = model
        if provider_name == "antigravity" and model and not model.startswith(ANTIGRAVITY_PREFIX):
            timeout_model = ANTIGRAVITY_PREFIX + model
        elif provider_name == "local" and model and not model.startswith(LOCAL_PREFIX):
            timeout_model = LOCAL_PREFIX + model
        return provider, model, _timeout_for_model(self.cfg, timeout_model)

    # -- API chinh
    def vote(self, role: str, payload: dict, *, call_budget=None) -> Decision:
        """Xin y kien 1 agent. LUON tra Decision (khong bao gio nem loi)."""
        role = str(role or "critic")
        base = Decision(role=role, agent=f"{role}_agent",
                        provider=getattr(self.provider, "name", "?"),
                        model=self.model, shadow=self.shadow, ts=self._now())
        if not self.enabled():
            base.note = "agents_enabled=false"
            return base
        provider, model, timeout = self._provider_for_role(role)
        base.provider = getattr(provider, "name", "?")
        base.model = model
        _prov = str(getattr(provider, "name", "") or "")
        _rp, _rm, _rbu, role_route = _effective_role_route(self.cfg, role)
        blocked = _provider_blocked(_prov, self.cfg) if role_route else ""
        if blocked:
            base.note = f"provider '{_prov}' dang TAT: {blocked}"
            return base
        key = _cache_key(role, model, payload or {})
        hit = self._cached(key)
        if hit is not None:
            d = hit.to_dict()
            d.update({"cache_hit": True, "ts": self._now(), "latency_ms": 0.0,
                      "cost_usd": 0.0})
            return Decision(**d)
        cb = call_budget if call_budget is not None else HG.DecisionCallBudget(
            max_calls=max(1, _i(getattr(self.cfg, "agent_max_loops", DEFAULT_MAX_LOOPS),
                                DEFAULT_MAX_LOOPS)))
        system, user, _pf, _pmeta = build_prompt_with_meta(role, payload or {}, self.max_prompt_tokens)
        base.prompt_hash = str(_pmeta.get("prompt_hash") or "")
        base.ctx_schema_ver = str(_pmeta.get("ctx_schema_ver") or "")
        base.ctx_elided_chars = int(_pmeta.get("ctx_elided_chars") or 0) + int(
            (payload or {}).get("_peer_elided_chars") or 0)
        base.pg_findings = int(_pmeta.get("pg_findings") or 0)
        est = cost_usd(model, approx_tokens(system + user),
                   _output_token_cap(self.cfg, model))
        ok, why = self.budget.can_spend(est_cost=est, provider=_prov)
        if not ok:
            base.note = why
            return base
        if not cb.try_acquire(1):
            base.note = "call_budget exhausted"
            return base
        t0 = self._now()
        try:
            attempts = max(1, min(_i(getattr(self.cfg, "agent_retry_attempts", 2)),
                                  1 + cb.remaining))
            res, used_attempts = _complete_with_retry(
                provider, system, user, timeout=timeout, attempts=attempts)
            if used_attempts > 1:
                cb.try_acquire(used_attempts - 1)
            raw_txt = res.get("text", "")
            parsed = parse_decision(raw_txt, role=role, agent=base.agent)
            repairs = 0
            rep_dom = HG.is_repetition_dominated(raw_txt)
            if (parsed.get("parse") != "ok"
                    and not rep_dom
                    and cb.remaining > 0
                    and bool(getattr(self.cfg, "agent_json_repair", True))):
                ok_r, _why_r = self.budget.can_spend(est_cost=est, provider=_prov)
                if ok_r and cb.try_acquire(1):
                    res2, used2 = _complete_with_retry(
                        provider, system, user + _STRICT_SUFFIX,
                        timeout=timeout, attempts=1)
                    used_attempts += used2
                    repairs = 1
                    parsed2 = parse_decision(res2.get("text", ""), role=role,
                                             agent=base.agent)
                    res = res2
                    if parsed2.get("parse") == "ok":
                        parsed = parsed2
            base.action = parsed["action"]
            base.confidence = parsed["confidence"]
            reasons_list = parsed["reasons"]
            _ev_n = evidence_n(payload or {})
            if role == "review" and base.action in ("ALLOW", "VETO") and _ev_n < CALIB_N_FULL:
                reasons_list = HG.tag_epistemic_stance(reasons_list, _ev_n, min_n=CALIB_N_FULL)
            base.reasons = reasons_list
            base.risk_flags = parsed["risk_flags"]
            base.tokens_in = _i(res.get("tokens_in"))
            base.tokens_out = _i(res.get("tokens_out"))
            base.cost_usd = cost_usd(model, base.tokens_in, base.tokens_out)
            base.note = "parse=" + str(parsed.get("parse"))
            if rep_dom and parsed.get("parse") != "ok":
                base.note += " (repetition_guard)"
            if repairs:
                base.note += f" (repair x{repairs})"
            if used_attempts > 1:
                base.note += f" (retry x{used_attempts - 1})"
            base.raw_text = str(res.get("text") or "")[:4000]
            if bool(getattr(self.cfg, "agent_calib_cap", True)):
                try:
                    _n = evidence_n(payload or {})
                    _n_full = _i(getattr(self.cfg, "agent_calib_n_full", CALIB_N_FULL))
                    _max = _f(getattr(self.cfg, "agent_calib_max_conf", CALIB_CAP), CALIB_CAP)
                    _capped = cap_confidence(base.confidence, _n, cap=_max, n_full=_n_full)
                    if abs(_capped - float(base.confidence or 0)) > 1e-9:
                        base.note = ("%s (calib: n=%d<%d -> conf %.2f->%.2f)"
                                     % (base.note, _n, _n_full,
                                        float(base.confidence or 0), _capped))
                        base.confidence = _capped
                except Exception:  # noqa: BLE001  (khong duoc lam hong cuoc goi)
                    pass
            self.budget.note(cost=base.cost_usd, ok=True, provider=_prov)
        except Exception as e:  # noqa: BLE001  (fail-open tuyet doi)
            base.action = "NO_OPINION"
            base.note = f"loi provider: {_redact_secrets(str(e))}"[:120]
            self.budget.note(cost=0.0, ok=False, reason=base.note, provider=_prov)
            if _prov not in ("", "stub"):
                ecode = classify_provider_error(1, str(e))
                low_e = str(e).lower()
                if ecode in ("AUTH", "PAYMENT") and any(
                    k in low_e for k in ("http 401", "http 403", "http 402",
                                         "invalid api-key", "invalid api key",
                                         "payment required", "unauthorized")
                ):
                    self.budget.hold_provider(_prov, reason=base.note,
                                              hold_seconds=43200.0, allow_probe=False)
                elif ecode in ("RATE", "QUOTA"):
                    hdrs = getattr(getattr(e, "response", None), "headers", None)
                    until_ts = HG.parse_retry_after(str(e), headers=hdrs, now=self._now())
                    if until_ts > 0.0:
                        self.budget.hold_provider(_prov, reason=base.note,
                                                  hold_until=until_ts, allow_probe=True)
                elif ecode == "NETWORK" and int(getattr(provider, "calls", 0) or 0) == 0:
                    streak = _i((self.budget.state.get("unreachable_by") or {}).get(_prov), 0)
                    delay_s = HG.plan_unreachable_retry(streak, calls_spent=0)
                    with _hold_state_lock():
                        ub = self.budget.state.setdefault("unreachable_by", {})
                        ub[_prov] = streak + 1
                    self.budget.hold_provider(_prov, reason=base.note,
                                              hold_seconds=delay_s, allow_probe=True)
            if self.log:
                self.log.warning("agents: %s loi (%s) -> NO_OPINION", role, base.note)
        base.latency_ms = round((self._now() - t0) * 1000.0, 2)
        base.ts = self._now()
        if self.cache_sec:
            self._cache[key] = (base.ts, Decision(**base.to_dict()))
        return base

    def log_decision(self, dec: Decision, extra: dict | None = None) -> dict:
        """Ghi y kien agent vao journal (event=AGENT) de do luong sau nay.

        (14/10) Nhan CA dict: `multi_model_council` tra `votes` da o dang dict
        (`d.to_dict()`), con `turbo_demo` dua thang dict do vao day. Truoc day ham goi
        `dec.to_dict()` -> AttributeError -> bi `except` NUOT IM LANG => **moi phieu
        VETO/ALLOW cua hoi dong khong bao gio vao journal** (health tool chi thay model
        treo; bang chung cap quyen veto khong bao gio tang).
        """
        try:
            from journal import log_trade
            if hasattr(dec, "to_dict"):
                body = dec.to_dict()
            elif isinstance(dec, dict):
                body = dict(dec)
            else:
                return {}
            # (06/11, B-035) Ghi ten model DA CHUAN HOA (`normalize_model`): cung 1
            # model truoc day vao journal duoi nhieu ten (`local/llama3.2:3b` vs
            # diem EVAL bi chia nho, moi dong qua it mau de ket luan. Ten GOC van
            # duoc giu o `model_raw` de doi chieu khi can.
            try:
                from council_evals import normalize_model
                raw = str(body.get("model") or "")
                canon = normalize_model(raw)
                if canon != raw:
                    body["model"] = canon
                    if raw:
                        body["model_raw"] = raw
            except Exception:  # noqa: BLE001  (khong de hong viec ghi journal)
                pass
            rec = {"event": "AGENT", **body}
            rec.update(extra or {})
            # (09/11, B-045) Ma LY DO chuan hoa: truoc day journal chi co van ban tu do
            # (`note`/`reasons`) nen muon dem "vi sao bi chan" phai grep chuoi — sai ngay
            # khi doi cau chu. Uu tien ma do noi goi truyen vao; khong co thi doan tu
            # chinh van ban cua phieu (de ban ghi CU cung phan loai duoc).
            try:
                import reason_codes as _RC
                if not rec.get("reason_code"):
                    _txt = " ".join([str(x) for x in (rec.get("reasons") or [])]
                                    + [str(rec.get("note") or "")])
                    _code = _RC.normalize(rec.get("reason_code"), _txt)
                    if _code:
                        rec["reason_code"] = _code
            except Exception:  # noqa: BLE001  (khong de hong viec ghi journal)
                pass
            rec = log_trade(self.journal, **rec)
            self.logged += 1
            return rec
        except Exception:  # noqa: BLE001
            return {}


# ---- Payload + CLI ----------------------------------------------------------

def setup_payload(symbol: str, direction: str, alpha: float, strat: str,
                  tech: dict | None = None, senti: dict | None = None,
                  regime: str = "", extra: dict | None = None) -> dict:
    """Payload cho agent critic/macro: CHI so lieu tong hop cua thi truong.

    KHONG gui thong tin tai khoan/vi the/API key. Gia tri duoc lam tron de cache
    hoat dong trong cung 1 nen (giam so cuoc goi).
    """
    t = tech or {}
    s = senti or {}
    p = {
        "symbol": symbol, "direction": str(direction).upper(),
        "alpha": round(_f(alpha), 3), "strategy": strat,
        "rsi": round(_f(t.get("rsi"), 50.0), 1),
        "atr_pct": round(_f(t.get("atr_pct")), 4),
        "vol_ratio": round(_f(t.get("vol_ratio"), 1.0), 2),
        "pattern": str(t.get("pattern") or ""),
        "regime": str(regime or ""),
        "news_score": round(_f(s.get("score")), 2),
        "urgent_bearish": _i(s.get("urgent_bearish")),
    }
    p.update(extra or {})
    return p


def review_payload(symbol: str, direction: str, r_multiple: float, won: bool,
                   reason: str, strat: str, extra: dict | None = None) -> dict:
    """Payload cho agent review (sau khi dong lenh).

    (09/11, #7) CONTEXT SACH: chi giu cac truong CO NGHIA cho viec rut kinh nghiem, bo
    het phan con lai. Vi sao: `extra` do noi goi truyen vao tu do, va prompt la duong
    dua du lieu ra ngoai — mot khoa la (balance/api key/ten file noi bo) lot vao day la
    ro ri ma khong ai thay. Danh sach TRANG (khong phai danh sach den) cung lam payload
    on dinh ⇒ cache va so sanh giua cac lan chay co nghia.
    """
    p = {"symbol": symbol, "direction": str(direction).upper(),
         "r_multiple": round(_f(r_multiple), 3), "won": bool(won),
         "exit_reason": str(reason), "strategy": strat}
    p.update(sanitize_review(extra))
    return p


#: Truong DUOC PHEP di vao payload review (danh sach TRANG — xem `review_payload`).
REVIEW_KEYS = ("entry", "sl", "tp", "mfe_r", "pnl", "partial", "hold_min",
               "had_feats", "decision_id", "reason", "note", "setup_type", "regime")
#: Tran ky tu cho 1 truong chuoi trong payload review (chan bom prompt).
REVIEW_TEXT_MAX = 120


def sanitize_review(extra: dict | None) -> dict:
    """Loc `extra` cua review: chi giu `REVIEW_KEYS`, bo dict/list long nhau (ham THUAN TUY).

    Gia tri long nhau bi BO (khong phai bi cat): payload review khong can cau truc sau, va
    nhanh nhat de ro ri la de nguyen mot dict do nguoi khac truyen vao.
    """
    out: dict = {}
    for k, v in dict(extra or {}).items():
        if k not in REVIEW_KEYS:
            continue
        if isinstance(v, bool) or v is None:
            out[k] = v
        elif isinstance(v, (int, float)):
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:REVIEW_TEXT_MAX]
        # dict/list/khac: bo (khong dua vao prompt)
    return out


def council_health(journal_path: str = JOURNAL_PATH, *, hours: float = 48.0,
                   now: float | None = None, min_n: int = 8,
                   bad_rate: float = 0.6) -> dict:
    """Suc khoe hoi dong: moi model dong gop bao nhieu PHIEU THAT vs treo/NO_OPINION.

    Vi sao (13/10): do that 48h -> 328 ban ghi AGENT, **0 VETO / 0 ALLOW**: hoi dong
    (77% tong so treo), con lai la Copilot het quota thang (da bi chan theo ngay).
    Khong co cong cu nay thi "hoi dong khong co y kien" la vo hinh.

    Tra {records, window_h, per_model, dead, live, skip_lines} — thuan tuy, test duoc.
      dead: model co n >= min_n VA ty le treo/NO_OPINION >= bad_rate -> nen bo
    """
    import time as _t
    t_now = float(now if now is not None else _t.time())
    win = max(1.0, float(hours)) * 3600.0
    per: dict = {}
    recs = 0
    try:
        with open(journal_path, encoding="utf-8") as f:
            for ln in f:
                if '"event": "AGENT"' not in ln and '"event":"AGENT"' not in ln:
                    continue
                try:
                    d = json.loads(ln)
                except (TypeError, ValueError):
                    continue
                if d.get("event") != "AGENT":
                    continue
                try:
                    age = t_now - float(d.get("ts") or 0)
                except (TypeError, ValueError):
                    continue
                if age > win or age < 0:
                    continue
                recs += 1
                # (14/10) Nhom theo `agent` (nguoi bo phieu that) — `model` co the la ten mac
                # dinh cua provider (do that 13/10: ban ghi review co model=claude-sonnet-5.5
                # nhung agent=review_agent -> neu nhom theo `model` thi bao sai).
                # NGOAI LE: phieu cua HOI DONG (status=COUNCIL) do turbo_demo ghi voi
                # `agent=critic_agent` nhung `model=<model that>` -> phai uu tien `model`,
                # neu khong moi phieu VETO deu bi gop vao "critic_agent" (do that 14/10).
                if str(d.get("status") or "") == "COUNCIL" and d.get("model"):
                    m = str(d.get("model"))
                else:
                    m = str(d.get("agent") or d.get("model") or "?")
                b = per.setdefault(m, {"n": 0, "abstain": 0, "veto": 0, "allow": 0,
                                       "notes": {}, "status": {}})
                b["n"] += 1
                st = str(d.get("status") or "?")
                b["status"][st] = int(b["status"].get(st, 0)) + 1
                act = str(d.get("action") or "").upper()
                if d.get("abstained") or act == "NO_OPINION":
                    b["abstain"] += 1
                    note = str(d.get("note") or "")[:60]
                    if note:
                        b["notes"][note] = int(b["notes"].get(note, 0)) + 1
                elif act == "VETO":
                    b["veto"] += 1
                elif act == "ALLOW":
                    b["allow"] += 1
    except OSError:
        return {"records": 0, "window_h": hours, "per_model": {}, "dead": [],
                "live": [], "skip_lines": []}
    dead, live = [], []
    for m, b in per.items():
        b["rate"] = round(b["abstain"] / max(1, b["n"]), 3)
        b["top_note"] = (max(b["notes"].items(), key=lambda kv: kv[1])[0]
                         if b["notes"] else "")
        if b["n"] >= min_n and b["rate"] >= bad_rate:
            dead.append(m)
        elif b["veto"] or b["allow"]:
            live.append(m)
    def _skip_line(models: list) -> list:
        """Dong `.env` de bo model treo — CHI voi ten model that.

        (13/10) `review_agent`/`macro_agent`... la VAI (role), khong phai model -> khong
        """
        role_like = ("review_agent", "macro_agent", "critic_agent", "arbiter_agent",
                     "setup", "council", "selftest")
        names = [m for m in models if str(m).lower() not in role_like]
        local = [m for m in names if m.startswith("local/")]
        qwen = [m for m in names if m.startswith("qwen/")]
        out = []
        if local:
            out.append("LOCAL_SKIP_MODELS=%s" % ",".join(local))
        if qwen:
            out.append("QWEN_SKIP_MODELS=%s" % ",".join(qwen))
        return out
    return {"records": recs, "window_h": hours, "per_model": per,
            "dead": sorted(dead), "live": sorted(live),
            "skip_lines": _skip_line(sorted(dead))}


def agent_authority(journal: str = JOURNAL_PATH, *, min_n: int = 10,
                    min_n_allow: int = 10, min_gap: float = 0.15, horizon_h: float = 48.0,
                    status: str = "SETUP", rule: str = "two_cohort",
                    baseline_min_n: int = 30) -> dict:
    """Phase 4: co du bang chung SHADOW de cap quyen VETO that cho agent khong?

    Cach lam (tat dinh, khong LLM): doc journal ->
      * lay cac ban ghi event=AGENT status=`status` (mac dinh SETUP = macro/critic;
        dat status="COUNCIL" de do RIENG quyet dinh cua hoi dong/arbiter) co VETO/ALLOW;
      * ghep moi ban ghi voi lenh CLOSE DAU TIEN cung symbol/direction sau thoi diem
        do (trong `horizon_h` gio);
      * so sanh avgR nhom VETO vs nhom ALLOW (rule="two_cohort") HOAC vs BASELINE
        (rule="baseline").

    `rule="two_cohort"` (mac dinh, giu hanh vi cu): cap quyen khi
        n_veto >= min_n VA n_allow >= min_n_allow VA avgR_veto <= avgR_allow - min_gap.

    `rule="baseline"` (13/10): vetol chi CHAN lenh, nen khong bat buoc phai co nhom
    ALLOW rieng — so sanh nhom VETO voi **toan bo cac lenh ma tang agent da "nhin thay"**
    (moi ban ghi AGENT cung `status`, ke ca NO_OPINION). Ly do thuc te: hoi dong co
    **878 NO_OPINION** (model treo) nhung chi **1 ALLOW** => doi `n_allow>=10` la cho
    vo dinh; trong khi n_veto=33 da du de tra loi cau hoi "veto co gia tri khong?".
        cap quyen khi n_veto >= min_n VA baseline_n >= baseline_min_n
        VA avgR_veto <= avgR_baseline - min_gap.
    """
    try:
        from monitor_report import load_journal
        _opens, closes = load_journal(journal)
    except Exception:  # noqa: BLE001
        return {"granted": False, "reason": "khong doc duoc journal", "veto_n": 0}
    by_key: dict = {}
    for c in closes:
        k = (str(c.get("pair") or c.get("symbol") or ""), str(c.get("direction") or "").upper())
        by_key.setdefault(k, []).append(c)
    for v in by_key.values():
        v.sort(key=lambda c: float(c.get("ts") or 0))
    used: set = set()
    cohorts: dict = {"VETO": [], "ALLOW": [], "BASE": []}
    try:
        with open(journal, encoding="utf-8") as f:
            recs = [json.loads(ln) for ln in f if ln.strip()]
    except Exception:  # noqa: BLE001
        recs = []
    for rec in recs:
        if rec.get("event") != "AGENT" or str(rec.get("status")) != str(status):
            continue
        act = str(rec.get("action") or "").upper()
        if act not in ("VETO", "ALLOW", "NO_OPINION"):
            continue
        k = (str(rec.get("symbol") or ""), str(rec.get("direction") or "").upper())
        t0 = float(rec.get("ts") or 0)
        for c in by_key.get(k, []):
            cid = id(c)
            if cid in used:
                continue
            tc = float(c.get("ts") or 0)
            if t0 <= tc <= t0 + horizon_h * 3600.0:
                used.add(cid)
                r = _f(c.get("r"))
                if act in ("VETO", "ALLOW"):
                    cohorts[act].append(r)
                cohorts["BASE"].append(r)      # moi ban ghi deu vao baseline
                break
    def _stat(rs):
        n = len(rs)
        return n, (round(sum(rs) / n, 4) if n else 0.0)
    nv, av = _stat(cohorts["VETO"])
    na, aa = _stat(cohorts["ALLOW"])
    nb, ab = _stat(cohorts["BASE"])
    gap = round(aa - av, 4)
    gap_base = round(ab - av, 4)
    # (08/10) PHAI du ca 2 nhom. Truoc day chi doi n_veto >= min_n nen chi can 1 lenh
    # ALLOW la du de "chung minh VETO te hon" -> cap quyen veto tren mau vo nghia
    # (thuc te 08/10: nguon COUNCIL granted=True voi n_allow=1). Doi them
    # n_allow >= min_n_allow de so sanh 2 nhom moi co y nghia thong ke.
    if str(rule).lower() == "baseline":
        granted = bool(nv >= min_n and nb >= baseline_min_n and av <= ab - min_gap)
        basis = "baseline (n=%d avgR=%+.3f)" % (nb, ab)
    else:
        granted = bool(nv >= min_n and na >= min_n_allow and av <= aa - min_gap)
        basis = "ALLOW (n=%d avgR=%+.3f)" % (na, aa)
    if granted:
        reason = ("du bang chung: VETO te hon %s %.3fR (n_veto=%d)"
                  % (basis, (gap_base if str(rule).lower() == "baseline" else gap), nv))
    elif str(rule).lower() == "baseline":
        reason = (f"chua du bang chung theo baseline (n_veto={nv}/{min_n}, "
                  f"baseline_n={nb}/{baseline_min_n}, "
                  f"gap={gap_base:+.3f}R/{min_gap})")
    else:
        reason = (f"chua du bang chung (n_veto={nv}/{min_n}, n_allow={na}/{min_n_allow},"
                  f" gap={gap:+.3f}R/{min_gap})")
    return {"granted": granted, "reason": reason, "veto_n": nv, "veto_avg_r": av,
            "allow_n": na, "allow_avg_r": aa, "gap": gap, "status": str(status),
            "min_n": min_n, "min_n_allow": min_n_allow, "rule": str(rule).lower(),
            "baseline_n": nb, "baseline_avg_r": ab, "gap_vs_baseline": gap_base}


# ---- HOI DONG (council): 2 vong + chu toa ------------------------------------

def consensus_of(macro: str, critic: str, final: str, arbiter: str = "NO_OPINION") -> str:
    """Nhan xet dong thuan (TAT DINH, chi de do luong + hien thi)."""
    m, c, f = str(macro).upper(), str(critic).upper(), str(final).upper()
    if m == "VETO" and c == "VETO":
        return "unanimous_veto"
    if m == "ALLOW" and c == "ALLOW":
        return "unanimous_allow"
    if m in ("ALLOW", "VETO") and c in ("ALLOW", "VETO"):
        return "split"
    if str(arbiter).upper() in ("ALLOW", "VETO") and f in ("ALLOW", "VETO"):
        return "arbiter_only"
    return "none"


def _final_from_council(macro, critic, arbiter) -> tuple:
    """Quy tac quorum TAT DINH (khong phu thuoc LLM): (action, conf, why).

    - Ca hai VETO  -> VETO (dong thuan chan, khong the ghi de).
    - Ca hai ALLOW -> ALLOW (chu toa khong the chan mot dong thuan cho phep).
    - Chia phieu (1 VETO / 1 ALLOW) -> CHU TOA quyet dinh.
    - Thieu phieu (NO_OPINION / loi) -> chu toa; neu chu toa cung khong co -> NO_OPINION.
    """
    m, c = str(getattr(macro, "action", "")).upper(), str(getattr(critic, "action", "")).upper()
    a = str(getattr(arbiter, "action", "")).upper()
    mc, cc, ac = (float(getattr(x, "confidence", 0.0) or 0.0)
                  for x in (macro, critic, arbiter))
    if m == "VETO" and c == "VETO":
        return "VETO", max(mc, cc), "macro+critic cung VETO"
    if m == "ALLOW" and c == "ALLOW":
        return "ALLOW", max(mc, cc), "macro+critic cung ALLOW"
    if m in ("ALLOW", "VETO") and c in ("ALLOW", "VETO"):
        if a in ("ALLOW", "VETO"):
            return a, ac, f"chia phieu -> chu toa quyet {a}"
        return "NO_OPINION", 0.0, "chia phieu nhung chu toa khong co y kien"
    if a in ("ALLOW", "VETO"):
        return a, ac, "thieu phieu -> chu toa quyet"
    return "NO_OPINION", 0.0, "khong du phieu"


def council_decision(layer, payload: dict, log=None) -> dict:
    """HOI DONG 2 vong + chu toa (SHADOW, chi co van).

    Vong 1: macro + critic doc CUNG du lieu -> critic con duoc doc y kien macro
            (`peer`) de dong y / phan doi tuong minh.
    Vong 2: arbiter doc ca hai y kien (`council`) -> quyet dinh cuoi theo quy tac
            quorum tat dinh o `_final_from_council`.

    Tra {stages, action, confidence, consensus, why}. Moi buoc deu di qua `layer.vote`
    nen VAN tuan thu ngan sach/cache/circuit-breaker va KHONG the doi hanh vi trading
    (nguoi goi quyet dinh co dung hay khong).
    """
    stages: dict = {}
    macro = layer.vote("macro", payload)
    stages["macro"] = macro
    peer = {"role": "macro", "action": macro.action,
            "confidence": round(float(macro.confidence or 0.0), 2),
            "reasons": [str(x) for x in list(macro.reasons or [])[:2]]}
    critic = layer.vote("critic", {**(payload or {}), "peer": peer})
    stages["critic"] = critic
    council = {
        "macro": peer,
        "critic": {"role": "critic", "action": critic.action,
                   "confidence": round(float(critic.confidence or 0.0), 2),
                   "reasons": [str(x) for x in list(critic.reasons or [])[:3]]},
    }
    arbiter = layer.vote("arbiter", {**(payload or {}), "council": council})
    stages["arbiter"] = arbiter
    action, conf, why = _final_from_council(macro, critic, arbiter)
    cons = consensus_of(macro.action, critic.action, action, arbiter.action)
    if log:
        log.info("COUNCIL %s %s -> %s (%.2f) [%s] %s",
                 (payload or {}).get("symbol", "?"), (payload or {}).get("direction", "?"),
                 action, conf, cons, why)
    return {"stages": stages, "action": action, "confidence": round(conf, 2),
            "consensus": cons, "why": why}


def council_summary_text(symbol: str, direction: str, res: dict) -> str:
    """Tom tat 1 tin Telegram cho 1 phien hop hoi dong (ngan, de doc)."""
    st = res.get("stages") or {}

    def _line(role: str) -> str:
        d = st.get(role)
        if d is None:
            return ""
        why = "; ".join(str(x) for x in list(getattr(d, "reasons", []) or [])[:1])[:70]
        return (f"{role}: {d.action} {float(d.confidence or 0.0):.2f}"
                + (f" | {why}" if why else ""))

    head = (f"🧠 COUNCIL {str(symbol).split('/')[0]} {str(direction).upper()} -> "
            f"{res.get('action')} ({res.get('consensus')})")
    return "\n".join([head] + [x for x in (_line(r) for r in COUNCIL_ROLES) if x])


def _provider_blocked(provider: str, cfg=None, now_utc=None) -> str:
    """Tra '' neu provider hoat dong; tra ly do neu bi chan.

    `_provider_blocked("copilot_cli")` roi vao nhanh `else` (khong bao gio chan) nen
    viec "bo qua review khi provider bi chan" KHONG co tac dung.
    """
    provider = str(provider or "").strip()
    if provider.endswith("_cli"):
        provider = provider[:-4]          # copilot_cli -> copilot
    blk = _PROVIDER_BLOCKED.get(provider)
    if blk is True:
        return "session-blocked (all models from this provider abstained)"
    if isinstance(blk, str) and blk.startswith("pause:"):
        # (08/10) pause co thoi han (provider exhausted lan 1): het han -> tu mo lai.
        try:
            until_t = float(blk.split(":", 1)[1])
        except (ValueError, IndexError):
            _PROVIDER_BLOCKED.pop(provider, None)
            return ""
        if time.time() < until_t:
            return "paused until " + time.strftime("%H:%M:%S", time.localtime(until_t))
        _PROVIDER_BLOCKED.pop(provider, None)
        return ""
    now = now_utc or datetime.now(timezone.utc)
    if cfg is not None and provider == "local":
        enable_at = str(getattr(cfg, "agent_council_local_enable_at", "") or "").strip()
        if enable_at:
            try:
                enable_dt = datetime.strptime(enable_at[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                if now < enable_dt:
                    return f"date-blocked until {enable_at[:10]}"
            except ValueError:
                pass
    if cfg is not None and provider == "copilot":
        until = str(getattr(cfg, "agent_council_copilot_until", "") or "").strip()
    elif cfg is not None and provider == "antigravity":
        until = str(getattr(cfg, "agent_council_antigravity_until", "") or "").strip()
    elif cfg is not None and provider == "muse":
        until = str(getattr(cfg, "agent_council_muse_until", "") or "").strip()
    elif cfg is not None and provider == "muse_cli":
        until = str(getattr(cfg, "agent_council_muse_cli_until", "") or "").strip()
    elif cfg is not None and provider == "qwen":
        until = str(getattr(cfg, "agent_council_qwen_until", "") or "").strip()
    elif cfg is not None and provider == "qwencloud":
        until = str(getattr(cfg, "agent_council_qwencloud_until", "") or "").strip()
    elif cfg is not None and provider == "gemini":
        until = str(getattr(cfg, "agent_council_gemini_until", "") or "").strip()
    elif cfg is not None and provider == "local":
        until = str(getattr(cfg, "agent_council_local_until", "") or "").strip()
    else:
        until = ""
    if until:
        try:
            deadline = datetime.strptime(until[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if now < deadline:
                return f"date-blocked until {until[:10]}"
        except ValueError:
            pass
    return ""


def _effective_role_route(cfg, role: str, now_utc=None) -> tuple:
    """Tra (provider, model, base_url, is_role_route) co ap dung lich chuyen sau moc ngay."""
    role = str(role or "critic")
    role_provider = str(getattr(cfg, f"agent_role_{role}_provider", "") or "").strip()
    role_model = str(getattr(cfg, f"agent_role_{role}_model", "") or "").strip()
    role_base_url = str(getattr(cfg, f"agent_role_{role}_base_url", "") or "").strip()

    switch_at = str(getattr(cfg, "agent_role_switch_at", "") or "").strip()
    after_provider = str(getattr(cfg, f"agent_role_{role}_provider_after", "") or "").strip()
    after_model = str(getattr(cfg, f"agent_role_{role}_model_after", "") or "").strip()
    after_base_url = str(getattr(cfg, f"agent_role_{role}_base_url_after", "") or "").strip()
    if switch_at and (after_provider or after_model or after_base_url):
        try:
            switch_dt = datetime.strptime(switch_at[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            now = now_utc or datetime.now(timezone.utc)
            if now >= switch_dt:
                if after_provider:
                    role_provider = after_provider
                if after_model:
                    role_model = after_model
                if after_base_url:
                    role_base_url = after_base_url
        except ValueError:
            pass
    is_route = bool(role_provider or role_model or role_base_url)
    return role_provider, role_model, role_base_url, is_route


def _is_muse_model(m: str) -> bool:
    return str(m).startswith(MUSE_PREFIX)


def _is_muse_cli_model(m: str) -> bool:
    return str(m).startswith(MUSE_CLI_PREFIX)


def _is_local_model(m: str) -> bool:
    return str(m).startswith(LOCAL_PREFIX)


def _output_token_cap(cfg, model: str) -> int:
    if str(model).startswith(QWENCLOUD_PREFIX):
        return max(1, _i(getattr(cfg, "agent_qwencloud_max_tokens", 512), 512))
    if str(model).startswith(GEMINI_PREFIX):
        return max(1, _i(getattr(cfg, "agent_gemini_max_tokens", 1024), 1024))
    return 160


def _timeout_for_model(cfg, model: str) -> float:
    """(08/10) Model LOCAL chay CPU rat cham (3B ~ 10-30s/cau) -> timeout rieng.

    can AGENT_LOCAL_TIMEOUT_SEC (mac dinh 180s) neu khong moi vote deu timeout -> NO_OPINION.
    """
    if _is_local_model(model):
        return _f(getattr(cfg, "agent_local_timeout_sec", 180.0), 180.0)
    if str(model).startswith(QWENCLOUD_PREFIX):
        return _f(getattr(cfg, "agent_qwencloud_timeout_sec", 60.0), 60.0)
    if str(model).startswith(GEMINI_PREFIX):
        return _f(getattr(cfg, "agent_gemini_timeout_sec", 45.0), 45.0)
    if str(model).startswith(ANTIGRAVITY_PREFIX):
        return _f(getattr(cfg, "agent_antigravity_timeout_sec", 30.0), 30.0)
    return _f(getattr(cfg, "agent_timeout_sec", 6.0), 6.0)


def _is_qwen_model(m: str) -> bool:
    return str(m).startswith(QWEN_PREFIX)


def _is_qwencloud_model(m: str) -> bool:
    return str(m).startswith(QWENCLOUD_PREFIX)


def _is_gemini_model(m: str) -> bool:
    return str(m).startswith(GEMINI_PREFIX)


def _alias_map() -> dict:
    """(08/10) AGENT_COUNCIL_ALIASES: 'alias=canonical,alias2=canonical2'.

    Hai ten cung resolve ve 1 model that (vd alias cua gateway) -> chi tinh 1 phieu,
    tranh "thoi phong" so phieu (hoc tu AutoResearch: distinct models only).
    """
    out: dict = {}
    for part in os.getenv("AGENT_COUNCIL_ALIASES", "").split(","):
        if "=" in part:
            a, c = part.split("=", 1)
            a, c = a.strip().lower(), c.strip().lower()
            if a and c and a != c:
                out[a] = c
    return out


def _dedup_models(models: list) -> list:
    """Loai model trung lap (alias -> canonical, khong phan biet hoa thuong), giu thu tu."""
    aliases = _alias_map()
    seen: set = set()
    out: list = []
    for m in models:
        canon = str(m).strip().lower()
        canon = aliases.get(canon, canon)
        if canon in seen:
            continue
        seen.add(canon)
        out.append(m)
    return out


def _fallback_chains(models: list, cfg=None) -> dict:
    """(08/10) Per-role fallback chain: model chinh abstain/loi -> model ke tiep cung provider.

      (vd muse-spark-1.3 -> muse-glimmer-30b khi spark abstain).
    - Ghi de/mo rong bang AGENT_COUNCIL_FALLBACKS: 'primary>f1,f2|primary2>g1'.
    - Model copilot (khong tien to) khong tu dong co chain de tranh nhieu loan phieu.
    """
    chains: dict = {}
    raw = str(getattr(cfg, "agent_council_fallbacks", "")
              or os.getenv("AGENT_COUNCIL_FALLBACKS", ""))
    for part in raw.split("|"):
        if ">" not in part:
            continue
        p, fs = part.split(">", 1)
        p = p.strip()
        fs = [f.strip() for f in fs.split(",") if f.strip()]
        if p and fs:
            chains[p] = fs
    groups: dict = {}
    for m in models:
        if m.startswith(MUSE_PREFIX):
            g = "muse"
        elif m.startswith(MUSE_CLI_PREFIX):
            g = "muse_cli"
        elif m.startswith(QWEN_PREFIX):
            g = "qwen"
        elif m.startswith(QWENCLOUD_PREFIX):
            g = "qwencloud"
        elif m.startswith(GEMINI_PREFIX):
            g = "gemini"
        elif m.startswith(LOCAL_PREFIX):
            g = "local"
        elif m.startswith(ANTIGRAVITY_PREFIX):
            g = "antigravity"
        else:
            continue
        groups.setdefault(g, []).append(m)
    for ms in groups.values():
        for i, m in enumerate(ms[:-1]):
            for f in ms[i + 1:]:
                if f not in chains.get(m, []):
                    chains.setdefault(m, []).append(f)
    return chains


_MODEL_PREFIX_PROVIDER = ((ANTIGRAVITY_PREFIX, "antigravity"),
                          (MUSE_PREFIX, "muse"), ("qwen/", "qwen"),
                          (QWENCLOUD_PREFIX, "qwencloud"),
                          (GEMINI_PREFIX, "gemini"),
                          ("local/", "local"),
                          (MUSE_CLI_PREFIX, "muse_cli"))


def provider_of(model: str) -> str:
    """Ten provider theo tien to cua model; khong tien to = Copilot CLI."""
    return next((p for pref, p in _MODEL_PREFIX_PROVIDER if str(model or "").startswith(pref)), "copilot")


PROBE_CACHE_PATH = "logs/model_probe.json"


def read_probe_cache(path: str | None = None, *, ttl_days: float = 7.0,
                     now: float | None = None) -> dict:
    """Doc cache ket qua do model (`logs/model_probe.json`) -> {model: code}.

    Dinh dang (do `tools/provider_probe.py` ghi):
        {"probed_at": <epoch>, "results": {"auto": {"code": "OK", "secs": 20.0}}}

    Ham THUAN TUY (chi doc file): file thieu/hong/qua han => {} (fail-open, KHONG nem).
    Vi sao can fail-open: hoi dong khong duoc phep chet vi mot file cache hong.
    """
    p = path or PROBE_CACHE_PATH
    try:
        with open(p, encoding="utf-8") as f:
            js = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(js, dict):
        return {}
    at = js.get("probed_at")
    try:
        at = float(at)
    except (TypeError, ValueError):
        at = 0.0
    ttl = max(0.0, float(ttl_days)) * 86400.0
    ts = float(time.time() if now is None else now)
    if ttl and ts - at > ttl:
        return {}
    res = js.get("results")
    if not isinstance(res, dict):
        return {}
    out: dict = {}
    for m, v in res.items():
        code = (v.get("code") if isinstance(v, dict) else v)
        code = str(code or "").upper()
        if code:
            out[str(m)] = code
    return out


def promote_copilot_candidates(cfg, cache: dict | None = None) -> list:
    """Model Copilot du phong DA DO DUOC -> danh sach them vao hoi dong.

    (12/11, B-052) Vong doi: `.env` ghim `AGENT_COUNCIL_MODELS=auto` (goi hien tai chi
    cho `auto`) + `AGENT_COUNCIL_MODELS_CANDIDATES=claude-sonnet-5.5,...`. Khi nang goi,
    chay `python tools/provider_probe.py --copilot` -> cache ghi lai model nao `OK`; tu lan
    do sau `_council_models` tu them cac model do. Het han `AGENT_COUNCIL_PROBE_TTL_DAYS`
    => thoi them (tranh dung ten model vua bi go khoi goi).
    """
    raw = str(getattr(cfg, "agent_council_models_candidates", "") or "")
    cands = [m.strip() for m in raw.split(",") if m.strip()]
    if not cands:
        return []
    if cache is None:
        cache = read_probe_cache(
            ttl_days=_f(getattr(cfg, "agent_council_probe_ttl_days", 7.0), 7.0))
    have = {m.strip() for m in str(getattr(cfg, "agent_council_models", "") or "").split(",")
            if m.strip()}
    return [m for m in cands if cache.get(m) == "OK" and m not in have]


def _council_models(cfg) -> list:
    """Danh sach model hoi dong, tu loai bo provider het quota.

    Ca 2 deu chan -> council rong, log canh bao.
    (12/11, B-052) Them candidate Copilot DA DO duoc (cache `logs/model_probe.json`):
    nang goi Copilot xong chi can chay `provider_probe.py --copilot`, lan do sau hoi dong
    tu co them phieu — khong sua `.env`, khong restart.
    """
    raw = str(getattr(cfg, "agent_council_models", "") or "")
    copilot_models = [m.strip() for m in raw.split(",") if m.strip()] or list(COUNCIL_MULTI_MODELS)
    copilot_models = _dedup_models(copilot_models + promote_copilot_candidates(cfg))
    antigravity_models = _antigravity_council_models(cfg)
    muse_models = _muse_council_models(cfg)
    muse_cli_models = _muse_cli_council_models(cfg)
    qwen_models = _qwen_council_models(cfg)
    qwencloud_models = _qwencloud_council_models(cfg)
    gemini_models = _gemini_council_models(cfg)
    local_models = _local_council_models(cfg)
    copilot_blocked = _provider_blocked("copilot", cfg)
    antigravity_blocked = _provider_blocked("antigravity", cfg)
    muse_blocked = _provider_blocked("muse", cfg)
    muse_cli_blocked = _provider_blocked("muse_cli", cfg)
    qwen_blocked = _provider_blocked("qwen", cfg)
    qwencloud_blocked = _provider_blocked("qwencloud", cfg)
    gemini_blocked = _provider_blocked("gemini", cfg)
    local_blocked = _provider_blocked("local", cfg)
    out: list = []
    if not copilot_blocked:
        out.extend(copilot_models)
    if not antigravity_blocked:
        out.extend(antigravity_models)
    if not muse_blocked:
        out.extend(muse_models)
    if not muse_cli_blocked:
        out.extend(muse_cli_models)
    if not qwen_blocked:
        out.extend(qwen_models)
    if not qwencloud_blocked:
        out.extend(qwencloud_models)
    if not gemini_blocked:
        out.extend(gemini_models)
    if not local_blocked:
        out.extend(local_models)
    # (13/10) Loc THEO TIEN TO lan cuoi: danh sach chung (`AGENT_COUNCIL_MODELS`) co the
    # -> goi gateway vo ich + sai bang chung "provider con lai lam 100%".
    blocked_provs = {"antigravity": antigravity_blocked,
                     "muse": muse_blocked, "muse_cli": muse_cli_blocked,
                     "qwen": qwen_blocked, "qwencloud": qwencloud_blocked,
                     "gemini": gemini_blocked,
                     "local": local_blocked}
    for pref, prov in _MODEL_PREFIX_PROVIDER:
        if blocked_provs.get(prov):
            out = [m for m in out if not str(m).startswith(pref)]
    if not out:
        # Ca 2 provider deu chan: van tra danh sach (KHONG loc) de vong lap khong crash —
        # dung nhu hop dong cu cua ham nay.
        import logging
        logging.getLogger("agents").warning(
            "COUNCIL: CA HAI provider deu bi chan -> hoi dong TAM DUNG.")
        out = list(copilot_models)
    elif copilot_blocked:
        import logging
        who = "Copilot"
        logging.getLogger("agents").warning(
            "COUNCIL: %s bi chan -> provider con lai lam 100%% (%d model).",
            who, len(out))
    return out


def _antigravity_council_models(cfg) -> list:
    """Model Antigravity CLI tham gia hoi dong."""
    raw = str(getattr(cfg, "agent_council_antigravity", "") or "").strip()
    if not raw:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("ANTIGRAVITY_SKIP_MODELS", "").split(",")
            if m.strip()}
    return _apply_skip(names, skip, ANTIGRAVITY_PREFIX)


def _apply_skip(names: list, skip: set, prefix: str) -> list:
    """Gan tien to cho ten model + loai theo danh sach SKIP — so khop CA 2 dang ten.

    (15/10) Loi that: `.env` ghi danh sach hoi dong KHONG tien to (`glm-5.3`) con danh
    sai => **danh sach SKIP khong co tac dung**: model da chet van duoc goi moi vong
    (ton thoi gian + rac journal). Nay so khop ca `m` lan `<prefix>+m`.
    """
    out: list = []
    for m in names:
        full = m if m.startswith(prefix) else prefix + m
        if m in skip or full in skip:
            continue
        out.append(full)
    return out


def _muse_council_models(cfg) -> list:
    """Model Muse (Meta Model API) tham gia hoi dong."""
    raw = str(getattr(cfg, "agent_council_muse", "") or "").strip()
    if not raw or not os.getenv("MUSE_API_KEY", "").strip():
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("MUSE_SKIP_MODELS", "").split(",") if m.strip()}
    return _apply_skip(names, skip, MUSE_PREFIX)


def _qwen_council_models(cfg) -> list:
    """Model Qwen Code CLI (headless `qwen -p`) tham gia hoi dong (08/10)."""
    raw = str(getattr(cfg, "agent_council_qwen", "") or "").strip()
    if not raw:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("QWEN_SKIP_MODELS", "").split(",") if m.strip()}
    return _apply_skip(names, skip, QWEN_PREFIX)


def _qwencloud_council_models(cfg) -> list:
    """QwenCloud hosted API; do not activate without a model, endpoint and key."""
    raw = str(getattr(cfg, "agent_council_qwencloud", "") or "").strip()
    base = str(getattr(cfg, "agent_qwencloud_base_url", "") or "").strip()
    key = str(getattr(cfg, "agent_qwencloud_api_key", "") or "").strip()
    if not raw or not base or not key:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("QWENCLOUD_SKIP_MODELS", "").split(",")
            if m.strip()}
    return _apply_skip(names, skip, QWENCLOUD_PREFIX)


def _gemini_council_models(cfg) -> list:
    """Google Gemini hosted API (AI Studio / Vertex AI ADC); inactive without model+endpoint+key."""
    raw = str(getattr(cfg, "agent_council_gemini", "") or "").strip()
    base = str(getattr(cfg, "agent_gemini_base_url", GEMINI_OPENAI_BASE_URL) or "").strip()
    use_adc = bool(getattr(cfg, "agent_gemini_use_adc", False))
    key = _resolve_gemini_bearer(str(getattr(cfg, "agent_gemini_api_key", "") or ""),
                                 use_adc=use_adc)
    if not raw or not base or not key:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip_raw = (str(getattr(cfg, "gemini_skip_models", "") or "")
                or os.getenv("GEMINI_SKIP_MODELS", ""))
    skip = {m.strip() for m in skip_raw.split(",") if m.strip()}
    return _apply_skip(names, skip, GEMINI_PREFIX)


def _muse_cli_council_models(cfg) -> list:
    """Model Muse Code CLI (headless `muse exec`) tham gia hoi dong (08/10).

    Can 1 lan `muse login` hoac META_API_KEY; chua co credential -> vote fail-open.
    """
    raw = str(getattr(cfg, "agent_council_muse_cli", "") or "").strip()
    if not raw:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("MUSE_CLI_SKIP_MODELS", "").split(",")
            if m.strip()}
    return _apply_skip(names, skip, MUSE_CLI_PREFIX)


def _local_council_models(cfg) -> list:
    """(08/10) Model LOCAL mien phi (Ollama/vLLM/llama.cpp) — kieu "NPU: $0, private".

    Dung lai OpenAICompatProvider co san: chi can AGENT_LOCAL_BASE_URL tro toi server
    local (vd Ollama http://127.0.0.1:11434/v1). Khong co base_url -> tat (an toan).
    """
    raw = str(getattr(cfg, "agent_council_local", "") or "").strip()
    base = str(getattr(cfg, "agent_local_base_url", "") or "").strip()
    if not raw or not base:
        return []
    names = [m.strip() for m in raw.split(",") if m.strip()]
    skip = {m.strip() for m in os.getenv("LOCAL_SKIP_MODELS", "").split(",") if m.strip()}
    return _apply_skip(names, skip, LOCAL_PREFIX)


def _skipped_council_models(cfg) -> list:
    """Model co trong cau hinh hoi dong nhung bi danh sach SKIP loai -> [(model, env)].

    doc cau hinh => model do khong bao gio vao `decisions` => khong vao `abstained` =>
    **bien mat im lang** (dung lop loi da lam hoi dong "im lang" 48h: `votes` rong +
    `abstained` rong, khong ai biet vi sao thieu phieu). Nay chung duoc ghi ro ra.
    """
    out: list = []
    groups = ((getattr(cfg, "agent_council_antigravity", ""),
               "ANTIGRAVITY_SKIP_MODELS", ANTIGRAVITY_PREFIX),
              (getattr(cfg, "agent_council_qwencloud", ""),
               "QWENCLOUD_SKIP_MODELS", QWENCLOUD_PREFIX),
              (getattr(cfg, "agent_council_gemini", ""),
               "GEMINI_SKIP_MODELS", GEMINI_PREFIX),
              (getattr(cfg, "agent_council_local", ""), "LOCAL_SKIP_MODELS", LOCAL_PREFIX),
              (getattr(cfg, "agent_council_qwen", ""), "QWEN_SKIP_MODELS", QWEN_PREFIX),
              (getattr(cfg, "agent_council_muse", ""), "MUSE_SKIP_MODELS", MUSE_PREFIX),
              (getattr(cfg, "agent_council_muse_cli", ""), "MUSE_CLI_SKIP_MODELS",
               MUSE_CLI_PREFIX))
    for raw, env, prefix in groups:
        raw = str(raw or "").strip()
        if not raw or raw.lower() == "all":
            continue                      # "all" = doc catalog: khong liet ke truoc duoc
        skip = {m.strip() for m in os.getenv(env, "").split(",") if m.strip()}
        for m in (x.strip() for x in raw.split(",") if x.strip()):
            full = m if m.startswith(prefix) else prefix + m
            # (danh sach SKIP thuc te dung dang co tien to) — truoc day chi so 1 dang nen
            # model bi bo qua van khong duoc liet ke ra.
            if m in skip or full in skip:
                out.append((full, env))
    return out


def _is_antigravity_model(m: str) -> bool:
    return str(m).startswith(ANTIGRAVITY_PREFIX)


def _provider_groups(decisions: dict, cfg=None) -> tuple:
    """Nhom model theo provider: ((models, tag), ...) — dung chung cho exhaust/recover.

    Khi copilot khong con bi chan (vd sau moc AGENT_COUNCIL_COPILOT_UNTIL), tach rieng
    `antigravity/*` thanh nhom `antigravity` de loi cua no khong khoa nham Copilot.
    """
    separate_ag = not _provider_blocked("copilot", cfg)
    ag = [m for m in decisions if _is_antigravity_model(m)] if separate_ag else []
    mu = [m for m in decisions if _is_muse_model(m)]
    mc = [m for m in decisions if _is_muse_cli_model(m)]
    qu = [m for m in decisions if _is_qwen_model(m)]
    qwc = [m for m in decisions if _is_qwencloud_model(m)]
    gm = [m for m in decisions if _is_gemini_model(m)]
    lo = [m for m in decisions if _is_local_model(m)]
    co = [m for m in decisions if (not separate_ag or not _is_antigravity_model(m))
            and not _is_muse_model(m)
            and not _is_muse_cli_model(m) and not _is_qwen_model(m)
            and not _is_qwencloud_model(m) and not _is_gemini_model(m)
            and not _is_local_model(m)]
    groups = [(mu, "muse"), (mc, "muse_cli"), (qu, "qwen"),
              (qwc, "qwencloud"), (gm, "gemini"), (lo, "local"), (co, "copilot")]
    if separate_ag:
        groups.insert(0, (ag, "antigravity"))
    return tuple(groups)


_BILLING_HINTS = ("402", "payment required", "quota exceeded", "insufficient", "billing",
                  "credit")


def _billing_error(decisions: dict, models: list) -> str:
    """Dau hieu LOI THANH TOAN/HET CREDIT trong phieu abstain? -> chuoi khop dau tien.

    5 model moi vong roi tat ca deu abstain, va `pause` 30 phut vo nghia (loi thanh toan
    KHONG tu het). Nen chan DAI + bao nguoi van hanh biet dung viec can lam.
    """
    for m in models:
        note = str(getattr(decisions.get(m), "note", "") or "").lower()
        for h in _BILLING_HINTS:
            if h in note:
                return h
    return ""


def _seat_call_failed(decisions: dict, models: list) -> bool:
    """(09/12, B-084) Phieu abstain vi LOI GOI provider (khong phai NO_OPINION that)?

    Provider **1 seat** (vd `qwencloud/qwen3.8-27b`) truoc day KHONG bao gio bi danh dau
    exhausted vi guard `len(models) < 2` — hop ly khi model chi "khong co y kien" that,
    nhung SAI khi abstain do loi goi (401/403/timeout/CLI chet): seat do chet that ma
    van nam mai trong roster, bien mat im lang (hoi dong khai 5 model nhung chi 4 phieu).
    Chi nhan dien qua dau hieu LOI GOI that (`AgentLayer.vote` / `_run_round` ghi),
    khong suy doan tu van ban tu do cua model.
    """
    for m in models:
        note = str(getattr(decisions.get(m), "note", "") or "").lower()
        if "loi provider:" in note or "loi luong:" in note:
            return True
    return False


def _mark_provider_exhausted(decisions: dict, log=None, cfg=None) -> None:
    """(05/10) Toan bo model CUNG provider deu abstain -> danh dau provider 'exhausted'.

    (08/10) Thay vi block HAN den khi restart: lan dau chi PAUSE `agent_provider_pause_sec`
    (mac dinh 30 phut) roi tu mo lai; neu exhausted lai TRONG CUNG session -> block han.

    (09/12, B-084) Provider 1 seat van bi danh dau NEU abstain do LOI GOI that
    (xem `_seat_call_failed`); abstain that su cua 1 model thi van bo qua nhu cu.
    """
    pause_sec = _f(getattr(cfg, "agent_provider_pause_sec", 1800.0), 1800.0)
    for models, tag in _provider_groups(decisions, cfg=cfg):
        if len(models) < 2 and not _seat_call_failed(decisions, models):
            continue
        if _PROVIDER_BLOCKED.get(tag):
            continue
        all_abst = all(
            str(getattr(decisions.get(m), "action", "?")) not in ("ALLOW", "VETO")
            for m in models)
        if all_abst:
            hint = _billing_error(decisions, models)
            if hint:
                # Loi thanh toan/het credit: cho DAI (khong tu het) + noi ro viec can lam.
                bill_sec = _f(getattr(cfg, "agent_provider_billing_pause_sec", 43200.0), 43200.0)
                _PROVIDER_BLOCKED[tag] = f"pause:{time.time() + max(60.0, bill_sec)}"
                if log:
                    log.error("COUNCIL: provider '%s' loi THANH TOAN/HET CREDIT (%s) -> chan %d gio. "
                              "NGUOI VAN HANH: nap credit hoac doi provider "
                              "(AGENT_PROVIDER).",
                              tag, hint, int(max(60.0, bill_sec) // 3600))
                continue
            if _PROVIDER_PAUSED_BEFORE.get(tag):
                _PROVIDER_BLOCKED[tag] = True
                _PROVIDER_PAUSED_BEFORE.pop(tag, None)
            else:
                _PROVIDER_BLOCKED[tag] = f"pause:{time.time() + max(0.0, pause_sec)}"
                _PROVIDER_PAUSED_BEFORE[tag] = True
            if log:
                log.warning("COUNCIL: %d/%d model %s deu abstain -> provider '%s' bi chan (%s).",
                            len(models), len(models), tag, tag,
                            "session" if _PROVIDER_BLOCKED[tag] is True else "pause")


def _provider_recovering(decisions: dict, cfg=None) -> None:
    """(08/10) Provider co it nhat 1 phieu hop le -> xoa dau pause truoc do."""
    for models, tag in _provider_groups(decisions, cfg=cfg):
        if any(str(getattr(decisions.get(m), "action", "")) in ("ALLOW", "VETO")
               for m in models):
            _PROVIDER_PAUSED_BEFORE.pop(tag, None)


# ---- (05/10) TIER MOTEL + DO KHO: de -> model rẻ/nhanh, kho -> model thong minh ----

_MODEL_TIER_HARD = ("pro", "r1", "max", "ultra", "reasoning", "sonnet-5.5", "sonnet-5",
                    "terra", "k3", "plus", "spark")
_MODEL_TIER_LITE = ("flash", "lite", "mini", "haiku", "tiny", "smol", "nano", "m2")


def model_tier(name: str) -> str:
    """Phan loai model theo ten -> 'lite' / 'core' / 'hard'.

    - lite: flash/lite/mini/haiku... (re, nhanh, cho van de de)
    - hard: pro/max/ultra/plus/sonnet... (thong minh, cho van de kho)
    - core: con lai (can bang)
    """
    n = str(name or "").lower()
    if any(k in n for k in _MODEL_TIER_LITE):
        return "lite"
    if any(k in n for k in _MODEL_TIER_HARD):
        return "hard"
    return "core"


def council_difficulty(payload: dict) -> tuple:
    """Cham do kho cua 1 van de can hoi dong (0..1) + ly do.

    Kho khi: RSI cuc doan, ATR cao, tin tieu cuc manh, khan cap vi mo, alpha mong
    (signal yeu), hoac bien dong thanh khoan bat thuong. De khi nguoc lai.
    Tra (score, reasons).
    """
    feats = dict(payload or {})
    score, reasons = 0.0, []
    rsi = _f(feats.get("rsi"), 50.0)
    atr = _f(feats.get("atr_pct"), 0.0)
    news = _f(feats.get("news_score"), 0.0)
    alpha = _f(feats.get("alpha"), 0.0)
    urg = _i(feats.get("urgent_bearish"), 0)
    vr = _f(feats.get("vol_ratio"), 1.0)

    if 20 <= rsi <= 80:
        pass
    elif rsi < 20 or rsi > 80:
        score += 0.30; reasons.append(f"RSI cuc doan {rsi:.0f}")
    else:
        score += 0.15; reasons.append(f"RSI lech {rsi:.0f}")
    if atr >= 0.05:
        score += 0.25; reasons.append(f"ATR {atr:.1%} bien dong lon")
    if news <= -0.4:
        score += 0.25; reasons.append(f"tin tieu cuc {news:+.2f}")
    if urg >= 10:
        score += 0.20; reasons.append(f"{urg} tin khan cap")
    if abs(alpha) < 0.06:
        score += 0.15; reasons.append(f"alpha {alpha:+.3f} mong (tin hieu yeu)")
    if vr < 0.5 or vr > 3.0:
        score += 0.10; reasons.append(f"vol_ratio {vr:.2f} bat thuong")
    return round(min(1.0, score), 2), reasons


def _tier_for(score: float) -> str:
    """0..0.33 -> lite; 0.34..0.66 -> core; >0.66 -> hard."""
    return "lite" if score < 0.34 else ("core" if score < 0.67 else "hard")


def _is_ignored(name: str, ignore) -> bool:
    """Ten model co nam trong danh sach IGNORE khong (khop ca dang co/khong tien to)."""
    n = str(name or "")
    return any(n == i or n.endswith("/" + i) or i.endswith("/" + n)
               for i in (ignore or ()) if str(i).strip())


def _council_models_by_tier(cfg, tier: str) -> list:
    """Chon model theo do kho.

    - tier 'hard'  -> tat ca model (lite + core + hard): van de kho can nhieu nhat tri tue
    - tier 'core'  -> lite + core (bo qua hard): tiet kiem ngay sach ma van du kha nang
    - tier 'lite'  -> chi model lite (flash/mini...): van de de, xu ly nhanh + re
    Tra danh sach model; rong -> toi uu nhat co the (khong bao gio treo).

    dang lam duoc phieu deu bi xep `hard`** (ten chua `pro`/`max`/`plus`) => tier lite chi
    con model LOCAL — ma local nam trong `AGENT_COUNCIL_IGNORE` => `_tally` loc di =>
    **0 phieu** ("hoi dong 1 model: 0A / 0V (hoa 0: -)"). Do that o LIVE 16/10 (round 248):
    hoi dong IM LANG tren duong vao lenh vi phan lon setup co do kho thap -> tier lite.
    Nay: loai model bi IGNORE **truoc** khi chon, va neu con < 2 model thi mo rong dan.
    """
    all_models = _council_models(cfg)
    if tier == "hard":
        return all_models
    ign = _ignored_models(cfg)
    tiers = {m: model_tier(m) for m in all_models}
    if tier == "core":
        picked = [m for m, t in tiers.items() if t in ("lite", "core")]
    else:  # lite
        picked = [m for m, t in tiers.items() if t == "lite"]
    picked = [m for m in picked if not _is_ignored(m, ign)]
    # fallback: neu tier do qua it model -> mo rong dan len (tranh hoi dong rong/treo)
    if len(picked) < 2:
        picked = [m for m, t in tiers.items()
                  if t in ("lite", "core") and not _is_ignored(m, ign)]
    if len(picked) < 2:
        picked = [m for m in all_models if not _is_ignored(m, ign)]
    if not picked:
        picked = all_models
    return picked


class _CfgOverride:
    """Nhin xuyen qua 1 cfg goc, ghi de vai thuoc tinh — KHONG sua cfg that (Settings
    thuong la frozen dataclass). Dung de "tang ngan sach" chi cho 1 lan goi lai."""

    def __init__(self, base, **overrides):
        self._base = base
        self._overrides = overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._base, name)


def _ignored_models(cfg=None) -> set:
    """Model bi LOAI khoi phieu hoi dong (van ghi journal de con do luong).

    (15/10) Bang chung: `python tools/council_eval.py --hours 336` do duoc
    `local/llama3.2-3b-local` value_r = **-1.303** (VETO lenh thang +0.246R, ALLOW lenh
    thua -1.057R) — phieu cua no lam NGUOC ket qua. Y tuong quorum cua ruflo (loai nut
    Byzantine) + ky luat autoharness (khong xoa, chi khong tinh): danh sach nay TAT DINH
    va cong khai trong `.env` (`AGENT_COUNCIL_IGNORE`), khong de AI tu quyet.
    """
    raw = str(getattr(cfg, "agent_council_ignore", "") or "")
    return {m.strip() for m in raw.split(",") if m.strip()}


def _filter_ignored(decisions: dict, ignore) -> dict:
    """Bo cac model trong `ignore`. Khop ca ten co/khong tien to provider."""
    ign = {str(i) for i in (ignore or ()) if str(i).strip()}
    if not ign or not decisions:
        return decisions
    out = {}
    for m, d in decisions.items():
        name = str(m)
        if any(name == i or name.endswith("/" + i) or i.endswith("/" + name) for i in ign):
            continue
        out[m] = d
    return out


def multi_model_council(cfg, payload: dict, role: str = "critic", log=None,
                        models: list | None = None, provider_factory=None) -> dict:
    """HOI DONG NHIEU MODEL THAT chay SONG SONG + DEBATE 2 VONG (05/10).

    (05/10) DEBATE 2 VONG: vong 1 vote mu -> tong hop -> vong 2 moi agent thay y kien
    cua nhau (peer tally + top reasons) -> vote lai. Chi chay vong 2 khi co y nghia:
    (a) hoa phieu, hoac (b) chia re (cach biet VETO-ALLOW <=2 phieu). COUNCIL_ROUNDS
    trong .env (mac dinh 2). Dat 1 de tat.

    (05/10) TIER MOTEL LENH THEO DO KHO: de -> nang so token bang model lite (flash/
    mini...); kho -> dung model PRO/max de xu ly. Khoi dau bang tier theo
    `council_difficulty()` (RSI/ATR/news/urgent/alpha/vol). Van de de chi dung model
    re de tiet kiem; van de kho dung toan bo model thong minh nhat. Neu vong dau
    chia re/hoa -> tu NANG CAP tier (lite->core->hard) roi vote lai voi nhieu model hon.
    """
    if not bool(getattr(cfg, "agents_enabled", False)):
        return {"votes": {}, "abstained": [], "action": "NO_OPINION",
               "confidence": 0.0, "why": "agents_enabled=false"}
    # (05/10) Cham do kho -> chon tier motel phu hop (chi khi caller khong truyen `models`)
    diff_score, diff_reasons = (0.0, [])
    if models is None:
        diff_score, diff_reasons = council_difficulty(payload)
        start_tier = _tier_for(diff_score)
    else:
        start_tier = "hard"
    names = list(models) if models else _council_models_by_tier(cfg, start_tier)
    names = names or _council_models(cfg)             # fallback: khong bao gio rong
    # (08/10) ROUTING theo bang quyet dinh "latency/cost/scale" (hoc tu anh kien truc):
    #  - URGENT (tin khan cap >= AGENT_URGENT_MIN): dung AGENT_COUNCIL_URGENT (model do
    #    tre thap, kieu LPU) de quyet nhanh.
    #  - SINGLE (do kho <= AGENT_COUNCIL_SINGLE_BELOW): chi hoi 1 model (kieu
    #    "SINGLE LLM CALL: $ LOW") thay vi ca hoi dong -> tiet kiem quota.
    if models is None:
        urgent_models = [m.strip() for m in
                         str(getattr(cfg, "agent_council_urgent", "") or "").split(",")
                         if m.strip()]
        urgent_min = _i(getattr(cfg, "agent_urgent_min", 10))
        if urgent_models and _i((payload or {}).get("urgent_bearish")) >= urgent_min:
            start_tier = "urgent"
            names = urgent_models
            if log:
                log.info("COUNCIL URGENT: %s tin khan cap >= %d -> dung %d model do tre thap.",
                         (payload or {}).get("urgent_bearish"), urgent_min, len(names))
        else:
            single_below = _f(getattr(cfg, "agent_council_single_below", 0.0), 0.0)
            if single_below > 0 and diff_score <= single_below and len(names) > 1:
                start_tier = "single"
                names = names[:1]
                if log:
                    log.info("COUNCIL SINGLE: do kho %.2f <= %.2f -> chi hoi 1 model (%s).",
                             diff_score, single_below, names[0])
    if log and start_tier != "hard" and models is None:
        log.info("COUNCIL: do kho %.2f (%s) -> tier '%s' (%d model).",
                 diff_score, "; ".join(diff_reasons) or "de", start_tier, len(names))
    # (08/10) DEDUP ALIAS + TRAN CHI PHI THEO VONG + FALLBACK CHAIN -------------------
    names = _dedup_models(names)
    est_tokens = max(200, _i(getattr(cfg, "agent_max_prompt_tokens", 1200)))
    def _est_cost(m: str) -> float:
        return cost_usd(m, est_tokens, _output_token_cap(cfg, m))

    round_cap = _f(getattr(cfg, "agent_round_budget_usd", 0.0), 0.0)
    round_est = round(sum(_est_cost(m) for m in names), 6)
    rb_info = {"cap_usd": round_cap, "est_usd": round_est, "trimmed": False}
    if round_cap > 0 and round_est > round_cap:
        # Tran theo vong: chi hoi nhung model RE NHAT nam trong cap (luon >= 1 model).
        ordered = sorted(names, key=_est_cost)
        keep: list = []
        acc = 0.0
        for m in ordered:
            c = _est_cost(m)
            if keep and acc + c > round_cap:
                break
            keep.append(m)
            acc += c
        if keep:
            rb_info["trimmed"] = len(keep) < len(ordered)
            names = keep
            rb_info["est_usd"] = round(acc, 6)
        if rb_info["trimmed"] and log:
            log.info("COUNCIL: tran $%.4f/vong -> chi hoi %d/%d model (est $%.4f).",
                     round_cap, len(keep), len(ordered), acc)
    chains = _fallback_chains(names, cfg)
    bin_path = str(getattr(cfg, "agent_copilot_bin", "copilot") or "copilot")
    args = _split_cmd(getattr(cfg, "agent_copilot_args", "")) or None
    qw_bin = str(getattr(cfg, "agent_qwen_bin", "qwen") or "qwen")
    qw_args = _split_cmd(getattr(cfg, "agent_qwen_args", "")) or None
    mc_bin = str(getattr(cfg, "agent_muse_cli_bin", "muse") or "muse")
    mc_args = _split_cmd(getattr(cfg, "agent_muse_cli_args", "")) or None
    qwc_key = str(getattr(cfg, "agent_qwencloud_api_key", "") or "")
    qwc_base = str(getattr(cfg, "agent_qwencloud_base_url", "") or "")
    qwc_max_tokens = _i(getattr(cfg, "agent_qwencloud_max_tokens", 512), 512)
    qwc_reasoning = str(getattr(cfg, "agent_qwencloud_reasoning_effort", "medium") or "medium")
    gm_key = str(getattr(cfg, "agent_gemini_api_key", "") or "")
    gm_base = str(getattr(cfg, "agent_gemini_base_url", GEMINI_OPENAI_BASE_URL)
                  or GEMINI_OPENAI_BASE_URL)
    gm_max_tokens = _i(getattr(cfg, "agent_gemini_max_tokens", 1024), 1024)
    gm_reasoning = str(getattr(cfg, "agent_gemini_reasoning_effort", "low") or "low")
    gm_use_adc = bool(getattr(cfg, "agent_gemini_use_adc", False))
    lo_base = str(getattr(cfg, "agent_local_base_url", "") or "")
    lo_key = str(getattr(cfg, "agent_local_api_key", "") or "local")
    make_provider = provider_factory or (
        lambda m: (AntigravityCliProvider(
                       model=m,
                       bin_path=str(getattr(cfg, "agent_antigravity_bin", "agy") or "agy"))
                   if m.startswith(ANTIGRAVITY_PREFIX)
                   else QwenCloudProvider(
                       model=m[len(QWENCLOUD_PREFIX):], api_key=qwc_key,
                       base_url=qwc_base, max_tokens=qwc_max_tokens,
                       reasoning_effort=qwc_reasoning)
                   if m.startswith(QWENCLOUD_PREFIX)
                   else GeminiApiProvider(
                       model=m[len(GEMINI_PREFIX):], api_key=gm_key,
                       base_url=gm_base, max_tokens=gm_max_tokens,
                       reasoning_effort=gm_reasoning, use_adc=gm_use_adc)
                   if m.startswith(GEMINI_PREFIX)
                   else MuseProvider(model=m) if m.startswith(MUSE_PREFIX)
                   else MuseCliProvider(model=m, bin_path=mc_bin, args=mc_args)
                   if m.startswith(MUSE_CLI_PREFIX)
                   else QwenCliProvider(model=m, bin_path=qw_bin, args=qw_args)
                   if m.startswith(QWEN_PREFIX)
                   else OpenAICompatProvider(model=m[len(LOCAL_PREFIX):],
                                             base_url=lo_base, api_key=lo_key,
                                             json_mode=True)
                   if m.startswith(LOCAL_PREFIX)
                   else CopilotCliProvider(model=m, bin_path=bin_path, args=args)))
    state_path = str(getattr(cfg, "agent_state_path", STATE_PATH) or STATE_PATH)
    max_rounds = max(1, int(getattr(cfg, "council_rounds", 2) or 2))
    escalated = False
    debated = False

    all_council_n = max(len(names), len(_council_models(cfg)))
    council_call_budget = HG.DecisionCallBudget(
        max_calls=_i(getattr(cfg, "agent_council_max_loops", max(24, all_council_n * 4)),
                     max(24, all_council_n * 4)))

    def _run_round(ask: list, round_cfg, budget, round_payload=None) -> dict:
        def _one(name: str) -> Decision:
            prov_tag = name.split("/", 1)[0] if "/" in name else "copilot"
            entered, gate_why = _STUCK_GATE.try_enter(prov_tag)
            if not entered:
                return Decision(role=role, agent=f"{role}_agent", action="NO_OPINION",
                                model=name, provider=prov_tag, note=gate_why[:120],
                                ts=time.time())
            dec = Decision(role=role, agent=f"{role}_agent", action="NO_OPINION", ts=time.time())
            try:
                m_cfg = _CfgOverride(round_cfg,
                                     agent_timeout_sec=_timeout_for_model(round_cfg, name))
                member = AgentLayer(m_cfg, provider=make_provider(name), budget=budget, log=log)
                dec = member.vote(role, round_payload or payload, call_budget=council_call_budget)
                if dec.action in ("ALLOW", "VETO"):
                    return dec
                for fb in chains.get(name, []):
                    fb_member = AgentLayer(round_cfg, provider=make_provider(fb),
                                           budget=budget, log=log)
                    d2 = fb_member.vote(role, round_payload or payload,
                                        call_budget=council_call_budget)
                    if d2.action in ("ALLOW", "VETO"):
                        d2.note = str(d2.note or "") + f" (fallback {name}->{fb})"
                        dec = d2
                        return d2
                    dec = d2
                return dec
            finally:
                _STUCK_GATE.leave(
                    prov_tag, timed_out=("timeout" in str(getattr(dec, "note", "")).lower()))
        out: dict = {}
        with _fut.ThreadPoolExecutor(max_workers=max(1, len(ask))) as pool:
            futs = {pool.submit(_one, name): name for name in ask}
            for fut_ in _fut.as_completed(futs):
                name = futs[fut_]
                try:
                    out[name] = fut_.result()
                except Exception as e:  # noqa: BLE001 — 1 model loi khong duoc lam hong ca hoi dong
                    out[name] = Decision(role=role, agent=f"{role}_agent", action="NO_OPINION",
                                        note=f"loi luong: {str(e)[:100]}", ts=time.time())
        return out

    budget = AgentBudget(
        path=state_path, daily_calls=_i(getattr(cfg, "agent_daily_calls", 200)),
        daily_budget_usd=_f(getattr(cfg, "agent_daily_budget_usd", 1.0), 1.0),
        max_errors=_i(getattr(cfg, "agent_max_errors", 5)))
    decisions = _run_round(names, cfg, budget)
    _mark_provider_exhausted(decisions, log, cfg)     # (05/10) provider het -> pause/block
    _provider_recovering(decisions, cfg=cfg)          # (08/10) hoat dong lai -> xoa dau pause

    def _tally(decs: dict) -> tuple:
        # (15/10) Loai model co value_r <= 0 (xem `_ignored_models`): phieu cua chung
        # van duoc ghi journal de `tools/council_eval.py` do tiep, nhung KHONG tinh vao
        # ket qua hoi dong.
        decs = _filter_ignored(decs, _ignored_models(cfg))
        abst = sorted(m for m, d in decs.items() if d.action not in ("ALLOW", "VETO"))
        vts = {m: d for m, d in decs.items() if d.action in ("ALLOW", "VETO")}
        na = sum(1 for d in vts.values() if d.action == "ALLOW")
        nv = sum(1 for d in vts.values() if d.action == "VETO")
        act = "VETO" if nv > na else ("ALLOW" if na > nv else "NO_OPINION")
        return abst, vts, na, nv, act

    abstained, votes, n_allow, n_veto, action = _tally(decisions)
    escalated = False
    hard_ratio = _f(getattr(cfg, "agent_hard_abstain_ratio", 0.3), 0.3)
    is_hard = action == "NO_OPINION" or (abstained and len(abstained) / len(names) >= hard_ratio)
    if is_hard and bool(getattr(cfg, "agent_budget_adaptive", True)) and abstained:
        escalated = True
        hard_cfg = _CfgOverride(
            cfg, agent_timeout_sec=_f(getattr(cfg, "agent_timeout_sec_hard", 240.0), 240.0))
        hard_budget = AgentBudget(
            path=state_path, daily_calls=_i(getattr(cfg, "agent_daily_calls_hard", 2000)),
            daily_budget_usd=_f(getattr(cfg, "agent_daily_budget_usd_hard", 1000.0), 1000.0),
            max_errors=_i(getattr(cfg, "agent_max_errors", 5)))
        retry = _run_round(abstained, hard_cfg, hard_budget)
        decisions.update(retry)
        abstained, votes, n_allow, n_veto, action = _tally(decisions)

    # (05/10) DEBATE VONG 2 + NANG TIER: hoi lai voi peer context + them model thong minh hon
    is_split = (n_allow and n_veto and abs(n_allow - n_veto) <= 2)
    tier_upgraded = False
    if max_rounds >= 2 and abstained and start_tier != "single" \
            and (action == "NO_OPINION" or is_split):
        peer_lines = []
        for d in list(votes.values())[:8]:
            a = str(d.action); n = str(getattr(d, "agent", "?"))[:22]
            rs = [str(r)[:70] for r in list(getattr(d, "reasons", []) or [])[:1] if r]
            if rs:
                peer_lines.append(f"[{a}] {n}: {rs[0]}")
        peer, peer_dropped = HG.elide_middle_ex(
            f"Vong 1: {n_allow}A / {n_veto}V (hoa={len(abstained)}). " + ". ".join(peer_lines[:15]),
            2000,
            marker="...(cat bot)...",
        )
        r2 = dict(payload or {}); r2["peer_votes"] = peer; r2["role"] = role
        if peer_dropped:
            r2["_peer_elided_chars"] = int(peer_dropped)
        debated = True
        # (05/10) Nang cap tier khi can: hoi THEM nhung model o tier cao hon chua duoc hoi
        upgrade: list = []
        if start_tier in ("lite", "core"):
            next_tier = "core" if start_tier == "lite" else "hard"
            all_m = _council_models(cfg)
            upgraded_names = _council_models_by_tier(cfg, next_tier)
            already = set(names) | set(decisions.keys())
            upgrade = [m for m in upgraded_names if m not in already]
            if upgrade:
                tier_upgraded = True
        ask2 = sorted(set(abstained) | set(upgrade))
        if tier_upgraded and log:
            log.info("COUNCIL nang tier %s->%s: them %d model thong minh hon",
                     start_tier, next_tier, len(upgrade))
        if log:
            log.info("COUNCIL debate v2: %dA/%dV (hoa=%d) -> hoi lai %d model",
                     n_allow, n_veto, len(abstained), len(ask2))
        r2d = _run_round(ask2, cfg, budget, r2)
        decisions.update(r2d)
        abstained, votes, n_allow, n_veto, action = _tally(decisions)

    stage = (" [ngan sach]" if escalated else "") + (" [2 vong]" if debated else "") \
        + (" [tier-up]" if tier_upgraded else "")
    # (15/10) Model bi danh sach SKIP loai: ghi vao `abstained` (de `--council-health` va
    # journal dem du) + kem LY DO rieng. CO Y tinh SAU khi da xong cac vong: khong de chung
    # lot vao `abstained` som (se bi hoi lai o vong ngan sach/debate -> goi model da chet).
    skipped = {m: env for m, env in _skipped_council_models(cfg) if m not in decisions}
    if skipped and log:
        log.info("COUNCIL: bo qua %d model theo danh sach SKIP: %s", len(skipped),
                 ", ".join("%s (%s)" % (m, e) for m, e in list(skipped.items())[:6]))
    why = (f"hoi dong {len(names)} model: {n_allow}A / {n_veto}V "
           f"(hoa {len(abstained)}: {', '.join(abstained) or '-'})"
           + stage)
    conf = (sum(float(d.confidence or 0.0) for d in votes.values()) / len(votes)) if votes else 0.0
    if log:
        log.info("MULTI-MODEL COUNCIL role=%s -> %s (%.2f) [%s]", role, action, conf, why)
    return {"votes": {m: d.to_dict() for m, d in votes.items()},
           "abstained": sorted(set(abstained) | set(skipped)), "skipped": skipped,
           # (24/12, B-111) Vi sao tung model im lang: hoi dong nen khong co log nen can doc duoc o day.
           "abstain_why": {m: str(decisions[m].note or "")[:160] for m in abstained if m in decisions},
           "action": action, "confidence": round(conf, 2),
           "why": why, "escalated": escalated, "debated": debated,
           "difficulty": diff_score, "start_tier": start_tier,
           "tier_upgraded": tier_upgraded,
           "round_budget": rb_info, "fallback_chains": chains}


def veto_decision(cfg, layer, payload: dict) -> dict:
    """Phase 4 (opt-in): xin y kien DONG BO de chan 1 lenh sap mo.

    CHI duoc goi khi: agents_veto_enabled=true VA agent_authority da cap quyen.
    Thu tu uu tien: agents_council_multi_model=true -> HOI DONG NHIEU MODEL THAT
    (multi_model_council, khong chon 1 model dai dien); agents_council=true -> hoi
    dong 1 model 2 vong + chu toa (council_decision); con lai -> 1 phieu 'critic'.
    Tra {"block": bool, "decision": dict}. Loi/khong chac chan -> block=False
    (fail-open: quyen veto khong duoc phep lam bot bo lo co hoi vi loi ky thuat).
    """
    try:
        if bool(getattr(cfg, "agents_council_multi_model", False)):
            res = multi_model_council(cfg, payload, role="critic", log=getattr(layer, "log", None))
            action = str(res.get("action") or "NO_OPINION").upper()
            conf = float(res.get("confidence") or 0.0)
            info = {"role": "council_multi_model", "agent": "council_multi_model",
                    "action": action, "confidence": round(conf, 3),
                    "reasons": [str(res.get("why") or "")], "risk_flags": [],
                    "provider": "multi_model_council",
                    "model": ",".join(sorted(res.get("votes") or {})),
                    "shadow": bool(getattr(cfg, "agents_shadow", True)), "cache_hit": False,
                    "latency_ms": 0.0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
                    "ts": time.time(), "note": str(res.get("why") or ""), "raw_text": "",
                    "multi_model": True, "votes": res.get("votes"),
                    "abstained": res.get("abstained"), "final_action": action,
                    "final_confidence": round(conf, 3)}
        elif bool(getattr(cfg, "agents_council", False)):
            res = council_decision(layer, payload)
            dec = (res.get("stages") or {}).get("arbiter")
            action = str(res.get("action") or "NO_OPINION").upper()
            conf = float(res.get("confidence") or 0.0)
            info = dict(getattr(dec, "to_dict", lambda: {})() or {})
            info.update({"council": True, "consensus": res.get("consensus"),
                         "why": res.get("why"), "final_action": action,
                         "final_confidence": round(conf, 3)})
        else:
            dec = layer.vote("critic", payload)
            action = str(dec.action).upper()
            conf = float(dec.confidence or 0.0)
            info = dec.to_dict()
    except Exception as e:  # noqa: BLE001
        return {"block": False, "decision": {"error": str(e)[:120]}}
    min_conf = _f(getattr(cfg, "agent_veto_min_conf", 0.7), 0.7)
    block = (action == "VETO" and conf >= min_conf)
    return {"block": bool(block), "decision": info, "min_conf": min_conf}


def reflect_payload(digest: dict, blocked=()) -> dict:
    """Payload cho agent reflect: bang hieu qua theo strategy (da la so lieu tat dinh)."""
    d = dict(digest or {})
    d["role"] = "reflect"
    d["current_block"] = [str(x) for x in (blocked or d.get("current_block") or [])]
    return d


def run_reflection(cfg=None, layer=None, log=None, journal: str = JOURNAL_PATH,
                   proposals_path: str = PROPOSALS_PATH, save: bool = True,
                   *, digest_override: dict | None = None) -> dict:
    """Phase 3: agent phan tich hieu qua -> de xuat -> GATE TAT DINH -> ghi file.

    KHONG BAO GIO tu ap dung cau hinh: `save=True` chi GHI de xuat ACCEPTED vao
    `logs/agent_proposals.jsonl`; doi cau hinh van la buoc rieng cua nguoi
    (`python agents.py --apply <id> --yes`).
    """
    blocked = tuple(getattr(cfg, "strategy_block", ()) or ())
    digest = digest_override if digest_override is not None else build_digest(journal, blocked=blocked)
    try:
        import prompt_guard as _PG
        _cdig, _find = _PG.sanitize_payload(digest)
        if _PG.has_injection_findings(_find):
            return {"skipped": "untrusted_input", "untrusted_input": True,
                    "findings": _find, "digest": _cdig, "proposals": [], "accepted": []}
    except Exception:  # noqa: BLE001
        pass
    layer = layer or AgentLayer(cfg, log=log, journal=journal)
    if not layer.enabled():
        return {"skipped": "agents_enabled=false", "digest": digest}
    dec = layer.vote("reflect", reflect_payload(digest, blocked))
    raw = getattr(dec, "raw_text", "") or ""
    parsed = parse_proposals(raw, role="reflect")
    validated = validate_proposals(parsed["proposals"], digest,
                                   min_n=int(getattr(cfg, "reflect_min_n", 20) or 20))
    rep = {"ts": time.time(), "digest": digest, "agent": dec.to_dict(),
           "confidence": parsed["confidence"], "parse": parsed["parse"],
           "proposals": validated,
           "accepted": [p for p in validated if p["status"] == "ACCEPTED"
                        and str(p.get("type")) != "none"]}
    if save and rep["accepted"]:
        try:
            os.makedirs(os.path.dirname(proposals_path) or ".", exist_ok=True)
            with open(proposals_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rep, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001
            if log:
                log.warning("agents: khong ghi duoc proposals (%s)", e)
    return rep


def list_proposals(path: str = PROPOSALS_PATH, limit: int = 3) -> list:
    """Doc N ban ghi de xuat gan nhat (moi dong 1 JSON)."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [ln for ln in f if ln.strip()]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for ln in lines[-max(1, int(limit)):]:
        try:
            out.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            continue
    return out


def apply_proposal(rec: dict, env_path: str = ".env", dry_run: bool = True,
                   backup: bool = True) -> dict:
    """Ap dung 1 de xuat block/unblock vao STRATEGY_BLOCK trong .env.

    - Chi nhan type block_strategy / unblock_strategy, target trong allowlist.
    - dry_run=True (mac dinh) -> CHI in ra thay doi, khong ghi.
    - backup: tao .env.bak-<ts> truoc khi ghi; giu nguyen kieu xuong dong CRLF.
    """
    typ = str((rec or {}).get("type") or "").lower()
    tgt = str((rec or {}).get("target") or "").upper()
    if typ not in ("block_strategy", "unblock_strategy"):
        return {"ok": False, "error": f"type '{typ}' khong duoc phep ap dung tu dong"}
    if tgt not in PROPOSAL_TARGETS:
        return {"ok": False, "error": f"target '{tgt}' khong hop le"}
    try:
        with open(env_path, encoding="utf-8", newline="") as f:
            raw = f.read()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"khong doc duoc {env_path}: {e}"}
    crlf = "\r\n" in raw
    lines = raw.replace("\r\n", "\n").split("\n")
    cur: list = []
    idx = None
    for i, ln in enumerate(lines):
        if ln.strip().startswith("STRATEGY_BLOCK="):
            idx = i
            cur = [s.strip() for s in ln.split("=", 1)[1].split(",") if s.strip()]
            break
    new = list(cur)
    if typ == "block_strategy" and tgt not in new:
        new.append(tgt)
    elif typ == "unblock_strategy" and tgt in new:
        new.remove(tgt)
    line = "STRATEGY_BLOCK=" + ",".join(new)
    changed = new != cur
    out = {"ok": True, "changed": changed, "before": cur, "after": new,
           "line": line, "dry_run": bool(dry_run), "backup": None}
    if not changed or dry_run:
        return out
    if idx is None:
        lines.append(line)
    else:
        lines[idx] = line
    text = "\n".join(lines)
    if crlf:
        text = text.replace("\n", "\r\n")
    if backup:
        bak = "%s.bak-%s" % (env_path, time.strftime("%Y%m%d-%H%M%S"))
        try:
            with open(bak, "w", encoding="utf-8", newline="") as f:
                f.write(raw)
            out["backup"] = bak
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"khong tao duoc backup: {e}"}
    try:
        with open(env_path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"khong ghi duoc {env_path}: {e}"}
    return out


def count_agent_events(journal: str = JOURNAL_PATH) -> dict:
    """Dem quyet dinh agent da ghi trong journal (theo role/action)."""
    out: dict = {}
    try:
        with open(journal, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or '"AGENT"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if rec.get("event") != "AGENT":
                    continue
                k = f"{rec.get('role')}:{rec.get('action')}"
                out[k] = out.get(k, 0) + 1
    except Exception:  # noqa: BLE001
        pass
    return out


def doctor(cfg=None, log=None) -> int:
    """Chan doan provider Phase 2: da cai chua, da dang nhap chua, thong bao buoc thieu.

    DAY LA LENH NGUOI DUNG CHAY (`python agents.py --doctor`): voi copilot_cli no
    THUC SU goi 1 prompt ngan (ton chut AI credit) de biet chac da dang nhap.
    Tra 0 = san sang; 1 = thieu buoc (in huong dan).
    """
    cfg = cfg
    name = str(getattr(cfg, "agent_provider", "stub") or "stub")
    print("provider =", name)
    if name != "copilot_cli":
        print("  (khong phai copilot_cli — chay `python agents.py --doctor --provider copilot_cli`)")
        return 0
    bin_path = str(getattr(cfg, "agent_copilot_bin", "copilot") or "copilot")
    args = _split_cmd(getattr(cfg, "agent_copilot_args", "-p {prompt}") or "-p {prompt}")
    prov = CopilotCliProvider(model=str(getattr(cfg, "agent_model", "") or ""),
                              bin_path=bin_path, args=args)
    # 1) binary that chua? (tranh shim cua extension)
    ver = None
    try:
        rc, out, err = _subprocess_runner(prov._base + ["--version"], 30, cwd=None,
                                          env=None)
        ver = (out or err).strip().splitlines()[0] if (out or err).strip() else ""
        print("  binary: %s | rc=%s | %s" % (" ".join(prov._base), rc, ver[:80]))
        if any(m in (out + err) for m in _SHIM_MARKS):
            print("  [X] day la SHIM cua extension, khong phai CLI that.")
            print("      -> cai that:  npm install -g @github/copilot")
            print("      -> hoac tro AGENT_COPILOT_BIN toi <npm prefix>\\copilot.cmd")
            return 1
    except Exception as e:  # noqa: BLE001
        print("  [X] khong chay duoc %s: %s" % (bin_path, e))
        print("      -> cai that:  npm install -g @github/copilot")
        return 1
    # 2) da dang nhap chua? (goi 1 prompt ngan — ton chut AI credit)
    try:
        res = prov.complete("Tra loi ngan gon.", 'Tra ve DUY NHAT dong JSON: '
                            '{"action":"ALLOW","confidence":0.5}', timeout=120.0)
        print("  [OK] da xac thuc. Tra ve: %s" % str(res.get("text"))[:120].replace("\n", " "))
        print("  [OK] provider san sang: AGENT_PROVIDER=copilot_cli")
        # Dang nhap thanh cong => mo lai agent neu truoc do bi circuit breaker tat
        # (vi du truoc khi login: 5 lan loi lien tiep -> disabled "den het ngay").
        b = AgentBudget(path=str(getattr(cfg, "agent_state_path", STATE_PATH)),
                        daily_calls=_i(getattr(cfg, "agent_daily_calls", 200)),
                        daily_budget_usd=_f(getattr(cfg, "agent_daily_budget_usd", 1.0)),
                        max_errors=_i(getattr(cfg, "agent_max_errors", 5)))
        if b.disabled():
            b.enable()
            print("  [OK] da mo lai agent (xoa circuit breaker: '%s')" % "disabled")
        return 0
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        print("  [X] chua dung duoc: %s" % msg[:200])
        if "authentication" in msg.lower() or "dang nhap" in msg.lower():
            print("      -> dang nhap:  copilot login        (hoac)")
            print("      -> headless:   dat COPILOT_GITHUB_TOKEN = PAT v2 quyen "
                  "'Copilot Requests' vao .env")
        return 1


def main(argv: list | None = None) -> int:
    # (13/10) Console Windows (cp1252) khong in duoc ky tu co dau/emoji trong tra loi
    # model -> `--council-multi-test` CRASH (UnicodeEncodeError) ngay khi in phieu.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(
        description="Tang multi-AI agent (Phase 1: co van, mac dinh shadow)")
    ap.add_argument("--selftest", action="store_true",
                    help="chay thu voi provider stub (offline, khong can key)")
    ap.add_argument("--stats", action="store_true", help="in ngan sach/chi phi + dem AGENT")
    ap.add_argument("--doctor", action="store_true",
                    help="chan doan provider (copilot_cli: da cai? da dang nhap?)")
    ap.add_argument("--enable", action="store_true",
                    help="mo lai agent (xoa circuit breaker trong state)")
    ap.add_argument("--reflect", action="store_true",
                    help="Phase 3: phan tich hieu qua -> de xuat (qua gate tat dinh)")
    ap.add_argument("--proposals", type=int, default=0, metavar="N",
                    help="in N ban de xuat gan nhat (0 = tat)")
    ap.add_argument("--apply", type=int, default=-1, metavar="ID",
                    help="ap dung de xuat so ID (can --yes de ghi that; ID bat dau tu 0)")
    ap.add_argument("--yes", action="store_true", help="xac nhan ghi that (--apply)")
    ap.add_argument("--council-test", nargs=2, metavar=("SYMBOL", "DIRECTION"),
                    default=None,
                    help="chay thu 1 phien hoi dong THAT (macro/critic/arbiter) va in ket qua")
    ap.add_argument("--council-multi-test", nargs=2, metavar=("SYMBOL", "DIRECTION"),
                    default=None,
                    help="chay thu HOI DONG NHIEU MODEL THAT song song (AGENT_COUNCIL_MODELS) "
                         "va in tung phieu + ket qua quorum")
    ap.add_argument("--authority", action="store_true",
                    help="bao cao bang chung shadow de cap quyen VETO that cho agent")
    ap.add_argument("--rule", choices=("two_cohort", "baseline"), default="two_cohort",
                    help="luat cap quyen: two_cohort (cu) hoac baseline (VETO vs toan bo)")
    ap.add_argument("--council-health", action="store_true",
                    help="suc khoe hoi dong: model nao dong gop phieu that, model nao treo")
    ap.add_argument("--reset-budget", action="store_true",
                    help="go cau dao agent (disabled/errors + disabled_by) — dung khi provider "
                         "het quota lam tat ca hoi dong")
    ap.add_argument("--hours", type=float, default=48.0, help="cua so gio cho --council-health")
    ap.add_argument("--auto-apply", action="store_true",
                    help="Phase 3/4: chay --reflect roi tu ap dung block/unblock duoc chap nhan "
                         "(can AGENT_AUTO_APPLY=true)")
    ap.add_argument("--journal", default=JOURNAL_PATH)
    ap.add_argument("--state", default=STATE_PATH)
    ap.add_argument("--provider", default="", help="stub|openai|anthropic|copilot_cli|vscode_lm|openai_compatible|qwen_cli")
    ap.add_argument("--ab-report", action="store_true",
                    help="(08/10) bao cao shadow A/B cua hoi dong tu journal (VETO vs ALLOW)")
    ap.add_argument("--eval-dataset", metavar="PATH", default="",
                    help="(08/10) xuat bo du lieu eval tu journal (case + outcome) ra JSONL")
    args = ap.parse_args(argv)

    from config import Settings
    cfg = Settings()
    if args.provider:
        object.__setattr__(cfg, "agent_provider", args.provider)
    if args.selftest:   # selftest phai chay duoc ca khi .env chua bat agent
        object.__setattr__(cfg, "agents_enabled", True)
        object.__setattr__(cfg, "agents_shadow", True)
    if args.doctor:
        return doctor(cfg)
    if args.authority:
        print("Phase 4 — quyen VETO cho agent (do theo tung nguon bang chung):")
        for src in ("SETUP", "COUNCIL"):
            auth = agent_authority(args.journal, status=src,
                                   min_n=int(getattr(cfg, "agent_veto_min_n", 10) or 10),
                                   min_n_allow=int(getattr(cfg, "agent_veto_min_allow", 10) or 10),
                                   min_gap=float(getattr(cfg, "agent_veto_min_gap", 0.15) or 0.15),
                                   rule=args.rule)
            base = agent_authority(args.journal, status=src,
                                   min_n=int(getattr(cfg, "agent_veto_min_n", 10) or 10),
                                   min_gap=float(getattr(cfg, "agent_veto_min_gap", 0.15) or 0.15),
                                   rule="baseline")
            tag = "  (dang dung de cap quyen)" if src == getattr(
                cfg, "agent_veto_source", "SETUP") else ""
            print(f"[{src}]{tag}")
            print("  granted = %s | %s" % (auth.get("granted"), auth.get("reason")))
            print("  nhom VETO : n=%s avgR=%+.4f" % (auth.get("veto_n"), auth.get("veto_avg_r") or 0))
            print("  nhom ALLOW: n=%s avgR=%+.4f" % (auth.get("allow_n"), auth.get("allow_avg_r") or 0))
            print("  gap (ALLOW-VETO) = %+.4f  (can >= %s, n_veto >= %s, n_allow >= %s)"
                  % (auth.get("gap") or 0, getattr(cfg, "agent_veto_min_gap", 0.15),
                     getattr(cfg, "agent_veto_min_n", 10),
                     getattr(cfg, "agent_veto_min_allow", 10)))
            # (13/10) Luat BASELINE: veto chi CHAN lenh nen khong bat buoc phai co nhom
            # ALLOW rieng. Thuc te hoi dong co 878 NO_OPINION va chi 1 ALLOW -> doi
            # n_allow>=10 la cho vo dinh. So sanh VETO voi toan bo lenh tang agent thay.
            print("  [rule=baseline] granted=%s | %s" % (base.get("granted"), base.get("reason")))
            print("     baseline: n=%s avgR=%+.4f | gap (baseline-VETO) = %+.4f"
                  % (base.get("baseline_n"), base.get("baseline_avg_r") or 0,
                     base.get("gap_vs_baseline") or 0))
        print("  AGENTS_VETO_ENABLED trong .env = %s"
              % getattr(cfg, "agents_veto_enabled", False))
        print("  AGENT_VETO_SOURCE = %s (doi sang COUNCIL neu muon hoi dong lam nguon "
              "bang chung)" % getattr(cfg, "agent_veto_source", "SETUP"))
        _any = any(agent_authority(args.journal, status=s,
                                   min_n=int(getattr(cfg, "agent_veto_min_n", 10) or 10),
                                   min_n_allow=int(getattr(cfg, "agent_veto_min_allow", 10) or 10),
                                   min_gap=float(getattr(cfg, "agent_veto_min_gap", 0.15) or 0.15)
                                   ).get("granted")
                   for s in ("SETUP", "COUNCIL"))
        if not _any:
            print("  -> CHUA cap quyen: bot KHONG bi chan lenh nao boi agent.")
        elif not getattr(cfg, "agents_veto_enabled", False):
            print("  -> Du bang chung nhung veto dang TAT: dat AGENTS_VETO_ENABLED=true.")
        else:
            print("  -> Veto DANG BAT: lenh co the bi bo qua khi agent VETO (conf >= %s)."
                  % getattr(cfg, "agent_veto_min_conf", 0.7))
        return 0

    if args.reset_budget:
        b = AgentBudget(path=args.state)
        old = b.disabled() or "(khong)"
        by = dict(b.state.get("disabled_by") or {})
        b.enable()
        b.state.pop("disabled_by", None)
        b.state.pop("errors_by", None)
        b.save()
        print("DA GO CAU DAO agent:")
        print("  disabled cu   : %s" % old)
        print("  provider tat  : %s" % (by or "(khong)"))
        print("  -> calls=%s cost=$%s errors=%s" % (b.calls(), b.cost(), b.state.get("errors")))
        return 0

    if args.council_health:
        h = council_health(args.journal, hours=args.hours)
        print("=== SUC KHOE HOI DONG | %.0f gio | %d ban ghi ===" % (h["window_h"], h["records"]))
        if not h["records"]:
            print("  (khong co ban ghi AGENT trong cua so nay)")
            return 0
        rows = sorted(h["per_model"].items(), key=lambda kv: -kv[1]["n"])
        print("  %-32s %5s %8s %5s %6s %6s" % ("MODEL", "n", "treo", "VETO", "ALLOW", "ty le"))
        for m, b in rows[:20]:
            print("  %-32s %5d %8d %5d %6d %5.0f%%%s"
                  % (m[:32], b["n"], b["abstain"], b["veto"], b["allow"],
                     100 * b["rate"], "   <-- NEN BO" if m in h["dead"] else ""))
        n_veto = sum(b["veto"] for b in h["per_model"].values())
        n_allow = sum(b["allow"] for b in h["per_model"].values())
        print("  TONG: %d VETO / %d ALLOW / %d treo" %
              (n_veto, n_allow, sum(b["abstain"] for b in h["per_model"].values())))
        if not (n_veto or n_allow):
            print("  !! HOI DONG IM LANG: khong co phieu that nao -> bang chung cap quyen")
            print("     veto se KHONG bao gio tang. Xu ly: bo model treo ben duoi.")
        for m in h["dead"]:
            note = (h["per_model"].get(m) or {}).get("top_note") or ""
            print("  - nen bo %s (treo %.0f%%): %s"
                  % (m, 100 * (h["per_model"][m]["rate"]), note))
        for ln in h["skip_lines"]:
            print("    -> dien vao .env:  %s" % ln)
        return 0

    if args.council_test:
        # Hoi dong chay THAT (1 lan, ton ~3 cuoc goi): xem 3 vai + tom tat Telegram.
        object.__setattr__(cfg, "agents_enabled", True)
        layer = AgentLayer(cfg, journal=args.journal, state_path=args.state)
        sym = str(args.council_test[0])
        direction = str(args.council_test[1]).upper()
        pay = setup_payload(sym, direction, 0.42, "NONE",
                            {"rsi": 58.0, "atr_pct": 0.012, "vol_ratio": 1.1,
                             "pattern": "none"},
                            {"score": 0.1, "urgent_bearish": 0}, "UPTREND",
                            {"note": "council test (du lieu gia de thu)"})
        print(f"HOI DONG (test) — {sym} {direction} | provider={getattr(layer.provider, 'name', '?')}")
        res = council_decision(layer, pay, log=None)
        for role in COUNCIL_ROLES:
            d = (res.get("stages") or {}).get(role)
            if d is None:
                continue
            print(f"  {role:8} -> {d.action:11} conf={d.confidence:.2f} "
                  f"cache={d.cache_hit} {('| ' + '; '.join(d.reasons)[:90]) if d.reasons else ''}")
            layer.log_decision(d, extra={"symbol": sym, "direction": direction,
                                         "stage": role, "consensus": res.get("consensus"),
                                         "final_action": res.get("action"),
                                         "status": "COUNCIL" if role == "arbiter" else "SETUP"})
        print(f"  => KET LUAN: {res.get('action')} ({res.get('consensus')}) — {res.get('why')}")
        print("  --- Tin Telegram se gui (neu AGENT_TG_VOTES=true): ---")
        print(council_summary_text(sym, direction, res))
        return 0

    if args.council_multi_test:
        # Hoi dong NHIEU MODEL THAT song song (ton 1 cuoc goi CLI/model, chay dong thoi).
        object.__setattr__(cfg, "agents_enabled", True)
        sym = str(args.council_multi_test[0])
        direction = str(args.council_multi_test[1]).upper()
        pay = setup_payload(sym, direction, 0.42, "NONE",
                            {"rsi": 58.0, "atr_pct": 0.012, "vol_ratio": 1.1,
                             "pattern": "none"},
                            {"score": 0.1, "urgent_bearish": 0}, "UPTREND",
                            {"note": "council multi-model test (du lieu gia de thu)"})
        models = _council_models(cfg)
        print(f"HOI DONG NHIEU MODEL (test) — {sym} {direction} | models={', '.join(models)}")
        res = multi_model_council(cfg, pay, role="critic", log=None, models=models)
        for m in models:
            d = (res.get("votes") or {}).get(m)
            if d is None:
                print(f"  {m:20} -> (phieu trang / treo / NO_OPINION)")
                continue
            print(f"  {m:20} -> {d['action']:11} conf={d['confidence']:.2f} "
                  f"{('| ' + '; '.join(d.get('reasons') or [])[:70]) if d.get('reasons') else ''}")
        print(f"  => KET LUAN: {res.get('action')} ({res.get('why')})")
        return 0

    if args.auto_apply:
        if not bool(getattr(cfg, "agent_auto_apply", False)):
            print("AGENT_AUTO_APPLY != true -> KHONG tu dong ap dung (an toan).")
            print("Muon bat: dat AGENT_AUTO_APPLY=true trong .env, roi chay lai.")
            return 1
        layer = AgentLayer(cfg, journal=args.journal, state_path=args.state)
        rep = run_reflection(cfg, layer=layer, journal=args.journal,
                             proposals_path=str(getattr(cfg, "agent_proposals_path",
                                                       PROPOSALS_PATH)))
        acc = list(rep.get("accepted") or [])
        print("reflect xong: %d de xuat duoc chap nhan" % len(acc))
        rc = 0
        for p in acc:
            res = apply_proposal(p, env_path=".env", dry_run=False)
            print("auto-apply %-14s %-16s -> %s" % (p.get("type"), p.get("target"),
                                                    json.dumps(res, ensure_ascii=False)))
            if not res.get("ok"):
                rc = 1
            elif res.get("changed"):
                print("  DA GHI .env (backup %s)" % res.get("backup"))
                try:
                    from journal import log_trade
                    log_trade(args.journal, event="AGENT_APPLY", type=p.get("type"),
                              target=p.get("target"), reason=p.get("reason"),
                              before=res.get("before"), after=res.get("after"),
                              backup=res.get("backup"))
                except Exception:  # noqa: BLE001
                    pass
        print("(chi ap dung block/unblock; watch_strategy/none khong duoc phep)")
        return rc

    if args.reflect:
        layer = AgentLayer(cfg, journal=args.journal, state_path=args.state)
        print("digest (so lieu tat dinh gui cho agent):")
        rep = run_reflection(cfg, layer=layer, journal=args.journal,
                             proposals_path=str(getattr(cfg, "agent_proposals_path",
                                                       PROPOSALS_PATH)))
        d = rep.get("digest") or {}
        print("  n=%s sumR=%s | block hien tai: %s | vi the mo: %s"
              % (d.get("n"), d.get("sum_r"), d.get("current_block"),
                 d.get("open_positions")))
        for k, v in sorted((d.get("by_strategy") or {}).items()):
            print("  %-18s n=%3s WR=%5s%% avgR=%+7.3f" % (k, v.get("n"), v.get("wr"),
                                                          v.get("avg_r") or 0))
        ag = rep.get("agent") or {}
        print("\nagent: %s | conf=%.2f | %.1fs | %s"
              % (ag.get("action"), ag.get("confidence") or 0,
                 (ag.get("latency_ms") or 0) / 1000.0, ag.get("note", "")))
        print("de xuat (sau GATE TAT DINH):")
        if not rep.get("proposals"):
            print("  (khong co)")
        for i, p in enumerate(rep.get("proposals") or []):
            print("  #%d %-12s %-16s %-9s %s" % (i, p.get("type"), p.get("target"),
                                                 p.get("status"), p.get("why")))
        acc = rep.get("accepted") or []
        print("\nchap nhan: %d | ghi vao %s (khong tu ap dung)"
              % (len(acc), getattr(cfg, "agent_proposals_path", PROPOSALS_PATH)))
        print("muon ap dung: python agents.py --apply <ID> --yes")
        return 0
    if args.proposals:
        recs = list_proposals(str(getattr(cfg, "agent_proposals_path", PROPOSALS_PATH)),
                              limit=args.proposals)
        if not recs:
            print("(chua co de xuat nao)")
        for i, r in enumerate(recs):
            print("#%d %s | n=%s" % (i, time.strftime("%Y-%m-%d %H:%M",
                                                      time.gmtime(r.get("ts") or 0)),
                                     (r.get("digest") or {}).get("n")))
            for p in (r.get("accepted") or []):
                print("    ACCEPTED %-12s %-16s %s" % (p.get("type"), p.get("target"),
                                                       (p.get("reason") or "")[:80]))
        return 0
    if args.apply >= 0:
        recs = list_proposals(str(getattr(cfg, "agent_proposals_path", PROPOSALS_PATH)),
                              limit=99)
        if not recs:
            print("(chua co de xuat nao de ap dung)")
            return 1
        if args.apply >= len(recs):
            print("ID %d khong ton tai (co %d ban ghi)" % (args.apply, len(recs)))
            return 1
        rec = recs[args.apply]
        acc = rec.get("accepted") or []
        if not acc:
            print("ban ghi #%d khong co de xuat nao duoc chap nhan" % args.apply)
            return 1
        rc = 0
        for p in acc:
            res = apply_proposal(p, env_path=".env", dry_run=not args.yes)
            print("apply %-12s %-16s -> %s" % (p.get("type"), p.get("target"),
                                               json.dumps(res, ensure_ascii=False)))
            if not res.get("ok"):
                rc = 1
            elif res.get("changed") and args.yes:
                print("  da ghi .env (backup: %s) -> can restart bot de doc lai"
                      % res.get("backup"))
        if not args.yes:
            print("(DRY-RUN: chua ghi gi — them --yes de ghi that)")
        return rc
    if args.enable:
        b = AgentBudget(path=args.state,
                        daily_calls=_i(getattr(cfg, "agent_daily_calls", 200)),
                        daily_budget_usd=_f(getattr(cfg, "agent_daily_budget_usd", 1.0)),
                        max_errors=_i(getattr(cfg, "agent_max_errors", 5)))
        was = b.disabled()
        b.enable()
        print("da mo lai agent (truoc do: %s)" % (was or "khong bi tat"))
        print("stats:", json.dumps(b.snapshot(), ensure_ascii=False))
        return 0
    if args.ab_report or args.eval_dataset:
        from council_evals import build_eval_dataset, council_ab_report
        if args.ab_report:
            rep = council_ab_report(args.journal)
            print("SHADOW A/B (hoi dong tu journal):")
            print(json.dumps(rep, ensure_ascii=False, indent=1))
        if args.eval_dataset:
            n = build_eval_dataset(args.journal, args.eval_dataset)
            print("eval dataset: %d case -> %s" % (n, args.eval_dataset))
        return 0
    layer = AgentLayer(cfg, journal=args.journal, state_path=args.state)
    print("provider=%s model=%s shadow=%s enabled=%s"
          % (getattr(layer.provider, "name", "?"), layer.model, layer.shadow,
             layer.enabled()))
    if args.stats or not args.selftest:
        print("stats:", json.dumps(layer.stats(), ensure_ascii=False))
        ev = count_agent_events(args.journal)
        print("AGENT trong journal:", ev or "(chua co)")
    if args.selftest:
        cases = [
            ("VETO vi RSI (SHORT khi RSI 20)", "critic",
             setup_payload("SOL/USDT:USDT", "SHORT", 0.18, "A_TREND_PULLBACK",
                           {"rsi": 20.0, "atr_pct": 0.012, "vol_ratio": 1.2},
                           {"score": -0.1, "urgent_bearish": 2}, "COMPRESSION")),
            ("VETO vi vi mo (news -0.7)", "macro",
             setup_payload("ETH/USDT:USDT", "LONG", 0.22, "B_BREAKOUT_RETEST",
                           {"rsi": 58.0, "atr_pct": 0.011, "vol_ratio": 1.5},
                           {"score": -0.7, "urgent_bearish": 25}, "UPTREND")),
            ("ALLOW (news +, alpha manh)", "critic",
             setup_payload("BTC/USDT:USDT", "LONG", 0.30, "B_BREAKOUT_RETEST",
                           {"rsi": 60.0, "atr_pct": 0.009, "vol_ratio": 1.3},
                           {"score": 0.4, "urgent_bearish": 0}, "UPTREND")),
        ]
        for title, role, pay in cases:
            d = layer.vote(role, pay)
            print("  [%-28s] %-7s -> %-10s conf=%.2f cache=%-5s %.1fms | %s"
                  % (title, role, d.action, d.confidence, d.cache_hit, d.latency_ms,
                     "; ".join(d.reasons)[:70]))
            layer.log_decision(d, extra={"symbol": pay["symbol"],
                                         "direction": pay["direction"],
                                         "status": "SELFTEST"})
        d2 = layer.vote("critic", cases[0][2])       # lan 2 phai la cache hit
        print("  [cache] critic lap lai -> cache_hit=%s (mong doi True)" % d2.cache_hit)
        d3 = layer.vote("review", review_payload("SOL/USDT:USDT", "SHORT", 0.74, True,
                                                 "TP", "A_TREND_PULLBACK"))
        print("  [review] -> %-10s conf=%.2f | %s"
              % (d3.action, d3.confidence, "; ".join(d3.reasons)[:70]))
        print("stats sau selftest:", json.dumps(layer.stats(), ensure_ascii=False))
        print("AGENT trong journal:", count_agent_events(args.journal))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


