"""Ma LY DO chuan hoa (reason code) — lop tu vung CHUNG cho journal, eval va golden set.

Vi sao (09/11, tai lieu "Decision Log" phan II + khao sat repo):
- Hien tai moi ly do deu la **van ban tu do** (`reasons: ["..."]`, `reason="tran risk..."`,
  `note="SKIP_RISK..."`). Do that tren `logs/journal.jsonl`: 7071 dong, **0** truong
  `reason_code` ⇒ khong the dem "vi sao bi chan", khong the so sanh 2 phien ban, khong the
  phan loai loi (data / reasoning / policy / tool / execution) mot cach may moc duoc.
- Tai lieu de xuat 7 nhom loi; o day gop thanh 6 nhom du lieu/logic + 1 nhom "decision"
  (TAKE) de cung mot tu vung mo ta ca "vi sao VAO" lan "vi sao KHONG VAO".

Nguyen tac: file nay THUAN TUY (khong doc file, khong mang, khong import module khac)
⇒ dung duoc ca o noi GHI (bot) va noi DOC (tools/eval), va test duoc offline.
B-045: truoc day `classify_text()` khong ton tai nen moi thong ke "ly do chan" deu phai
grep chuoi — sai ngay khi doi cau chu.
"""
from __future__ import annotations

import time as _time
import uuid as _uuid

#: 6 nhom loi (data -> execution) + nhom "decision" cho quyet dinh VAO lenh.
KINDS = ("data", "context", "reasoning", "policy", "tool", "execution", "decision")

