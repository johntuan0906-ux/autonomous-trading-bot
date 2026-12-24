"""hermes_guards.py — Cac primitive an toan & kiem soat vong lap (port tu NousResearch/hermes-agent).

Thu vien THUAN PYTHON (stdlib + atomic.py), KHONG import risk/portfolio/bot/exchange
va KHONG dung bat ky sink thuc thi ma nao (C-01: 0 eval/exec/os.system/pickle/yaml/shell).

Cac nhom co che:
  - SC-01: Deterministic pre-check gate (`check_monitor_gate`, `mask_durations`, cadence floor)
  - SC-02: Quota hold & Reset-Window parser (`parse_retry_after`)
  - SC-03: Sliding-window loop guard & persistent restart counter
  - SC-04: Duration-masked incident signature (`incident_signature`)
  - SC-05: Single-use slash confirm (`register_confirm`, `consume_confirm`)
  - SC-06: Code-skew fingerprint & watchdog stack dump
  - SC-09: Zero-spend unreachable retry ladder & topic denial breaker
  - SC-10: Store-health degraded state & disk/permission pre-probe
  - H-03 : `elide_middle`, `tag_epistemic_stance`
  - H-05 : `StuckCallGate`
  - H-06 : `DecisionCallBudget`, `is_repetition_dominated`
  - H-07 : `ContentLedger` (content-addressed SHA-256 snapshot + fail-closed rollback)
  - H-08 : `IoLockGuard` (cam giu lock bo nho qua network/subprocess I/O)
  - H-10 : `compute_py_tree_sha`, `write_verify_receipt`, `check_verify_receipt`
"""
from __future__ import annotations

import difflib
import errno
import faulthandler
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import atomic

# ------------------------------------------------------------------ SC-01 / SC-04

MIN_LOOP_INTERVAL_SEC = 60.0
HOLD_SLACK_SECONDS = 60.0
UNREACHABLE_DELAYS_SEC = (300.0, 900.0, 1800.0)
DEFAULT_CODE_FILES = (
    "exchange.py",
    "bot.py",
    "turbo_demo.py",
    "position_sync.py",
    "trade_mgmt.py",
    "risk.py",
    "run_forever.py",
    "learner.py",
    "agents.py",
)

_TS_YMD_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_HMS_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}\b")
_DUR_SEC_RE = re.compile(r"(?<!\w)\d+(?:\.\d+)?\s*(?:giay|sec|secs|s)\b", re.IGNORECASE)
_DUR_MIN_RE = re.compile(r"(?<!\w)\d+(?:\.\d+)?\s*(?:phut|min|mins)\b", re.IGNORECASE)
_DUR_HR_RE = re.compile(r"(?<!\w)\d+(?:\.\d+)?\s*(?:gio|hrs|hr|h)\b", re.IGNORECASE)
# (24/12, B-108) So DUNG RIENG (so dong, pid, %, rc=1). Khong dung toi so nam trong ma: `H-20261026-007`,
# `14/69`, `1000CAT/USDT`.
_NUM_RE = re.compile(r"(?<![\w./\-#])\d+(?:[.,]\d+)?(?=%|[\s):;,]|$)")


def clamp_loop_interval(seconds: float, *, min_sec: float = MIN_LOOP_INTERVAL_SEC) -> float:
    """Ap san chu ky vong lap toi thieu (chong poller <60s dot quota)."""
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        val = float(min_sec)
    return max(float(min_sec), val)


def mask_durations(text: str) -> str:
    """Chuan hoa thoi luong/moc thoi gian dao dong -> `#s`, `#m`, `#h`, `<ts>`."""
    s = str(text or "")
    s = _TS_YMD_RE.sub("<ts>", s)
    s = _HMS_RE.sub("<hms>", s)
    s = _DUR_SEC_RE.sub("#s", s)
    s = _DUR_MIN_RE.sub("#m", s)
    s = _DUR_HR_RE.sub("#h", s)
    return " ".join(s.split())


