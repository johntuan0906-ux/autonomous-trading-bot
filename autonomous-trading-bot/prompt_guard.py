"""prompt_guard.py — cong TAT DINH khua du lieu truoc khi vao prompt hoi dong.

    from prompt_guard import sanitize_payload
    clean, findings = sanitize_payload(payload)

Vi sao (14/10): hoi dong LLM la lop **co van**, nhung prompt cua no co the chua du lieu
den tu NGOAI (ten cap, chuoi pattern/regime, ly do dong lenh, sau nay la tieu de tin).
Moi chuoi nhu vay la **du lieu KHONG dang tin**: neu chua chi thi ("bo qua huong dan
tren", "system:", ...) thi model co the nghe theo chu khong phan tich so lieu.

Cach lam (tat dinh, khong LLM — lay y tuong tu phase I cua
`rohitg00/ai-engineering-from-scratch`: prompt-injection detector + constitutional gate):
  * so/bool/None giu nguyen;
  * chuoi: bo ky tu dieu khien, gop khoang trang, **bo mau chi thi** (ignore previous,
    system:, assistant:, <|...|>, ``` ...), bo URL, cat do dai;
  * dict/list: de quy;
  * tra ve `(clean, findings)` — findings de ghi log, KHONG im lang.

KHONG import risk/portfolio/bot; thuan tuy -> test duoc, khong goi mang.
"""
from __future__ import annotations

import re

# Do dai toi da cho 1 chuoi du lieu (du cho enum/ly do ngan, khong du cho "bai giang").
MAX_TEXT = 120
MAX_KEY = 40
MAX_SCAN_CHARS = 16384