#: code -> (nhom, mo ta ngan). Ten code IN HOA, on dinh (dung lam khoa trong bao cao).
CODES: dict[str, tuple[str, str]] = {
    # --- data: du lieu vao lenh khong dung duoc ------------------------------
    "DATA_STALE": ("data", "nen gia / tin hieu cu hon TTL cho phep"),
    "DATA_MISSING": ("data", "thieu truong bat buoc (score/ATR/feats...)"),
    "DATA_INVALID": ("data", "gia tri vo ly (<=0, NaN, vuot dai hop le)"),
    "DATA_CONFLICT": ("data", "2 nguon mau thuan (vd equity san vs state)"),
    # --- context: ngu canh dua cho LLM --------------------------------------
    "CTX_TRUNCATED": ("context", "ngu canh bi cat (vuot ngan sach token)"),
    "CTX_NO_EVIDENCE": ("context", "khong co bang chung (lessons rong) de dua ra y kien"),
    "CTX_CONTRADICT": ("context", "ngu canh mau thuan (khung thoi gian nguoc nhau)"),
    "ALPHA_LOW": ("context", "alpha duoi nguong vao lenh (tin hieu yeu)"),
    "SCORE_LOW": ("context", "score100 grade NO / khong co setup ro"),
    # (24/12, B-099) bang diem moi chi bao khong dong y chieu lenh / diem chua du cao
    "SCORECARD_NO": ("context", "bang diem moi chi bao khong dong y vao lenh"),
    # (19/11, B-067) pha vung nhung KHONG retest/vol-confirm => vao lenh duoi gia
    "BREAKOUT_CHASE": ("context", "pha vung ma khong retest/vol-confirm (duoi gia)"),
    "NEWS_URGENT": ("context", "qua nhieu tin khan cap cung chieu"),
    "SENTIMENT_BLOCKED": ("context", "sentiment veto (block_long_below/block_short_above)"),
    # --- reasoning: model/agent ---------------------------------------------
    "LEARN_NEG_EDGE": ("reasoning", "learner du doan edge am (ky vong lo)"),
    "MODEL_UNCALIBRATED": ("reasoning", "model chua qua kiem dinh calibration"),
    "AGENT_ABSTAIN": ("reasoning", "agent tu choi bo phieu (khong du tin hieu)"),
    "AGENT_DISAGREE": ("reasoning", "phieu khong dong thuan (VETO vs ALLOW)"),
    # --- policy: luat cua bot ------------------------------------------------
    "STRATEGY_BLOCKED": ("policy", "strategy nam trong blocklist / dang am"),
    "LESSONS_GATE": ("policy", "to hop (strategy/setup/regime) bi lessons chan"),
    "RISK_CAP": ("policy", "tran tong risk danh muc (MAX_TOTAL_RISK_PCT)"),
    "MAX_POSITIONS": ("policy", "da du so vi the (MAX_POSITIONS)"),
    "DUP_SYMBOL": ("policy", "cap da co vi the"),
    "ENTRIES_PAUSED": ("policy", "cong tam dung vao lenh dang bat"),
    "KILL_SWITCH": ("policy", "kill-switch da trip"),
    "AGENT_VETO": ("policy", "hoi dong/agent co quyen veto da chan lenh"),
    "COOLDOWN": ("policy", "dang trong thoi gian nguoi sau khi dong lenh cung cap"),
    "VOL_EXTREME": ("policy", "ATR% cap do vuot nguong bien dong"),
    "MARGIN_LOW": ("policy", "margin kha dung khong du cho lenh moi"),
    "QTY_ZERO": ("policy", "qty sau quantize = 0 (von qua nho)"),
    "SPREAD_WIDE": ("policy", "spread/phi vuot nguong cho phep"),
    "MIN_NOTIONAL": ("policy", "notional < muc toi thieu cua san"),
    # (15/11, RESEARCH_1115) Phi 2 chieu an qua ky vong cua lenh (ti le KHONG phu thuoc von,
    # chi phu thuoc SL% va exp_r) — xem `fee_edge.py`. Tach khoi MIN_NOTIONAL vi cach sua khac nhau:
    # MIN_NOTIONAL -> tang qty/risk; FEE_EDGE -> noi SL hoac doi setup co exp_r cao hon.
    "FEE_EDGE": ("policy", "phi 2 chieu > 35% ky vong cua lenh (an het edge)"),
    # --- tool: san / provider ------------------------------------------------
    "API_BAN": ("tool", "san chan IP/rate-limit (418/-1003)"),
    "QUOTA_EXCEEDED": ("tool", "provider het quota thang"),
    "API_ERROR": ("tool", "loi API khac (timeout, 5xx, -2015...)"),
    "PROVIDER_DOWN": ("tool", "CLI/provider chet hoac bi cau dao tat"),
    # (09/12, B-082) 401/403 = credential bi TU CHOI. Tach khoi PROVIDER_DOWN vi cach sua
    # KHAC nhau: provider chet -> restart/doi provider; credential tu choi -> doi key hoac
    # dung host NOI CAP key do (khong the sua bang cach restart).
    "PROVIDER_AUTH": ("tool", "provider tu choi credential (401/403: key sai/het han/sai host)"),
    # (13/11, B-053) Ba kieu "hoi dong noi doi" — do `foreman` (Archive228) he thong hoa, va da
    # xay ra that o B-051/B-052: khai bao 5 model nhung chi 1 model co phieu, ma khong co dong
    # log nao noi ra. Tach 3 ma vi cach sua KHAC nhau:
    #   COUNCIL_SILENT  -> cau hinh/goi (nap credit, doi ten model): chay provider_probe
    #   MODEL_DORMANT   -> model tung chay, gio im: kiem lai nguong/skip, KHONG phai sua cau hinh
    #   ROUTINE_SILENT  -> chinh bo may tu van hanh khong duoc chay: sua lich/nguoi chay, khong sua bot
    "COUNCIL_SILENT": ("tool", "hoi dong khai bao N model nhung chi M model co phieu that"),
    "MODEL_DORMANT": ("tool", "model tung co phieu roi im (khac voi 'treo' tung lan goi)"),
    "ROUTINE_SILENT": ("tool", "viec dinh ky cua tu van hanh khong chay (khong co ban ghi moi)"),
    # --- execution: lenh that ------------------------------------------------
    "ORDER_REJECT": ("execution", "san tu choi lenh"),
    "PARTIAL_FILL": ("execution", "khop mot phan"),
    "EQUITY_MISMATCH": ("execution", "equity trong state khac equity tren san"),
    "SL_TP_MISSING": ("execution", "lenh bao ve (SL/TP) khong con tren san"),
    # --- decision ------------------------------------------------------------
    "TAKE": ("decision", "vao lenh (mo vi the)"),
}