def hash_monitor_output(text: str, *, normalize: bool = True) -> str:
    """SHA-256 hex cua output (chuan hoa duration truoc khi hash neu `normalize=True`)."""
    body = mask_durations(text) if normalize else str(text or "")
    return hashlib.sha256(body.encode("utf-8", errors="replace")).hexdigest()


def check_monitor_gate(
    output: str,
    state_path,
    *,
    key: str = "default",
    max_diff_chars: int = 4000,
    normalize: bool = True,
    now: float | None = None,
) -> dict:
    """Cong SHA-256 diff cho tac vu tat dinh: output khong doi -> `wake_agent=False`."""
    p = Path(state_path)
    t = float(now if now is not None else time.time())
    cur_text = str(output or "")
    cur_hash = hash_monitor_output(cur_text, normalize=normalize)

    try:
        raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        store = raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        store = {}

    prev_rec = store.get(str(key)) if isinstance(store.get(str(key)), dict) else {}
    prev_hash = str(prev_rec.get("last_hash") or "")
    prev_text = str(prev_rec.get("last_text") or "")

    changed = cur_hash != prev_hash
    diff_str = ""
    if changed and prev_text:
        diff_lines = list(
            difflib.unified_diff(
                prev_text.splitlines(),
                cur_text.splitlines(),
                fromfile="prev",
                tofile="curr",
                lineterm="",
            )
        )
        diff_str = "\n".join(diff_lines)[:max(0, int(max_diff_chars))]

    store[str(key)] = {
        "last_hash": cur_hash,
        "last_text": cur_text[:8000],
        "updated_at": t,
    }
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_json_atomic(p, store, indent=1)
    except OSError:
        pass

    return {
        "changed": changed,
        "wake_agent": changed,
        "hash": cur_hash,
        "prev_hash": prev_hash,
        "diff": diff_str,
    }


def incident_signature(target: str, text: str, *, numbers: bool = True) -> str:
    """Chu ky dedup cho incident co duration/timestamp (va con so, neu `numbers`) doi moi vong."""
    body = mask_durations(text)
    body = _NUM_RE.sub("#", body) if numbers else body
    norm = f"{str(target or '').strip().lower()}::{body.strip().lower()}"
    return hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()[:16]


# ------------------------------------------------------------------ SC-02

_RETRY_AFTER_SEC_RE = re.compile(r"retry[-\s]*after\s*[:=]?\s*(\d+(?:\.\d+)?)\s*s?\b", re.IGNORECASE)
_TRY_AGAIN_SEC_RE = re.compile(r"try\s+again\s+in\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m)\b", re.IGNORECASE)
_RESETS_IN_RE = re.compile(
    r"resets?\s+in\s+(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?",
    re.IGNORECASE,
)
_RESET_AT_FULL_RE = re.compile(r"reset\s+at\s+(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})\s*UTC", re.IGNORECASE)
_RESET_AT_MD_RE = re.compile(r"reset\s+at\s+(\d{2})-(\d{2})\s+(\d{2}:\d{2}:\d{2})\s*UTC", re.IGNORECASE)