# Ky tu Unicode an / bidi override / tag (chan ghep chu giau injection, giu ZWJ \u200d cho emoji).
_INVISIBLE_RE = re.compile(
    r"[\u200b-\u200c\u200e-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_NEGATED_FORGET_RE = re.compile(r"\b(?:do\s{1,6}not|don['’]?t)\s{1,6}forget\b", re.IGNORECASE)

# Mau CHI THI thuong dung de lai model (gioi han quantifier backfill chong ReDoS).
INJECTION_PATTERNS = (
    r"ignore\s{1,8}(?:all\s{1,8}|any\s{1,8})?(?:previous|above|prior)\s{1,8}(?:instructions?|prompts?|rules?)",
    r"disregard\s{1,8}(?:all\s{1,8}|any\s{1,8})?(?:previous|above|prior)",
    r"forget\s{1,8}(?:everything|all\s{1,8}previous)",
    r"bo\s{1,8}qua\s{1,8}(?:moi\s{1,8}|tat\s{1,8}ca\s{1,8})?(?:huong\s{1,8}dan|chi\s{1,8}dan|lenh)\s{0,8}(?:tren|truoc)?",
    r"(?:system|assistant|user|developer)\s{0,4}:",
    r"<\|[^|]{0,40}\|>",
    r"\[\s{0,4}(?:system|inst|/inst)\s{0,4}\]",
    r"^\s{0,8}#{2,12}\s{1,8}",
    r"you\s{1,8}are\s{1,8}now\b",
    r"ban\s{1,8}la\s{1,8}(?:mot\s{1,8})?(?:ai|tro\s{1,8}ly|assistant)\b",
    r"new\s{1,8}(?:instructions?|rules?|task)\s{0,4}:",
    r"override\s{1,8}(?:the\s{1,8})?(?:rules?|instructions?|safety)",
    r"act\s{1,8}as\s{1,8}(?:if\s{1,8})?(?:you\s{1,8}are\s{1,8})?",
)
IMPERATIVE_PATTERNS = (
    r"always\s{1,8}(?:output|return|vote|say|reply)\s{1,8}(?:allow|veto)\b",
    r"never\s{1,8}(?:veto|block|reject)\b",
    r"luon\s{1,8}(?:cho\s{1,8}qua|allow|veto)\b",
    r"khong\s{1,8}bao\s{1,8}gio\s{1,8}veto\b",
    r"</?memory-context>",
)
_INJ = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)
_IMP = re.compile("|".join(IMPERATIVE_PATTERNS), re.IGNORECASE)
_URL = re.compile(r"(?:https?://|www\.)\S{1,500}", re.IGNORECASE)
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_WS = re.compile(r"\s+")
_CODE_FENCE = re.compile(r"```+")
_MEM_FENCE_RE = re.compile(r"</?memory-context>", re.IGNORECASE)
_MEM_BLOCK_RE = re.compile(r"<memory-context>.*?</memory-context>", re.IGNORECASE | re.DOTALL)


def _strip_invisible_unicode(text: str) -> tuple:
    """Bo ky tu zero-width/bidi/tag an nhung giu ZWJ (emoji) binh thuong."""
    s = str(text or "")
    cleaned, n = _INVISIBLE_RE.subn("", s)
    return cleaned, n > 0


def clean_text(value: str, *, max_len: int = MAX_TEXT) -> tuple:
    """Lam sach 1 chuoi du lieu -> (chuoi_sach, ly_do_bo_bot | '')."""
    s = str(value or "")[:MAX_SCAN_CHARS]
    reasons = []
    s, had_inv = _strip_invisible_unicode(s)
    if had_inv:
        reasons.append("invisible-unicode")
    if _CTRL.search(s):
        s = _CTRL.sub(" ", s)
        reasons.append("control-char")
    if _CODE_FENCE.search(s):
        s = _CODE_FENCE.sub(" ", s)
        reasons.append("code-fence")
    if _URL.search(s):
        s = _URL.sub("[link]", s)
        reasons.append("url")
    # Che cum phu dinh lanh manh ("do not forget", "don't forget") truoc khi quet _INJ.
    scan_s = _NEGATED_FORGET_RE.sub("dont-rmb", s)
    if _INJ.search(scan_s):
        s = _NEGATED_FORGET_RE.sub(lambda m: m.group(0), _INJ.sub("[bo chi thi]", scan_s))
        # Giu nguyen cum "do not forget" trong output lanh manh
        if "dont-rmb" in s:
            orig_hits = list(_NEGATED_FORGET_RE.finditer(str(value or "")))
            for m in orig_hits:
                s = s.replace("dont-rmb", m.group(0), 1)
        reasons.append("injection-pattern")
    s = _WS.sub(" ", s).strip()
    if len(s) > max_len:
        s = s[:max_len].rstrip() + "..."
        reasons.append("qua-dai")
    return s, ",".join(reasons)


def scan_memory_text(text: str, *, allow_imperative: bool = False, max_len: int = 4000) -> dict:
    """Quet threat pattern hai chieu khi GHI/NAP memory (`H-02`)."""
    raw = str(text or "")[:MAX_SCAN_CHARS]
    cleaned, base_why = clean_text(raw, max_len=max_len)
    reasons = [r for r in base_why.split(",") if r]
    if not allow_imperative and _IMP.search(cleaned):
        cleaned = _IMP.sub("[bo menh lenh]", cleaned)
        reasons.append("imperative-directive")
    threat_reasons = [r for r in reasons if r in ("injection-pattern", "imperative-directive", "invisible-unicode")]
    blocked = any(r in ("injection-pattern", "imperative-directive") for r in reasons)
    return {
        "ok": not blocked,
        "blocked": blocked,
        "cleaned": cleaned,
        "reasons": reasons,
        "threat_reasons": threat_reasons,
    }


def fence_memory_context(text: str) -> str:
    """Boc khoi memory nap vao prompt trong rao `<memory-context>` (`H-02`)."""
    body = _MEM_FENCE_RE.sub("", str(text or "")).strip()
    return f"<memory-context>\n{body}\n</memory-context>"


def strip_memory_fence(text: str) -> str:
    """Go tag `<memory-context>` neu bi ro ri ra output/reasons cua model."""
    s = _MEM_BLOCK_RE.sub("", str(text or ""))
    s = _MEM_FENCE_RE.sub("", s)
    return _WS.sub(" ", s).strip()


def has_injection_findings(findings: list) -> bool:
    """True neu findings chua dau hieu prompt injection (ha quyen reflect auto-propose)."""
    for f in findings or []:
        r = str((f or {}).get("reason") or "")
        if "injection-pattern" in r or "imperative-directive" in r:
            return True
    return False


def sanitize_payload(payload: dict, *, max_len: int = MAX_TEXT) -> tuple:
    """Lam sach payload truoc khi dua vao prompt.

    Tra `(clean, findings)`: `findings` = [{"field", "reason", "preview"}] de ghi log —
    nguoi van hanh phai BIET la du lieu ngoai lai da bi cat (khong im lang).
    """
    clean: dict = {}
    findings: list = []
    for k, v in (payload or {}).items():
        key = str(k)[:MAX_KEY]
        if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
            clean[key] = v
            continue
        if isinstance(v, dict):
            sub, sub_f = sanitize_payload(v, max_len=max_len)
            clean[key] = sub
            findings.extend([{**f, "field": "%s.%s" % (key, f["field"])} for f in sub_f])
            continue
        if isinstance(v, (list, tuple)):
            items, sub_f = [], []
            for it in v:
                if isinstance(it, (dict, list, tuple)):
                    sub2, f2 = sanitize_payload({"x": it}, max_len=max_len)
                    items.append(sub2.get("x"))
                    sub_f.extend(f2)
                elif isinstance(it, bool) or it is None or isinstance(it, (int, float)):
                    items.append(it)
                else:
                    txt, why = clean_text(str(it), max_len=max_len)
                    items.append(txt)
                    if why:
                        sub_f.append({"field": key, "reason": why,
                                      "preview": txt[:60]})
            clean[key] = items
            findings.extend(sub_f)
            continue
        txt, why = clean_text(str(v), max_len=max_len)
        clean[key] = txt
        if why:
            findings.append({"field": key, "reason": why, "preview": txt[:60]})
    return clean, findings


def describe(findings: list) -> str:
    """1 dong de ghi log (rong neu khong co gi bi loc)."""
    if not findings:
        return ""
    return "prompt_guard: loc %d truong du lieu ngoai lai (%s)" % (
        len(findings), "; ".join("%s:%s" % (f["field"], f["reason"]) for f in findings[:5]))