#: Dau hieu van ban -> code. So khop case-insensitive, thu tu TU TREN XUONG
#: (cang cu the cang dat truoc: "tran risk" truoc "risk").
_TEXT_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("tran risk", "max_total_risk", "risk cap"), "RISK_CAP"),
    (("single-best-setup", "max positions"), "MAX_POSITIONS"),
    (("duplicate blocked", "already open"), "DUP_SYMBOL"),
    (("strategy_block", "trong blocklist", "dang am (n="), "STRATEGY_BLOCKED"),
    (("lessons", "to hop"), "LESSONS_GATE"),
    (("blocked_learn", "edge am", "ky vong lo"), "LEARN_NEG_EDGE"),
    (("teapot", "-1003", "banned", "way too many"), "API_BAN"),
    # (09/12, B-082) Dat TRUOC `invalid` -> DATA_INVALID: "Invalid API-key provided" la
    # loi XAC THUC, khong phai du lieu hong. Do that: 401 cua seat qwencloud khong co ma nao.
    (("unauthorized", "invalid api-key", "invalid api key", "http 401", "http 403",
      "401 client error", "403 client error"), "PROVIDER_AUTH"),
    (("quota", "exceeded your monthly"), "QUOTA_EXCEEDED"),
    (("kill-switch", "kill switch", "kill_switch"), "KILL_SWITCH"),
    (("tam dung", "entries_pause", "paused"), "ENTRIES_PAUSED"),
    (("spread",), "SPREAD_WIDE"),
    (("notional", "min_notional", "-4164"), "MIN_NOTIONAL"),
    (("equity",), "EQUITY_MISMATCH"),
    # (09/11) `reject` phai DUNG TRUOC `insufficient`: `-2019 Margin is insufficient`
    # la lenh bi TU CHOI (execution), khong phai "thieu du lieu" (data). Do that: bo ca
    # `syn-api-ban-none` FAIL vi bi phan loai thanh DATA_MISSING.
    (("reject", "-2010", "-2019", "insufficient"), "ORDER_REJECT"),
    (("stale", "cu hon"), "DATA_STALE"),
    (("thieu du lieu", "missing"), "DATA_MISSING"),
    (("parse_error", "invalid"), "DATA_INVALID"),
    (("timeout", "-2015", "http 5"), "API_ERROR"),
    (("abstain", "khong bo phieu"), "AGENT_ABSTAIN"),
)


def known(code: str) -> bool:
    """`code` co trong tu vung chuan khong (dung de validate truoc khi ghi)."""
    return str(code or "") in CODES


def kind_of(code: str) -> str:
    """Nhom loi cua `code`; code la -> 'unknown' (khong nem loi: log khong duoc lam chet bot)."""
    row = CODES.get(str(code or ""))
    return row[0] if row else "unknown"


def codes_of_kind(kind: str) -> list:
    """Danh sach code thuoc 1 nhom (sap theo ten) — dung trong bao cao/eval."""
    return sorted(c for c, (k, _d) in CODES.items() if k == str(kind or ""))


def classify_text(text: str) -> str:
    """Doan code tu van ban tu do (ly do cu trong journal). Khong khop -> ''.

    Chi la cau noi TAM THOI de doc lich su; quyet dinh MOI phai ghi code truc tiep.
    """
    t = str(text or "").lower()
    if not t.strip():
        return ""
    for needles, code in _TEXT_HINTS:
        for nd in needles:
            if nd in t:
                return code
    return ""


def normalize(code: str, text: str = "") -> str:
    """Tra code hop le: uu tien `code` da dung, sau do doan tu `text`, cuoi cung ''."""
    c = str(code or "").strip().upper()
    if known(c):
        return c
    return classify_text(text)