def parse_retry_after(
    text: str = "",
    *,
    headers: dict | None = None,
    now: float | None = None,
    slack_sec: float = HOLD_SLACK_SECONDS,
    default_sec: float = 0.0,
) -> float:
    """Doc Retry-After / Qwen reset window -> epoch `hold_until` (> now + slack) hoac 0.0."""
    t = float(now if now is not None else time.time())
    slack = max(0.0, float(slack_sec))

    if headers:
        for k, v in dict(headers).items():
            if str(k).lower() == "retry-after":
                try:
                    sec = float(str(v).strip())
                    if sec >= 0:
                        return t + sec + slack
                except (TypeError, ValueError):
                    pass

    raw = str(text or "")
    m_full = _RESET_AT_FULL_RE.search(raw)
    if m_full:
        try:
            dt = datetime.strptime(
                f"{m_full.group(1)} {m_full.group(2)}", "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc)
            return max(t + slack, dt.timestamp() + slack)
        except ValueError:
            pass

    m_md = _RESET_AT_MD_RE.search(raw)
    if m_md:
        try:
            now_dt = datetime.fromtimestamp(t, tz=timezone.utc)
            mo, da = int(m_md.group(1)), int(m_md.group(2))
            hh, mm, ss = (int(x) for x in m_md.group(3).split(":"))
            yr = now_dt.year
            cand = datetime(yr, mo, da, hh, mm, ss, tzinfo=timezone.utc)
            if cand.timestamp() <= t:
                cand = datetime(yr + 1, mo, da, hh, mm, ss, tzinfo=timezone.utc)
            return cand.timestamp() + slack
        except ValueError:
            pass

    m_res = _RESETS_IN_RE.search(raw)
    if m_res and any(m_res.groups()):
        h = int(m_res.group(1) or 0)
        m = int(m_res.group(2) or 0)
        s = int(m_res.group(3) or 0)
        total = h * 3600 + m * 60 + s
        if total > 0:
            return t + float(total) + slack

    m_ra = _RETRY_AFTER_SEC_RE.search(raw)
    if m_ra:
        return t + float(m_ra.group(1)) + slack

    m_ta = _TRY_AGAIN_SEC_RE.search(raw)
    if m_ta:
        val = float(m_ta.group(1))
        unit = m_ta.group(2).lower()
        mult = 60.0 if unit.startswith("m") else 1.0
        return t + val * mult + slack

    if float(default_sec or 0.0) > 0:
        return t + float(default_sec) + slack
    return 0.0


# ------------------------------------------------------------------ SC-03

class SlidingLoopGuard:
    """Chan burst theo cua so truot + trung lap SHA-256 payload."""

    def admit(
        self,
        key: str,
        payload_text: str = "",
        *,
        state: dict | None = None,
        now: float | None = None,
        max_events: int = 20,
        window_sec: float = 300.0,
        cooldown_sec: float = 600.0,
        dedup_ttl_sec: float = 300.0,
    ) -> dict:
        t = float(now if now is not None else time.time())
        st = dict(state if isinstance(state, dict) else {})
        k = str(key or "default")
        rec = dict(st.get(k) if isinstance(st.get(k), dict) else {})

        cd_until = float(rec.get("cooldown_until") or 0.0)
        if cd_until > t:
            return {"ok": False, "reason": "cooldown", "hash": "", "state": st}

        events = [float(x) for x in (rec.get("events") or []) if float(x) >= t - float(window_sec)]
        raw_hashes = dict(rec.get("hashes") or {})
        hashes = {
            str(hk): float(hts)
            for hk, hts in raw_hashes.items()
            if float(hts) >= t - float(dedup_ttl_sec)
        }

        h = ""
        if payload_text:
            h = hashlib.sha256(str(payload_text).encode("utf-8", errors="replace")).hexdigest()[:16]
            if h in hashes:
                rec["events"] = events
                rec["hashes"] = hashes
                st[k] = rec
                return {"ok": False, "reason": "duplicate", "hash": h, "state": st}

        if len(events) >= max(1, int(max_events)):
            rec["events"] = events
            rec["hashes"] = hashes
            rec["cooldown_until"] = t + max(0.0, float(cooldown_sec))
            st[k] = rec
            return {"ok": False, "reason": "burst_exceeded", "hash": h, "state": st}

        events.append(t)
        if h:
            hashes[h] = t
        rec["events"] = events
        rec["hashes"] = hashes
        rec["cooldown_until"] = 0.0
        st[k] = rec
        return {"ok": True, "reason": "", "hash": h, "state": st}


def update_restart_counter(
    state_path,
    *,
    fast_exit: bool,
    now: float | None = None,
    window_sec: float = 3600.0,
) -> dict:
    """Luu bo dem crash-loop ben vung xuong dia qua cac lan restart."""
    p = Path(state_path)
    t = float(now if now is not None else time.time())
    try:
        old = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(old, dict):
            old = {}
    except Exception:  # noqa: BLE001
        old = {}

    cutoff = t - float(window_sec)
    events = [float(x) for x in (old.get("events") or []) if float(x) >= cutoff]
    fast_exits = [float(x) for x in (old.get("fast_exits") or []) if float(x) >= cutoff]
    streak = int(old.get("streak") or 0)

    events.append(t)
    if fast_exit:
        streak += 1
        fast_exits.append(t)
    else:
        streak = 0

    data = {
        "streak": streak,
        "events": events[-200:],
        "fast_exits": fast_exits[-200:],
        "window_restarts": len(events),
        "window_fast_exits": len(fast_exits),
        "last_ts": t,
    }
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_json_atomic(p, data, indent=1)
    except OSError:
        pass
    return data


# ------------------------------------------------------------------ SC-05

def register_confirm(
    state: dict,
    *,
    chat_id: str,
    cmd: str,
    target: str,
    now: float | None = None,
    ttl_sec: float = 300.0,
    token: str = "",
) -> str:
    """Tao ma xac nhan 1 lan (TTL 300s) gan voi (chat_id, cmd, target)."""
    t = float(now if now is not None else time.time())
    bag = state.setdefault("pending_confirms", {})
    expired = [k for k, v in list(bag.items()) if float((v or {}).get("exp") or 0.0) <= t]
    for k in expired:
        bag.pop(k, None)
    tok = str(token or secrets.token_hex(3)).lower()
    bag[tok] = {
        "chat_id": str(chat_id),
        "cmd": str(cmd).lower(),
        "target": str(target).lower(),
        "exp": t + max(1.0, float(ttl_sec)),
    }
    return tok


def consume_confirm(
    state: dict,
    token: str,
    *,
    chat_id: str,
    cmd: str,
    target: str,
    now: float | None = None,
) -> tuple[bool, str]:
    """Pop token TRUOC khi kiem tra (dam bao dung duy nhat 1 lan, khong replay)."""
    t = float(now if now is not None else time.time())
    bag = state.setdefault("pending_confirms", {})
    tok = str(token or "").strip().lower()
    rec = bag.pop(tok, None) if tok else None
    if not isinstance(rec, dict):
        return False, "ma xac nhan khong hop le hoac da su dung"
    if float(rec.get("exp") or 0.0) <= t:
        return False, "ma xac nhan da het han"
    if (
        str(rec.get("chat_id")) != str(chat_id)
        or str(rec.get("cmd")) != str(cmd).lower()
        or str(rec.get("target")) != str(target).lower()
    ):
        return False, "ma xac nhan khong khop lenh/target/chat_id"
    return True, ""


# ------------------------------------------------------------------ SC-06

def compute_code_fingerprint(root, files=DEFAULT_CODE_FILES) -> dict:
    """Tinh SHA-1 tung file ma nguon + SHA-1 tong hop tai thoi diem boot."""
    base = Path(root)
    per_file: dict[str, str] = {}
    h_all = hashlib.sha1()
    for name in files:
        p = base / str(name)
        try:
            raw = p.read_bytes()
            fh = hashlib.sha1(raw).hexdigest()[:12]
        except OSError:
            fh = "-"
        per_file[str(name)] = fh
        h_all.update(f"{name}:{fh}\n".encode("utf-8"))
    return {"combined": h_all.hexdigest()[:12], "files": per_file}


def detect_code_skew(boot_fp: dict, current_fp: dict) -> list[str]:
    """Tra danh sach file bi thay doi tren dia so voi luc boot."""
    b_files = (boot_fp or {}).get("files") or {}
    c_files = (current_fp or {}).get("files") or {}
    changed = [
        name
        for name in sorted(set(b_files) | set(c_files))
        if b_files.get(name) != c_files.get(name)
    ]
    return changed


def dump_watchdog_stacks(out_path, *, reason: str = "", now: float | None = None) -> str:
    """Ghi stack trace toan thread vao file truoc khi watchdog kill tien trinh."""
    p = Path(out_path)
    t = float(now if now is not None else time.time())
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))
    lines = [f"=== WATCHDOG STACK DUMP @ {ts_str} UTC | {reason} ==="]
    try:
        frames = sys._current_frames()
        for tid, frame in frames.items():
            lines.append(f"--- Thread {tid} ---")
            lines.extend(ln.rstrip() for ln in traceback.format_stack(frame))
    except Exception as e:  # noqa: BLE001
        lines.append(f"(frame dump error: {e})")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
            try:
                faulthandler.dump_traceback(file=f, all_threads=False)
            except Exception:  # noqa: BLE001
                pass
        return str(p)
    except OSError:
        return ""