#: `status` THAT trong `turbo_demo.turbo_round()` -> ma ly do.
#: Vi sao co bang nay (09/11): vong quet ghi `status` bang van ban tu do o ~20 nhanh
#: `results.append(...)`. Sua tung nhanh de them ma la 20 cho de quen; thay vao do map
#: MOT lan o cuoi vong (`code_for_status`) ⇒ khong nhanh nao bi bo sot, va them status
#: moi thi chi can them 1 dong o day.
STATUS_CODES: dict[str, str] = {
    # vao duoc lenh
    "OPENED": "TAKE",
    # dung ca vong
    "PAUSED": "ENTRIES_PAUSED",
    # du lieu
    "DATA_FAIL": "DATA_MISSING",
    "SKIP_DATA": "DATA_INVALID",
    "SKIP_STALE": "DATA_STALE",
    # ngu canh thi truong
    "SKIP_VOL": "VOL_EXTREME",
    # (19/11, B-067) duoi gia: pha vung ma khong retest/vol-confirm
    "SKIP_CHASE": "BREAKOUT_CHASE",
    "SKIP_SCORECARD": "SCORECARD_NO",
    "WAIT": "ALPHA_LOW",
    "NO_TRADE": "SCORE_LOW",
    "BLOCKED_URGENT": "NEWS_URGENT",
    "BLOCKED_SENT": "SENTIMENT_BLOCKED",
    # chinh sach / hoc may
    "BLOCKED_LEARN": "LEARN_NEG_EDGE",
    "BLOCKED_STRAT": "STRATEGY_BLOCKED",
    "SKIP_LESSON": "LESSONS_GATE",
    "SKIP_AGENT_VETO": "AGENT_VETO",
    "VETO_ENFORCED": "AGENT_VETO",
    "SKIP_OPEN": "DUP_SYMBOL",
    "COOLDOWN": "COOLDOWN",
    "BLOCKED_QTY": "QTY_ZERO",
    "SKIP_MARGIN": "MARGIN_LOW",
    "SKIP_MAX_POS": "MAX_POSITIONS",
    "SKIP_RISK": "RISK_CAP",
    "SKIP_NOTIONAL": "MIN_NOTIONAL",
    # (15/11, RESEARCH_1115) phi vs ky vong: ma rieng de biet "bi chan vi PHI" chu khong phai vi san.
    "SKIP_FEE_EDGE": "FEE_EDGE",
    "SKIP_SPREAD": "SPREAD_WIDE",
    # execution
    "ORDER_FAILED": "ORDER_REJECT",
    "NO_SL": "SL_TP_MISSING",           # (28/12, B-120) khop roi ma san khong nhan lenh cat lo
}


def code_for_status(status: str) -> str:
    """Ma ly do cho 1 `status` cua vong quet; status la -> '' (KHONG nem loi).

    Tra '' thay vi ma gia: bo trong = "chua phan loai" (dem duoc), con ma gia thi
    lam bao cao SAI ma khong ai biet.
    """
    return STATUS_CODES.get(str(status or "").strip().upper(), "")


def new_id(prefix: str = "d", ts: float | None = None) -> str:
    """Sinh `decision_id` ngan, sap xep duoc theo thoi gian: `d-20261109-101530-a1b2c3`.

    Vi sao can (09/11): journal hien khong co khoa nao noi PHIEU hoi dong voi LENH, nen
    `council_eval` phai ghep theo (symbol, huong, cua so 1 gio) ⇒ do that chi ghep duoc
    **31/133** phieu. Co `decision_id` ghi o CA HAI dau (AGENT + OPEN) thi phep ghep la
    TRA CUU CHINH XAC, khong con phu thuoc thoi gian.
    Phan ngau nhien 6 hex de 2 quyet dinh cung giay khong trung; ham THUAN TUY (test duoc).
    """
    t = float(ts if ts is not None else _time.time())
    stamp = _time.strftime("%Y%m%d-%H%M%S", _time.gmtime(t))
    return "%s-%s-%s" % (str(prefix or "d")[:4], stamp, _uuid.uuid4().hex[:6])