# ------------------------------------------------------------------ SC-09

def plan_unreachable_retry(streak: int, *, calls_spent: int = 0) -> float:
    """Lich retry bac thang (300/900/1800s) cho loi mang truoc khi ton API call."""
    if int(calls_spent or 0) > 0:
        return 0.0
    idx = min(max(0, int(streak or 0)), len(UNREACHABLE_DELAYS_SEC) - 1)
    return float(UNREACHABLE_DELAYS_SEC[idx])


def record_topic_denial(
    state: dict,
    topic_key: str,
    *,
    failed: bool,
    threshold: int = 3,
    cooldown_sec: float = 3600.0,
    now: float | None = None,
) -> dict:
    """Ngat retry vo ich cho 1 topic/agenda neu bi reject/error lien tiep N lan."""
    t = float(now if now is not None else time.time())
    k = str(topic_key or "")
    bag = state.setdefault("topic_denials", {})
    rec = dict(bag.get(k) if isinstance(bag.get(k), dict) else {})
    if not failed:
        bag.pop(k, None)
        return {"blocked": False, "streak": 0, "cooldown_until": 0.0}
    streak = int(rec.get("streak") or 0) + 1
    cd_until = float(rec.get("cooldown_until") or 0.0)
    if streak >= max(1, int(threshold)):
        cd_until = max(cd_until, t + max(0.0, float(cooldown_sec)))
    rec = {"streak": streak, "cooldown_until": cd_until, "last_ts": t}
    bag[k] = rec
    return {"blocked": cd_until > t, "streak": streak, "cooldown_until": cd_until}


# ------------------------------------------------------------------ SC-10

_STORE_ERRNOS = {
    getattr(errno, name)
    for name in ("ENOSPC", "EACCES", "EROFS", "EDQUOT")
    if hasattr(errno, name)
}


class StoreHealthProbe:
    """Giam sat suc khoe o dia/quyen ghi: bao 1 lan + throttle 60s + tu hoi phuc."""

    def __init__(self, throttle_sec: float = 60.0):
        self.throttle_sec = max(1.0, float(throttle_sec))
        self.degraded = False
        self.last_probe_ts = 0.0
        self.last_err = ""

    @staticmethod
    def is_store_error(exc: BaseException) -> bool:
        if isinstance(exc, PermissionError):
            return True
        if isinstance(exc, OSError) and getattr(exc, "errno", None) in _STORE_ERRNOS:
            return True
        msg = str(exc).lower()
        return any(k in msg for k in ("no space left", "permission denied", "read-only file system"))

    def note_error(self, exc: BaseException, *, now: float | None = None) -> bool:
        """Tra True DUY NHAT o lan dau chuyen sang degraded (tranh spam log)."""
        t = float(now if now is not None else time.time())
        self.last_probe_ts = t
        self.last_err = str(exc)[:160]
        if not self.degraded:
            self.degraded = True
            return True
        return False

    def should_attempt_write(self, *, now: float | None = None) -> bool:
        if not self.degraded:
            return True
        t = float(now if now is not None else time.time())
        return (t - self.last_probe_ts) >= self.throttle_sec

    def note_recovered(self) -> bool:
        was = self.degraded
        self.degraded = False
        self.last_err = ""
        return was

    @staticmethod
    def probe_dir(dir_path, *, min_free_bytes: int = 5 * 1024 * 1024) -> dict:
        p = Path(dir_path)
        try:
            p.mkdir(parents=True, exist_ok=True)
            usage = shutil.disk_usage(p)
            free_b = int(usage.free)
            writable = os.access(str(p), os.W_OK)
            ok = writable and free_b >= int(min_free_bytes)
            err = "" if ok else (
                f"thieu dung luong ({free_b} < {min_free_bytes})"
                if writable
                else f"khong co quyen ghi {p}"
            )
            return {"ok": ok, "free_bytes": free_b, "writable": writable, "error": err}
        except OSError as e:
            return {"ok": False, "free_bytes": 0, "writable": False, "error": str(e)[:120]}


# ------------------------------------------------------------------ H-03 / H-05 / H-06 / H-08

def elide_middle_ex(text: str, max_chars: int, *, marker: str = "...(cat bot)...") -> tuple[str, int]:
    """Cat chuoi dai (60% dau + `marker` + 40% duoi), tra `(chuoi, so_ky_tu_bi_cat)` (`ATB-P1-01`)."""
    s = str(text or "")
    lim = max(0, int(max_chars))
    if len(s) <= lim:
        return s, 0
    if lim <= len(marker) + 4:
        kept = max(0, lim - len(marker))
        return s[:kept] + marker, max(0, len(s) - kept)
    avail = lim - len(marker)
    head = max(1, int(avail * 0.6))
    tail = max(0, avail - head)
    out = s[:head] + marker + (s[-tail:] if tail else "")
    return out, max(0, len(s) - (head + tail))


def elide_middle(text: str, max_chars: int, *, marker: str = "...(cat bot)...") -> str:
    """Cat chuoi dai bang cach giu dau (60%) + `marker` + duoi (40%), tranh mat cuoi JSON."""
    return elide_middle_ex(text, max_chars, marker=marker)[0]


def tag_epistemic_stance(reasons: list, n_evidence: int, *, min_n: int = 20) -> list:
    """Gan nhan `[UNVERIFIED n=<n><<min>]` len nhan dinh khi mau it (chong overconfidence)."""
    out = [str(r) for r in (reasons or [])]
    n_val = int(n_evidence or 0)
    m_val = int(min_n)
    if n_val >= m_val or not out:
        return out
    prefix = f"[UNVERIFIED n={n_val}<{m_val}] "
    tagged = []
    for r in out:
        if r.startswith("[UNVERIFIED"):
            tagged.append(r[:160])
        else:
            tagged.append((prefix + r)[:160])
    return tagged


def is_repetition_dominated(
    text: str,
    *,
    min_len: int = 320,
    window: int = 48,
    min_repeats: int = 4,
) -> bool:
    """Phat hien model lap doan text/JSON vo nghia de cat som truoc khi retry."""
    s = str(text or "")
    if len(s) < int(min_len):
        return False
    lines = [ln.strip() for ln in s.splitlines() if len(ln.strip()) >= 12]
    if lines:
        counts: dict[str, int] = {}
        for ln in lines:
            counts[ln] = counts.get(ln, 0) + 1
            if counts[ln] >= int(min_repeats):
                return True
    w = max(12, min(int(window), len(s) // 2))
    seen: dict[str, int] = {}
    step = max(4, w // 4)
    for i in range(0, len(s) - w + 1, step):
        seg = s[i : i + w]
        if not seg.strip():
            continue
        seen[seg] = seen.get(seg, 0) + 1
        if seen[seg] >= int(min_repeats):
            return True
    return False


class DecisionCallBudget:
    """Tran cung tong so LLM request cho 1 lan ra quyet dinh (retry + repair + debate)."""

    def __init__(self, max_calls: int = 6):
        self.max_calls = max(1, int(max_calls))
        self._used = 0
        self._lock = threading.Lock()

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self.max_calls - self._used)

    def try_acquire(self, n: int = 1) -> bool:
        need = max(1, int(n))
        with self._lock:
            if self._used + need > self.max_calls:
                return False
            self._used += need
            return True


class StuckCallGate:
    """Gioi han luong in-flight theo provider + cong half-open probe 60s khi timeout."""

    def __init__(
        self,
        max_inflight: int = 8,
        max_stuck: int = 4,
        probe_interval_sec: float = 60.0,
    ):
        self.max_inflight = max(1, int(max_inflight))
        self.max_stuck = max(1, int(max_stuck))
        self.probe_interval_sec = max(1.0, float(probe_interval_sec))
        self._lock = threading.Lock()
        self._inflight: dict[str, int] = {}
        self._stuck: dict[str, int] = {}
        self._paused_until: dict[str, float] = {}

    def try_enter(self, provider: str, *, now: float | None = None) -> tuple[bool, str]:
        t = float(now if now is not None else time.time())
        p = str(provider or "default")
        with self._lock:
            pu = float(self._paused_until.get(p) or 0.0)
            if pu > t:
                return False, f"provider '{p}' tam dung vi stuck timeout ({int(pu - t)}s)"
            cur = int(self._inflight.get(p) or 0)
            if cur >= self.max_inflight:
                return False, f"provider '{p}' vuot tran inflight ({cur}/{self.max_inflight})"
            self._inflight[p] = cur + 1
            return True, ""

    def leave(self, provider: str, *, timed_out: bool = False, now: float | None = None) -> None:
        t = float(now if now is not None else time.time())
        p = str(provider or "default")
        with self._lock:
            cur = int(self._inflight.get(p) or 0)
            self._inflight[p] = max(0, cur - 1)
            if timed_out:
                st = int(self._stuck.get(p) or 0) + 1
                self._stuck[p] = st
                if st >= self.max_stuck:
                    self._paused_until[p] = t + self.probe_interval_sec
            else:
                self._stuck[p] = 0
                self._paused_until.pop(p, None)


class IoLockGuard:
    """Theo doi lock trong thread hien tai — cam giu lock bo nho qua I/O mang/subprocess."""

    def __init__(self):
        self._local = threading.local()

    def _stack(self) -> list[str]:
        st = getattr(self._local, "locks", None)
        if st is None:
            st = []
            self._local.locks = st
        return st

    @contextmanager
    def hold(self, name: str):
        st = self._stack()
        st.append(str(name))
        try:
            yield
        finally:
            if st:
                st.pop()

    def held(self) -> list[str]:
        return list(self._stack())

    def assert_no_lock_held(self, op_name: str = "network_io") -> None:
        st = self._stack()
        if st:
            raise RuntimeError(f"khong duoc giu lock {st} khi goi {op_name}")


# ------------------------------------------------------------------ H-07 / H-10

class ContentLedger:
    """Snapshot content-addressed SHA-256 + rollback fail-closed thay cho .bak-* roi rac."""

    def __init__(self, base_dir):
        self.base = Path(base_dir)
        self.blobs = self.base / "logs" / "blobs"
        self.ledger = self.base / "logs" / "rollback_ledger.jsonl"

    def snapshot(self, target_path, *, kind: str = "file", now: float | None = None) -> dict:
        p = Path(target_path)
        if not p.is_file():
            return {"ok": False, "err": f"khong thay file: {p}"}
        raw = p.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        self.blobs.mkdir(parents=True, exist_ok=True)
        blob = self.blobs / f"{digest}.blob"
        if not blob.exists():
            tmp_b = blob.with_suffix(f".{os.getpid()}.tmp")
            tmp_b.write_bytes(raw)
            os.replace(tmp_b, blob)
        t = float(now if now is not None else time.time())
        eid = f"R-{int(t)}-{digest[:8]}"
        try:
            rel = str(p.resolve().relative_to(self.base.resolve())).replace("\\", "/")
        except ValueError:
            rel = str(p)
        rec = {
            "id": eid,
            "ts": t,
            "kind": str(kind),
            "target": str(p),
            "rel": rel,
            "sha256": digest,
            "blob": str(blob),
        }
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return {"ok": True, **rec}

    def rollback(self, entry_id: str) -> dict:
        if not self.ledger.is_file():
            return {"ok": False, "err": "khong co rollback ledger"}
        found = None
        for ln in self.ledger.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if str(d.get("id")) == str(entry_id):
                found = d
        if not found:
            return {"ok": False, "err": f"khong tim thay entry {entry_id}"}
        blob = Path(str(found.get("blob") or ""))
        if not blob.is_file():
            return {"ok": False, "err": f"mat blob: {blob}"}
        raw = blob.read_bytes()
        got = hashlib.sha256(raw).hexdigest()
        want = str(found.get("sha256") or "")
        if got != want:
            return {"ok": False, "err": f"sha256 blob khong khop ({got[:12]} != {want[:12]})"}
        tgt = Path(str(found.get("target") or ""))
        tgt.parent.mkdir(parents=True, exist_ok=True)
        tmp = tgt.with_suffix(tgt.suffix + f".rb-{os.getpid()}.tmp")
        tmp.write_bytes(raw)
        tmp.replace(tgt)
        return {"ok": True, "id": entry_id, "target": str(tgt), "sha256": want}


def compute_py_tree_sha(root) -> str:
    """SHA-256 cua toan bo ma nguon .py (mien tru .md/docs)."""
    base = Path(root)
    files: list[Path] = []
    for sub in (base, base / "tools", base / "tests"):
        if sub.is_dir():
            files.extend(sorted(sub.glob("*.py")))
    seen: set[Path] = set()
    uniq: list[tuple[str, Path]] = []
    for f in files:
        rf = f.resolve()
        if rf in seen or not rf.is_file():
            continue
        seen.add(rf)
        rel = str(rf.relative_to(base.resolve())).replace("\\", "/")
        uniq.append((rel, rf))
    uniq.sort(key=lambda kv: kv[0])
    h = hashlib.sha256()
    for rel, rf in uniq:
        h.update(rel.encode("utf-8") + b"\x00")
        h.update(hashlib.sha256(rf.read_bytes()).hexdigest().encode("ascii") + b"\n")
    return h.hexdigest()


def write_verify_receipt(
    root,
    checks: dict,
    *,
    receipt_path=None,
    now: float | None = None,
) -> dict:
    """Ghi logs/verify_receipt.json gan voi py_tree_sha hien tai."""
    base = Path(root)
    rp = Path(receipt_path) if receipt_path else (base / "logs" / "verify_receipt.json")
    t = float(now if now is not None else time.time())
    rec = {
        "ts": t,
        "py_tree_sha": compute_py_tree_sha(base),
        "checks": dict(checks or {}),
        "ok": all(bool(v) for v in (checks or {}).values()) if checks else True,
    }
    rp.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_json_atomic(rp, rec, indent=1)
    return rec


def check_verify_receipt(root, *, receipt_path=None) -> dict:
    """Kiem tra verify_receipt.json co khop py_tree_sha hien tai va pass toan bo khong."""
    base = Path(root)
    rp = Path(receipt_path) if receipt_path else (base / "logs" / "verify_receipt.json")
    if not rp.is_file():
        return {"ok": False, "reason": "chua co verify_receipt.json", "path": str(rp)}
    try:
        rec = json.loads(rp.read_text(encoding="utf-8", errors="replace"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"receipt hong: {e}", "path": str(rp)}
    cur_sha = compute_py_tree_sha(base)
    rec_sha = str((rec or {}).get("py_tree_sha") or "")
    if not rec.get("ok"):
        return {"ok": False, "reason": "receipt ghi nhan kiem tra truoc THAT BAI", "path": str(rp)}
    if cur_sha != rec_sha:
        return {
            "ok": False,
            "reason": f"ma nguon .py da thay doi sau lan xac minh cuoi ({cur_sha[:12]} != {rec_sha[:12]})",
            "path": str(rp),
            "expected_sha": rec_sha,
            "actual_sha": cur_sha,
        }
    return {"ok": True, "py_tree_sha": cur_sha, "checks": rec.get("checks") or {}, "path": str(rp)}
