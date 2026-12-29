"""Che do TURBO DEMO: bot tu dong mo them vi the tren cac cap con lai
(BTC/ETH/SOL) de test song song tat ca 4 cap — chi dung tren demo!

Chay: python turbo_demo.py [--rounds N]  (mac dinh chay lien tuc 20s/vong)
Logic: giong bot.step() nhung BO QUA gioi han MAX_POSITIONS — CHI o DEMO (xem
`max_positions_block()`: tren LIVE TON TRONG `MAX_POSITIONS`, bat tay bang
`TURBO_BYPASS_MAX_POSITIONS=true`),
van giu: sentiment veto (KHONG noi), ATR SL/TP R:R=1:2, quantize qty, check margin.
Log day: song song hoa fetch 4 cap + cache BTC regime + het-vong bao Telegram.
"""
from __future__ import annotations

import concurrent.futures as _fut
import json
import logging
import math
import os
import re
import socket
import sys
import tempfile
import time
from pathlib import Path

from bot import TradingBot
from agents import (COUNCIL_ROLES, AgentLayer, council_decision,               # noqa: E402
                    council_summary_text, Decision, multi_model_council, provider_of,
                     review_payload, setup_payload)
from config import Settings
from derivatives import derivatives_guard, fetch_liquidations, fetch_oi_funding
from exchange import BinanceFutures, classify_error, order_rejected
import entry_model
from indicators import (liquidity_sweep, market_regime, mtf_trend, resample_ohlcv, retest_ok,
                        technical_score, to_epoch_ms, trend_quality_gate, vwap)
from journal import log_trade
import journal
from live_guard import enforce as live_guard_enforce
from learner import (OnlineLearner, extract_features, money_label, news_features,
                     signal_score_100, structure_score)
from strategy import bump as strat_bump, classify_strategy, report as strat_report, gate_check as strat_gate
from strategy import is_chase_entry
import scan_plan as SP
from notify import fmt_close, fmt_kill, fmt_open, send as tg_send
from managed_state import load as ms_load, load_into as ms_load_into
from managed_state import save as ms_save
from trade_mgmt import new_trade, record_protection
from portfolio import Position, can_add_risk, fit_to_cap, planned_risk_usd, risk_cap_base
from position_sync import (ENTRY_RESYNC_PCT, adopt as adopt_positions, entry_fill, unproven_gone,
                           is_bot_state, normalize as normalize_positions, settle_vanished)
import entries_gate
import fee_edge
import freshness
import reason_codes as RC
from ranking import Candidate, composite_alpha, econ_event_veto, sentiment_veto
from reconcile import journal_records, reconcile as reconcile_journal
from risk import atr_levels, effective_min_loss
from risk import load_state as load_risk_state, position_size
from risk import save_state as save_risk_state, streak_effect, utc_day

SYMBOLS = ("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT")
FEE_ROUNDTRIP_PCT = 0.001  # 0.05% x 2 chieu x leverage buffer
LEARN_MIN_EDGE = -0.30  # nguong hoc: duoi muc nay thi BO QUA lenh (continue) — khong co duong "giam size"


def _effective_learn_min_edge(cfg, learner=None) -> float:
    """Uu tien os.environ['LEARN_MIN_EDGE'] -> learner.refit_min_edge -> cfg.learn_min_edge."""
    raw_cfg = getattr(cfg, "learn_min_edge", None)
    fallback = LEARN_MIN_EDGE if raw_cfg is None else float(raw_cfg)
    raw_env = os.environ.get("LEARN_MIN_EDGE")
    if raw_env is not None and raw_env.strip() != "":
        try:
            return float(raw_env)
        except (TypeError, ValueError):
            return fallback
    ref_edge = getattr(learner, "refit_min_edge", None)
    if ref_edge is not None:
        try:
            f = float(ref_edge)
            if math.isfinite(f):
                return f
        except (TypeError, ValueError):
            pass
    return fallback

#: (27/11, B-076) Cache danh sach OPEN chua CLOSE theo `(duong dan, mtime)` — adopt chay
#: lai moi vong ADOPT dinh ky nen doc journal moi vong la lang phi; mtime doi khi bot ghi
#: them ban ghi nen cache tu lam moi.
_PENDING_CACHE: dict = {}
JOURNAL_PATH = "logs/journal.jsonl"


def _pending_rows(cfg=None, with_sl: bool = False) -> list:
    """[(cap, huong, gia vao[, SL goc])] cua OPEN **chua CLOSE** (so khop MEM — `journal.matches_pending`).

    Truoc day cho nay goi `_open_keys(cfg)` — mot ham **KHONG TON TAI** ⇒ `NameError`
    bi `position_sync.adopt` nuot (`except Exception: dup = False`) nen B-073 khong co
    tac dung tren ban that: moi vong adopt van ghi OPEN lap. Xem B-076.
    """
    path = str(getattr(cfg, "journal_path", "") or JOURNAL_PATH)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return []
    key = (path, mt, with_sl)
    if key not in _PENDING_CACHE:
        _PENDING_CACHE.clear()
        _PENDING_CACHE[key] = journal.pending_positions(path, with_sl=with_sl)
    return _PENDING_CACHE[key]


def active_symbols(cfg) -> tuple:
    """Danh sach cap turbo quet: SYMBOLS mac dinh + EXTRA_SYMBOLS (neu co).

    Gioi han o day KHONG tang risk: moi lenh van 1% risk, tran danh muc
    MAX_TOTAL_RISK_PCT van chan o 3%. Them cap chi tang CO HOI tim setup dat
    alpha (valid) khi slot trong, khong ha nguong mo lenh.
    """
    base = tuple(getattr(cfg, "symbols", None) or SYMBOLS)
    extra = tuple(getattr(cfg, "extra_symbols", None) or ())
    seen: list[str] = []
    for s in list(base) + list(extra):
        if s and s not in seen:
            seen.append(s)
    return tuple(seen) or SYMBOLS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("turbo")

_learner = OnlineLearner()
_last_close: dict[str, float] = {}
_pending_feats: dict[str, dict] = {}  # symbol -> {feats, direction} cho lan close hoc
# (19/11, B-068) trang thai cho "do tre khoi dong / sau khi ban het han" + so dot quet
_scan_seq = 0
_scan_first = True
_resume_after_ban = False
_btc_cache: dict = {"ts": 0.0, "df": None}  # cache BTC 1h 60s de 4 cap dung chung

# P0-watchdog: bot co the TREO (HTTP khong tra ve) ma TIEN TRINH VAN SONG, khi do
# supervisor chi restart theo exit-code se khong bao gio phat hien. Nhip tim ra file
# la kenh duy nhat de run_forever.py biet bot con thuc su chay.
_HEARTBEAT = Path(__file__).resolve().parent / "logs" / "heartbeat.json"
# P0-fix (01/10 -> 02/10): demo tra -4045 theo kieu "han ngach" -> vi the co the mo ra
# ma khong co SL/TP tren san. Doi soat lai MOI VONG cho cap nao chua xac nhan du bao ve,
# throttle qua PROTECT_CHECK_SEC (khong con dung PROTECT_RETRY_EVERY theo so vong).


def qty_for_min_notional(entry: float, min_notional: float, step: float) -> float:
    """Qty NHO NHAT dat `qty * entry >= min_notional`, làm tròn LÊN theo bước `step`.

    Vì sao (21/10, mẫu TP/SL của người vận hành): vốn LIVE ~40 USDT + SL rộng 9-12%
    (SL = 14×ATR15m) ⇒ qty tính theo risk cho notional **4-5 USDT**, sụt dưới
    `minNotional` 5 USDT của sàn ⇒ trước đây rơi vào `SKIP_NOTIONAL` ⇒ **không bao giờ
    vào được lệnh** (đo thật: 11/40 cặp không vào được ở risk 1.5%, 17/40 ở risk 1.2%).

    `step` = tick size qty của sàn (`exchange.qty_step`). Người gọi PHAI kiểm lại trần
    risk (risk thực tăng: `minNotional × SL% / equity`) và chỉ dùng khi bật
    `SIZE_TO_MIN_NOTIONAL`.
    """
    import math
    try:
        entry = float(entry)
        mn = float(min_notional)
        step = float(step)
        if entry <= 0 or mn <= 0 or step <= 0:
            return 0.0
        n = math.ceil((mn / entry) / step - 1e-9)
        return round(n * step, 12)
    except Exception:  # noqa: BLE001
        return 0.0


def max_positions_block(cfg, positions, symbol: str, bypass=None) -> tuple[bool, str]:
    """(bi CHAN?, ly do) khi `turbo_demo` sap mo 1 lenh moi — chot `MAX_POSITIONS`.

    (19/10) LOP LOI "chot gia": `turbo_demo` bo qua `MAX_POSITIONS` **vo dieu kien**
    (docstring ghi "chi dung tren demo!" nhung `run_forever.py` chay CHINH script nay
    cho CA HAI instance) ⇒ tren LIVE `MAX_POSITIONS=1` trong `.env` **khong co tac dung**
    (do that 19/10: LIVE 8 vi the, TESTNET 14 vi the du dat 1; thu pham that su chan la
    `MAX_TOTAL_RISK_PCT`). Nay:
      - DEMO (hoac `TURBO_BYPASS_MAX_POSITIONS=true`): bo qua nhu cu — giu toc do thu mau;
      - LIVE: TON TRONG `MAX_POSITIONS`, tra ly do ro rang (`SKIP_MAX_POS`).

    Ham THUAN TUY (khong goi mang/san) -> test duoc. `bypass=None` ⇒ doc tu `cfg`;
    thieu thuoc tinh ⇒ False (fail-safe: tren LIVE thi TON TRONG gioi han).
    """
    if bypass is None:
        bypass = bool(getattr(cfg, "turbo_bypass_max_positions", False))
    if bypass:
        return False, ""
    limit = int(getattr(cfg, "max_positions", 1) or 1)
    n_open = len(positions or {})
    if n_open >= limit:
        return True, ("max positions %d reached (%d dang mo) — MAX_POSITIONS duoc "
                      "TON TRONG tren LIVE (DEMO moi bo qua)" % (limit, n_open))
    return False, ""


def external_open_symbols(rows, bot_positions) -> set[str]:
    """Tap symbol dang co vi the MO tren san nhung KHONG nam trong `bot_positions`."""
    owned = set(bot_positions or {})
    return {p["symbol"] for p in normalize_positions(rows) if p["symbol"] not in owned}


def filter_bot_managed(payload: dict, adopt_external: bool = True) -> dict:
    """Khi `adopt_external=False`, chi giu lai lenh do BOT mo (`is_bot_state`) khi nap state."""
    if adopt_external or not isinstance(payload, dict):
        return payload or {}
    trades = {s: d for s, d in (payload.get("trades") or {}).items() if is_bot_state(d)}
    return {**payload, "trades": trades}


BAN_PATH = "logs/api_ban.json"
BAN_RE = re.compile(r"banned until (\d{10,13})")
BAN_FALLBACK_SEC = 900.0        # 418 khong kem moc thoi gian -> nghi 15 phut


def parse_ban_until(text) -> float:
    """Moc HET bi san chan IP (epoch GIAY) doc tu thong bao `-1003`/`418`; 0 = khong thay.

    Do that 06/11 (LIVE): `{"code":-1003,"msg":"Way too many requests; IP(...) banned
    until 1793987694544"}`. Do dai chuoi la ms ⇒ phai chia 1000 (neu > 1e11).
    (15/11, B-056) Chi con MOT nguon phan loai: `exchange.classify_error()` — truoc day moi noi
    tu regex mot kieu nen cung 1 loi duoc hieu khac nhau.
    """
    return float(classify_error(text)["ban_until"])


def api_ban_until(path=BAN_PATH) -> float:
    """Moc dang bi chan (0 = khong bi chan / khong doc duoc)."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return float((d or {}).get("until") or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def set_api_ban(until: float, reason: str = "", path=BAN_PATH) -> bool:
    """Ghi moc bi chan; CHI TANG (khong ghi lui) de vong sau khong mo khoa som."""
    until = float(until or 0.0)
    if until <= 0:
        return False
    old = api_ban_until(path)
    if until <= old:
        return False
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"until": until, "reason": str(reason)[:160],
                       "ts": time.time(),
                       "readable": time.strftime("%Y-%m-%d %H:%M:%S",
                                                 time.localtime(until))},
                      f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def heartbeat(extra: dict | None = None, path=None) -> None:

    """Ghi nhip tim nguyen tu (tmp + os.replace). Loi -> im lang (khong lam chet bot).

    (19/10) LOP LOI B-021 — ban cu LUON ghi vao `_HEARTBEAT` (state cua instance THAT).
    Test nao chay nhanh `monitor_only_loop` (`tests/test_p0_safety.py::TestMonitorOnly`) se
    **GHI DE nhip tim that** bang pid cua tien trinh test: do that 19/10 = `pid 28000`
    (khong ton tai) + `round 2` => `ops.py`, `deadman`, `harness_audit`, `STATE.md` doc phai
    so lieu MA, va watchdog co the bi danh lua la bot van song.

    Nay co 3 lop:
      1. `path` truyen vao (test/tool chi dinh file rieng);
      2. bien `ATB_HEARTBEAT_PATH` (dat trong setUp cua test);
      3. dang chay duoi test runner (`unittest`/pytest) ma khong chi dinh => TU DONG ghi vao
         file tam — KHONG BAO GIO cham vao state that.
    """
    try:
        raw = str(path or os.getenv("ATB_HEARTBEAT_PATH") or "").strip()
        if raw:
            p = Path(raw)
        else:
            argv0 = str(sys.argv[0] or "").lower()      # `-m unittest` => ...\unittest\__main__.py
            # (19/10) `unittest.__main__` KHONG duoc dang ky trong sys.modules o Python 3.12
            # => doc `__main__.__file__` (chay `-m unittest` thi file nay nam trong ...\unittest\).
            main_file = str(getattr(sys.modules.get("__main__"), "__file__", "") or "").lower()
            under_test = ("unittest" in main_file or "pytest" in main_file
                          or "unittest" in argv0 or "pytest" in argv0
                          or bool(os.getenv("PYTEST_CURRENT_TEST"))
                          or bool(os.getenv("ATB_UNDER_TEST")))
            p = (Path(tempfile.gettempdir()) / "atb_heartbeat_test.json"
                 if under_test else _HEARTBEAT)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(p) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "pid": os.getpid(), **(extra or {})}, f)
        os.replace(tmp, p)
    except Exception:
        pass


def atr_of(ex, cfg, sym: str) -> dict:
    """Gia + ATR hien tai — dung de tinh lai SL/TP khi adopt vi the cu (P0-1)."""
    try:
        df = ex.fetch_ohlcv(sym, cfg.timeframe, cfg.ohlcv_limit)
        t = technical_score(df, cfg.atr_period)
        return {"price": float(t["close"]), "atr": float(t["atr"])}
    except Exception as e:  # noqa: BLE001
        log.warning("adopt: khong lay duoc ATR cho %s: %s", sym, e)
        return {}



PROTECT_CHECK_SEC = int(os.getenv("PROTECT_CHECK_SEC", "60") or 60)
# sym -> ts xac nhan gan nhat "co du SL+TP tren san" (tranh goi API lien tuc)
_PROT_SEEN: dict = {}
# sym -> ts lan THU gan nhat (ke ca that bai) -> throttle ca khi loi
_PROT_TRY: dict = {}
# sym -> so lan arm loi LIEN TIEP -> gian nhip khi san chan hang loat (vd demo -4045)
_PROT_FAIL: dict = {}
# sym -> ts log loi gan nhat (tranh spam log moi vong)
_PROT_LOG: dict = {}
PROTECT_BACKOFF_AFTER = 3          # so lan loi lien tiep truoc khi gian nhip
PROTECT_BACKOFF_SEC = 300.0        # nhip gian khi san dang chan hang loat


def protection_drift(prot: dict, sl: float, tp: float,
                     tol: float = 0.002) -> bool:
    """SL/TP dang TREO tren san co LECH qua so voi `managed_state` khong?

    Vi sao can (12/10): lenh dieu kien nam o Algo Order API nen truoc day KHONG
    huy duoc -> ban CU (SL truoc khi BE/trail) van nam tren san. Neu chi kiem tra
    "co SL/TP hay khong" thi bot se coi la da bao ve va KHONG bao gio keo SL ve
    hoa von. Lech > `tol` (0,2%) thi coi nhu can dat lai.

    Ham thuan -> test duoc, khong goi san.
    """
    try:
        p_sl = float((prot or {}).get("sl") or 0)
        p_tp = float((prot or {}).get("tp") or 0)
    except (TypeError, ValueError):
        return True                       # doc khong duoc -> coi nhu lech
    if p_sl <= 0 or p_tp <= 0:
        return True
    if sl <= 0 or tp <= 0:
        return False                      # khong co moc de so -> giu nguyen
    return (abs(p_sl - sl) / sl > tol) or (abs(p_tp - tp) / tp > tol)


def _position_gone(bot, sym: str, direction: str) -> bool:
    """San xac nhan phia nay khong con vi the ⇒ KHONG dat, KHONG huy lenh bao ve nao nua.

    (28/12, B-121) SL/TP vua khop: dat them la sinh lenh mo coi (do that TESTNET: 4 lan `-4509`). Bao de vong
    chinh ghi CLOSE ngay.
    (29/12, B-124) Nguon khac da vao NGUOC chieu cung cap: lenh dang treo la CUA HO. ADOPT don so sach ngay.
    """
    ex = bot.exchange
    if not hasattr(ex, "position_qty"):
        return False
    left = ex.position_qty(sym, direction=direction)
    if left == 0:
        bot._exit_seen = True
        return True
    if left is None and (ex.position_qty(sym, direction="SHORT" if direction == "LONG" else "LONG") or 0) > 0:
        bot._adopt_due = "cap %s tren san dang o chieu nguoc lai" % sym
        return True
    return False


def _rearm_missing(bot, log, *, every_sec: float | None = None) -> list:
    """Doi soat bao ve SL/TP TREN SAN cho tung vi the va tu arm lai NGAY khi thieu.

    Vi sao can: demo Binance tra `-4045 Reach max stop order limit` theo kieu HAN
    NGACH (luc cho, luc chan) du so lenh treo = 0 -> vi the mo ra co the khong co
    SL/TP tren san. Truoc day chi thu DUNG 1 LAN luc mo lenh, va ban sua 01/10 chi
    kiem tra moi 5 vong. Nay: kiem tra MOI VONG cho cap nao chua xac nhan du bao ve,
    voi throttle `every_sec` (mac dinh PROTECT_CHECK_SEC=60s/cap) de khong spam API.
    Ghi `clientOrderId` cua lenh vua dat vao state (`prot_ids`) de truy vet/doi soat.

    AN TOAN (02/10, sau khi doc log that 01-02/10):
    - arm voi `cancel_first=False`: o day lenh dang treo DA duoc xac dinh la THIEU,
      nen huy truoc chi co hai (neu `fetch_protection` doc nham do API chap chon thi
      ta vua huy mat bao ve THAT roi lai arm that bai -> vi the tran).
    - sau khi arm thanh cong thi DOC LAI de xac nhan (san co the bao OK ma khong co lenh).
    - san chan hang loat (>= PROTECT_BACKOFF_AFTER lan loi lien tiep) -> gian nhip con
      PROTECT_BACKOFF_SEC de khong spam API.

    Tra danh sach symbol dat duoc. Moi loi chi log WARNING (da throttle), khong nem ra.
    """
    every = float(PROTECT_CHECK_SEC if every_sec is None else every_sec)
    now = time.time()
    done: list = []
    for sym, pos in list(bot.portfolio.positions.items()):
        try:
            fails = int(_PROT_FAIL.get(sym, 0))
            gap = 0.0 if every <= 0 else (every if fails < PROTECT_BACKOFF_AFTER
                                          else max(every, PROTECT_BACKOFF_SEC))
            if gap > 0 and (now - float(_PROT_TRY.get(sym, 0.0))) < gap:
                continue                      # vua kiem tra/thu gan day -> bo qua
            mt = bot.managed.get(sym)
            ids_now = dict(getattr(mt, "prot_ids", {}) or {})
            sl = float(getattr(mt, "sl", 0) or pos.sl or 0)
            tp = float(getattr(mt, "tp", 0) or pos.tp or 0)
            prot = (bot.exchange.fetch_protection(sym)
                    if hasattr(bot.exchange, "fetch_protection") else {}) or {}
            if prot.get("unknown"):
                # (22/11, B-071) "doc loi" KHAC "khong co bao ve": arm lai luc nay = dat TRUNG
                # (do that LIVE: ETH co 4 lenh SL/TP, phai `orders_audit --dedupe`). Chi thu lai
                # vong sau (throttle `every`), KHONG huy va KHONG dat them.
                _PROT_TRY[sym] = now
                log.warning("RE-ARM BO QUA %s: khong doc duoc bao ve tren san (API loi) "
                            "-> khong dat them, thu lai vong sau", sym)
                continue
            if prot.get("sl") and prot.get("tp"):
                # (12/10) Co bao ve nhung GIA LECH managed_state: do la lenh CU
                # (BE/trail truoc day huy khong duoc lenh dieu kien o Algo Order
                # API nen ban cu van nam do) -> phai dat lai DUNG gia, neu khong
                # vi the bi SL cu chan hoac khong duoc keo ve hoa von.
                if sl > 0 and tp > 0 and protection_drift(prot, sl, tp):
                    _PROT_TRY[sym] = now
                    if _position_gone(bot, sym, pos.direction):
                        continue
                    res = bot.exchange.stop_tp_orders(
                        sym, pos.direction, pos.qty, sl, tp,
                        cid_prefix="drift", cancel_first=True)
                    if mt is not None:
                        record_protection(mt, res)
                    done.append(sym)
                    log.warning("RE-ARM: SL/TP tren san LECH managed_state cho %s "
                                "(san sl=%s tp=%s -> dat lai sl=%s tp=%s)",
                                sym, prot.get("sl"), prot.get("tp"), sl, tp)
                    continue
                _PROT_SEEN[sym] = now
                _PROT_TRY[sym] = now
                _PROT_FAIL.pop(sym, None)     # da du bao ve -> xoa dem loi
                continue
            if sl <= 0 or tp <= 0:
                continue
            _PROT_TRY[sym] = now
            if _position_gone(bot, sym, pos.direction):
                continue
            # (23/11, B-072) VI THE "NUA BAO VE": con 1 chan tren san (vd co SL nhung mat TP).
            # Truoc day chi xu ly khi THIEU CA HAI ⇒ chan thieu nam lai vinh vien
            # (do that LIVE 23/11: SOL co dung 1 lenh bao ve). Nay dat DUNG chan thieu,
            # KHONG huy chan con lai (huy roi dat that bai = vi the tran).
            have_sl, have_tp = bool(prot.get("sl")), bool(prot.get("tp"))
            half = ("tp",) if have_sl else (("sl",) if have_tp else None)
            res = bot.exchange.stop_tp_orders(sym, pos.direction, pos.qty, sl, tp,
                                              cid_prefix="fix" if half else "retry",
                                              cancel_first=False, legs=half)
            if mt is not None:
                record_protection(mt, res)
            done.append(sym)
            log.warning("RE-ARM: dat lai %s tren san cho %s (sl=%s tp=%s%s)",
                        "chan thieu (%s)" % ",".join(half).upper() if half else "SL/TP",
                        sym, sl, tp, f"; id cu={ids_now}" if ids_now else "")
            # Xac nhan lai bang cach doc ve: san co the bao OK ma lenh khong ton tai.
            try:
                chk = bot.exchange.fetch_protection(sym) or {}
            except Exception:  # noqa: BLE001
                chk = {"sl": 1, "tp": 1}      # khong doc duoc -> coi nhu da dat
            if chk.get("sl") and chk.get("tp"):
                _PROT_SEEN[sym] = time.time()
                _PROT_FAIL.pop(sym, None)
            else:
                _PROT_FAIL[sym] = fails + 1
                # (09/10) San gioi han so lenh dieu kien (kieu HAN NGACH: luc cho luc chan):
                # san NHAN lenh roi KHONG giu lenh treo. Day la gioi han PHIA SAN, khong
                # phai loi cua nguoi van hanh -> throttle log (PROTECT_BACKOFF_SEC) va
                # KHONG noi "kiem tra tay" (da xac nhan 09/10: dat tay dung chuan van -4045).
                if time.time() - float(_PROT_LOG.get(sym, 0.0)) >= PROTECT_BACKOFF_SEC:
                    _PROT_LOG[sym] = time.time()
                    log.error("RE-ARM %s: san NHAN lenh nhung KHONG giu lenh treo "
                              "(gioi han lenh dieu kien cua san) — vi the dang KHONG co "
                              "SL/TP tren san; monitor mem dang bao ve, se thu lai sau ~%ds",
                              sym, int(PROTECT_BACKOFF_SEC))
        except Exception as e:  # noqa: BLE001
            if "-2021" in str(e):
                # (28/12, B-121) "Order would immediately trigger" = gia DA vuot moc SL/TP: viec can
                # lam la DONG, khong phai doi vong sau dat lai (TESTNET 7 lan, LIVE 12 lan).
                bot._stop_crossed = True
            _PROT_TRY[sym] = time.time()
            n = int(_PROT_FAIL.get(sym, 0)) + 1
            _PROT_FAIL[sym] = n
            if time.time() - float(_PROT_LOG.get(sym, 0.0)) >= PROTECT_BACKOFF_SEC:
                _PROT_LOG[sym] = time.time()
                log.warning("RE-ARM %s that bai lan %d (vi the KHONG co SL/TP tren san; "
                            "monitor phan mem dang bao ve): %s",
                            sym, n, str(e)[:120])
    return done


def guarded_sleep(bot, cfg, log, seconds: float, beat: dict | None = None) -> None:
    """(28/12, B-121) Ngu giua hai vong, nhung cu PROTECT_CHECK_SEC lai soi SL/TP mot lan.

    Truoc day PROTECT_CHECK_SEC=60 chi la gian nhip toi thieu: viec soi chi chay 1 lan/vong, nen
    SL/TP mat ngay sau khi soi (nguon khac huy, SL chi khop mot phan) thi vi the tran 3-5 phut.
    Day som de vong moi xu ly ngay khi: gia da vuot moc, san vua dong vi the, hoac lan doc vi the
    truoc bi loi. `beat` = nhip tim cuoi vong, ghi lai nguyen ven de watchdog khong tuong bot treo.
    """
    left, step = float(seconds), max(5.0, float(PROTECT_CHECK_SEC))
    bot._stop_crossed = bot._exit_seen = False
    while True:
        time.sleep(max(0.0, min(step, left)))
        left -= step
        if left <= 0 or getattr(bot, "_adopt_due", ""):
            return
        if not bot.portfolio.positions or api_ban_until() > time.time():
            continue
        heartbeat(beat)
        for sym in _rearm_missing(bot, log, every_sec=0.9 * step):
            tg(cfg, f"🔒 da dat lai SL/TP tren san cho {sym}")
        if bot._stop_crossed or bot._exit_seen:
            return


def signal_klines(ex, cfg, sym: str) -> dict | None:
    """(B-099) Nen san THAT de phan tich; None = dung `fetch_ohlcv` nhu cu (tat, khung khac 15m,
    hoac san gia lap trong test khong co ham nay)."""
    fn = getattr(ex, "signal_klines", None)
    if (not callable(fn) or str(getattr(cfg, "signal_candles", "real")) != "real"
            or str(getattr(cfg, "timeframe", "")) != "15m"):
        return None
    k = fn(sym)
    return k if isinstance(k, dict) else None


def btc_frames(ex, cfg) -> tuple:
    """(nen 1h cua BTC, boi canh BTC cho bang diem).

    (B-100) Phai co >= 60 nen 1h DA DONG. Ban cu xin dung 60, bo nen dang chay con 59 ⇒
    `technical_score` nem loi, bi nuot im lang ⇒ tu 15/11 regime BTC luon 0 va chot bien dong
    cua kill-switch (doc ATR% cua BTC) khong con chay.
    """
    k = signal_klines(ex, cfg, "BTC/USDT:USDT")
    if k is None:
        return ex.fetch_ohlcv("BTC/USDT:USDT", "1h", 120), None
    return (resample_ohlcv(entry_model.frame(k), "1h", base_tf="15m"), entry_model.btc_context(k))


def warm_market(bot, cfg, syms) -> dict:
    """% tang cua MOI cap — bang diem can trung vi toan thi truong, khong chi cap dang xet.

    Vong quet chi doc `SCAN_BATCH` cap, nen luc moi khoi dong moi vong lay them toi da 3 dot
    (~36 cap): du du lieu sau vai vong ma khong don 150 request vao mot luc.
    """
    have = bot.exchange.klines_cached()
    lack = [s for s in syms if s not in have][:3 * max(int(getattr(cfg, "scan_batch", 0) or 0), 12)]
    if lack:
        pool = _fut.ThreadPoolExecutor(max_workers=max(1, int(os.getenv("SCAN_WORKERS", "16") or 16)))
        try:
            _fut.wait([pool.submit(bot.exchange.signal_klines, s) for s in lack],
                      timeout=float(cfg.round_timeout_sec))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        have = bot.exchange.klines_cached()
    return entry_model.market_context({s: have[s] for s in syms if s in have},
                                      time.time() * 1000.0, total=len(syms))


_CARD: dict = {}      # duong dan -> (mtime, bang diem)


def load_scorecard(cfg) -> dict:
    """Bang diem (doc lai khi file doi). Canh bao neu bang hoc voi SL/TP khac cau hinh dang chay."""
    path = Path(str(cfg.entry_scorecard_path))
    path = path if path.is_absolute() else Path(__file__).resolve().parent / path
    mt = path.stat().st_mtime
    if _CARD.get(path, (None,))[0] != mt:
        card = entry_model.load_card(path)
        _CARD[path] = (mt, card)
        o, oos = card["outcome"], card.get("out_of_sample") or {}
        log.info("BANG DIEM: hoc %s tu %s diem / %s cap; cham ngoai mau %+.3fR moi lenh duoc dong y",
                 card.get("trained_at"), card["data"]["points"], card["data"]["pairs"],
                 float(oos.get("er_agree") or 0.0))
        if (abs(float(o["sl_atr_mult"]) - float(cfg.sl_atr_mult)) > 1e-9
                or abs(float(o["tp_atr_mult"]) - float(cfg.tp_atr_mult)) > 1e-9):
            log.warning("BANG DIEM hoc voi SL %s / TP %s ATR nhung bot dang dung %s / %s — can hoc lai "
                        "(`tools/scorecard_train.py`)", o["sl_atr_mult"], o["tp_atr_mult"],
                        cfg.sl_atr_mult, cfg.tp_atr_mult)
    return _CARD[path][1]


def scorecard_gate(cfg, kl, direction: str, mkt, btc) -> dict:
    """(B-099) Moi chi bao cung cham diem; `enforce` ma khong dong y (hoac THIEU DU LIEU) thi chan."""
    mode = str(getattr(cfg, "entry_scorecard", "off") or "off")
    if mode not in ("shadow", "enforce"):
        return {"block": False, "reason": "", "info": {}}
    try:
        card = load_scorecard(cfg)
        if kl is None or btc is None:
            raise LookupError("khong co nen san that")
        if len(kl["ts"]) < entry_model.MIN_BARS:
            raise LookupError("cap moi niem yet, moi co %d/%d nen" % (len(kl["ts"]), entry_model.MIN_BARS))
        late = time.time() * 1000.0 - entry_model.BAR_MS - min(int(kl["ts"][-1]), int(btc["ts"][-1]))
        if late > entry_model.HOUR_MS:
            raise LookupError("nen cua cap nay hoac cua BTC da cu %.0f phut" % (late / 60000.0))
        if not (mkt or {}).get("ok"):
            raise LookupError("dang gom du lieu toan thi truong (%s/%s cap)"
                              % ((mkt or {}).get("n", 0), (mkt or {}).get("need", "?")))
        row = entry_model.last_row(entry_model.features(kl, btc, mkt))
        out = entry_model.decide(card, entry_model.score(card, row), direction,
                                 float(cfg.entry_scorecard_top_pct))
    except Exception as e:  # noqa: BLE001
        out = {"block": True, "reason": "bang diem chua cham duoc: %s" % str(e)[:120], "info": {}}
    return out if mode == "enforce" else dict(out, block=False)


def order_price(ex, cfg, sym: str, ref: float, real: bool) -> tuple:
    """(gia dat SL/TP, ly do bo qua). Tin hieu doc san that nhung lenh khop tren DEMO ⇒ lay gia demo;
    hai gia lech nhau qua `SIGNAL_MAX_DEV_PCT` thi bo qua cap do."""
    if not real or getattr(cfg, "dry_run", True) or not bool(getattr(ex, "testnet", False)):
        return ref, ""
    try:
        px = float(ex.last_price(sym))
    except Exception as e:  # noqa: BLE001
        return ref, "khong doc duoc gia san demo: %s" % str(e)[:90]
    lim = float(getattr(cfg, "signal_max_dev_pct", 1.0) or 0.0)
    dev = 100.0 * abs(px / ref - 1.0)
    if not (px > 0 and dev <= lim):                       # NaN cung phai bi chan
        return ref, "gia san demo %s lech gia that %s: %.2f%% > %.2f%%" % (px, ref, dev, lim)
    return px, ""


def _fetch_one(args):
    """Fetch 1 cap: ohlcv + tech + mtf + deriv + liq. Chay song song 4 cap.

    (12/10) deriv/liq duoc cache TTL 600s: moi cap = openInterest + premiumIndex
    + longShortRatio + forceOrders(weight 20!) ~ 4 request x 458 cap ~ 1800 req/vong
    -> chet rate-limit (FETCH_TIMEOUT ca vong). OI/funding/thanh ly la boi canh
    cham -> cache 10 phut la du; vong sau chi con ~1 request kline/cap.
    """
    bot, sym = args
    cfg = bot.cfg
    out: dict = {"sym": sym}
    try:
        out["kl"] = signal_klines(bot.exchange, cfg, sym)      # (B-099) nen san THAT
        out["df"] = (entry_model.frame(out["kl"], cfg.ohlcv_limit) if out["kl"] is not None
                     else bot.exchange.fetch_ohlcv(sym, cfg.timeframe, cfg.ohlcv_limit))
        out["t"] = technical_score(out["df"], cfg.atr_period)
        # (09/11, #4) MOC THOI GIAN tung nguon: khong co moc thi khong biet du lieu cu bao
        # lau (nen lay tu cache cua san van "trong nhu moi"). Nen = luc FETCH xong.
        out["candles_ts"] = time.time()
    except Exception as e:  # noqa: BLE001
        out["error"] = f"DATA_FAIL {str(e)[:120]}"
        return out
    try:
        out["mtf_b"] = mtf_trend(
            bot.exchange, sym, "1h", 60, base_df=out["df"], base_tf=cfg.timeframe
        )["bias"]
    except Exception:
        out["mtf_b"] = 0
    try:
        out["deriv"] = _cached_ctx(_DERIV_CACHE, ("deriv", sym), _CTX_TTL,
                                   fetch_oi_funding, sym)
        out["deriv_ts"] = float((_DERIV_CACHE.get(("deriv", sym)) or {}).get("at") or 0.0)
    except Exception:
        out["deriv"] = {"oi": 0.0, "oi_chg_24h": 0.0, "funding": 0.0, "ls_ratio": 0.0}
        out["deriv_ts"] = 0.0
    try:
        out["liq"] = _cached_ctx(_LIQ_CACHE, ("liq", sym), _CTX_TTL,
                                 fetch_liquidations, sym)
        out["liq_ts"] = float((_LIQ_CACHE.get(("liq", sym)) or {}).get("at") or 0.0)
    except Exception:
        out["liq"] = {"long_liq": 0.0, "short_liq": 0.0, "total": 0.0, "dominance": 0.0}
        out["liq_ts"] = 0.0
    return out


_DERIV_CACHE: dict = {}
_LIQ_CACHE: dict = {}
_CTX_TTL = 600.0  # 10 phut cho OI/funding/thanh ly (boi canh cham)


def _cached_ctx(cache: dict, key, ttl: float, fn, *args):
    """Cache TTL + jitter (0-240s/entry) de cac cap khong refetch dong loat.
    Mang loi -> keo dai TTL cu (khong bo ngang boi canh).

    (09/11, #4) `ts` la moc DU KIEN het han (co jitter) — KHONG dung lam "moc du lieu".
    Them `at` = thoi diem FETCH THAT de tinh tuoi du lieu (`freshness.age_sec`).
    """
    import time as _t
    now = _t.time()
    ent = cache.get(key)
    if ent is not None and now - ent["ts"] < ttl:
        return ent["v"]
    try:
        v = fn(*args)
        cache[key] = {"ts": now + (hash(str(key)) % 240), "at": now, "v": v}
        return v
    except Exception:  # noqa: BLE001
        if ent is not None:
            ent["ts"] = now   # khong spam retry
            return ent["v"]
        return None


def tg(bot_cfg, text: str) -> None:
    """Chi gui khi LIVE (DRY_RUN=false) co du token+chat; demo thi im lang."""
    try:
        if str(getattr(bot_cfg, "dry_run", True)).lower() in ("1", "true", "yes"):
            return
        tg_send(getattr(bot_cfg, "tg_token", ""), getattr(bot_cfg, "tg_chat", ""), text)
    except Exception:
        pass


def tg_round(bot_cfg, text: str) -> None:
    """Gui tom tat het vong — chi khi TELEGRAM_EVERY_ROUND=true (tranh spam)."""
    try:
        import os
        if os.getenv("TELEGRAM_EVERY_ROUND", "false").lower() not in ("1", "true", "yes"):
            return
        tg(bot_cfg, text)
    except Exception:
        pass


# ---- Phase 2: tang multi-AI agent (CHI CO VAN) -------------------------------
# Agent KHONG duoc doi qty/SL/TP/kill-switch: vote() chi tra ve y kien va duoc ghi
# vao journal (event=AGENT) de do luong ("shadow"). Muon cap quyen hanh dong thi
# phai la thay doi co chu dich + co so lieu shadow chung minh (xem README).
# CLI that (copilot) mat ~13s/luot => vote chay o LUONG RIENG, khong lam cham vong
# lap trading (xem _agent_submit).
_AGENTS: dict = {"layer": None, "failed": False, "pool": None, "pending": 0,
                 "dropped": 0}
_AGENT_AUTH: dict = {"ts": 0.0, "res": None}   # Phase 4: cache quyen veto
_AGENT_MAX_PENDING = 4   # hang doi toi da: vuot thi bo (khong de nghen bot)
_AGENT_TIMEOUT_HINT = 90.0

# (13/10) Lessons: cache `logs/lessons.json` (nap lai moi LESSONS_TTL_SEC) de chan
# som to hop dieu kien co bang chung am. Ghi lai so lan THUC SU chan ("applied") de
# phan biet "duoc dung" voi "chi doc" (ky luat autoharness).
_LESSONS: dict = {"ts": 0.0, "gates": set(), "n": 0, "hits": {}}
_LESSONS_TTL_SEC = 600.0


def _lessons_hint_for(cfg, pay: dict) -> dict:
    """(15/10) Nhoi BANG CHUNG LICH SU (lien quan) vao payload hoi dong.

    Truoc day hoi dong quyet dinh **MU**: `setup_payload` khong co truong nao ve lessons,
    nen moi phieu duoc dua ra ma khong thay ket qua cua chinh cac lenh tuong tu truoc do
    (do duoc `value_r` ~ 0 cho moi model — mot phan vi ly do nay).

    Chan token: toi da 5 muc ngan (xem `lessons.hint`). Thieu du lieu -> tra {} (fail-open:
    thieu bang chung KHONG duoc phep chan lenh).
    """
    try:
        import json as _json
        from pathlib import Path as _Pth
        import lessons as _LES
        bk = (_LESSONS.get("buckets") if isinstance(_LESSONS, dict) else None) or {}
        if not bk:
            p = _Pth(str(getattr(cfg, "lessons_path", "logs/lessons.json")))
            bk = (_json.loads(p.read_text(encoding="utf-8", errors="replace"))
                  .get("buckets") or {})
        h = _LES.hint(bk, strategy=str(pay.get("strategy") or ""),
                      setup=str(pay.get("setup_type") or pay.get("setup") or ""),
                      regime=str(pay.get("regime") or ""),
                      direction=str(pay.get("direction") or ""), max_nodes=5)
        return {"lessons_hint": h} if h else {}
    except Exception:  # noqa: BLE001
        return {}


def lessons_gate(cfg, *, strat: str, setup: str, regime: str, direction: str) -> dict:
    """To hop dieu kien nay co nam trong danh sach CHAN khong?

    Tra {'block': bool, 'reason': str}.

    NGUONG do `.env` quyet dinh (`LESSONS_MIN_N`, `LESSONS_MAX_AVG_R`) va duoc ap len
    `buckets` trong `logs/lessons.json` — KHONG dung truong `gates` cua file, vi file
    co the duoc sinh voi nguong khac (lech nguong = cong trong im lang, da gap 13/10).
    Nho vay nguong luon cong khai + doi duoc bang 1 dong `.env`.
    """
    if not bool(getattr(cfg, "lessons_enforce", False)):
        return {"block": False, "reason": ""}
    import time as _t
    now = _t.time()
    if now - float(_LESSONS["ts"]) > _LESSONS_TTL_SEC:
        _LESSONS["ts"] = now
        try:
            import json as _j
            from pathlib import Path as _P
            import lessons as _L
            d = _j.loads(_P(str(getattr(cfg, "lessons_path", "logs/lessons.json")))
                         .read_text(encoding="utf-8"))
            gates = _L.gate_list(
                d.get("buckets") or {},
                min_n=int(getattr(cfg, "lessons_min_n", 20)),
                max_avg_r=float(getattr(cfg, "lessons_max_avg_r", -0.20)))
            _LESSONS["gates"] = {str(g.get("key")) for g in gates}
            _LESSONS["detail"] = {str(g.get("key")): g for g in gates}
        except Exception:  # noqa: BLE001
            _LESSONS["gates"] = set()
            _LESSONS["detail"] = {}
    key = " | ".join([str(strat or "?"), str(setup or "?"),
                      str(regime or "?"), str(direction or "?")])
    if key not in _LESSONS["gates"]:
        return {"block": False, "reason": ""}
    g = (_LESSONS.get("detail") or {}).get(key) or {}
    _LESSONS["hits"][key] = int(_LESSONS["hits"].get(key, 0)) + 1
    return {"block": True,
            "reason": "bai hoc journal: %s avgR=%+.3f n=%s (da chan %d lan)"
                      % (key, float(g.get("avg_r") or 0.0), g.get("n"),
                         _LESSONS["hits"][key])}


def _agent_submit(job) -> bool:
    """Chay 1 job agent o luong rieng. Tra False neu hang doi day (bo qua job).

    Ly do: provider that (Copilot CLI) mat ~10-20s/luot; neu chay dong bo trong
    turbo_round thi vong quet bi cham => bo lo co hoi vao lenh o cac cap khac.
    """
    layer = _AGENTS.get("layer")
    if layer is None:
        return False
    if _AGENTS["pending"] >= _AGENT_MAX_PENDING:
        _AGENTS["dropped"] += 1
        log.warning("AGENTS: hang doi day (%d) -> bo 1 luot vote (dropped=%d)",
                    _AGENT_MAX_PENDING, _AGENTS["dropped"])
        return False
    pool = _AGENTS.get("pool")
    if pool is None:
        pool = _fut.ThreadPoolExecutor(max_workers=1)
        _AGENTS["pool"] = pool
    _AGENTS["pending"] += 1

    def _run():
        try:
            job()
        except Exception as e:  # noqa: BLE001
            log.warning("AGENTS: job loi (bo qua): %s", e)
        finally:
            _AGENTS["pending"] -= 1

    try:
        pool.submit(_run)
        return True
    except Exception:  # noqa: BLE001
        _AGENTS["pending"] -= 1
        return False


def agent_layer(cfg):
    """Lazy-init AgentLayer. Loi bat ky -> tat agent (khong anh huong trading)."""
    if not getattr(cfg, "agents_enabled", False):
        return None
    if _AGENTS["failed"]:
        return None
    if _AGENTS["layer"] is None:
        try:
            _AGENTS["layer"] = AgentLayer(cfg, log=log)
            _s = _AGENTS["layer"].stats()
            log.info("AGENTS: provider=%s model=%s shadow=%s (Phase 1: chi ghi nhan)",
                     _s["provider"], _s["model"], _s["shadow"])
        except Exception as e:  # noqa: BLE001
            _AGENTS["failed"] = True
            log.warning("AGENTS: khong khoi tao duoc (%s) -> tat", e)
            return None
    return _AGENTS["layer"]


def _provider_label(model: str) -> str:
    """Nhan provider THAT theo tien to model (14/10).

    `qwen/...`, `local/...`) -> journal/bao cao nhom sai provider, de gay hieu nham
    "copilot van dang lam viec" trong khi copilot da het quota tu lau.
    """
    return provider_of(model)      # (24/12, B-109) phieu Gemini qua Antigravity tung bi ghi la `copilot`


def agent_vote_setup(cfg, sym: str, direction: str, alpha: float, strat: str,
                     tech: dict, senti, regime: str, decision_id: str = "",
                     data_age: dict | None = None) -> None:
    """Ghi y kien agent cho 1 setup — CHAY NEN, khong doi hanh vi/khong chan.

    Che do (AGENTS_COUNCIL):
      - False (mac dinh): macro + critic doc lap (nhu cu).
      - True: HOI DONG — macro -> critic (doc y kien macro) -> arbiter (chu toa),
        quy tac quorum tat dinh trong agents._final_from_council. Ket qua arbiter
        duoc ghi voi status="COUNCIL" de do RIENG bang chung cap quyen veto
        (AGENT_VETO_SOURCE=COUNCIL).
    AGENT_TG_VOTES=true: gui tom tat phien hop (hoac 2 phieu) len Telegram.
    """
    layer = agent_layer(cfg)
    if layer is None:
        return
    try:
        pay = setup_payload(sym, direction, alpha, strat, tech,
                            {"score": getattr(senti, "score", 0.0),
                             "urgent_bearish": getattr(senti, "urgent_bearish", 0)},
                            regime)
    except Exception as e:  # noqa: BLE001
        log.warning("AGENTS: payload loi (bo qua): %s", e)
        return
    try:                       # (15/10) bang chung LICH SU cho hoi dong (da chan token)
        pay.update(_lessons_hint_for(cfg, pay))
    except Exception:  # noqa: BLE001
        pass
    # (09/11, #4) "Tuoi du lieu" phai nam TRONG context: hoi dong can biet phan nao da cu
    # de khong danh dong gia tri nhu nhau cho nen 20 giay va nen 3 gio.
    if data_age:
        pay["data_age"] = {str(k): v for k, v in dict(data_age).items()}
        pay["data_stale"] = sorted(k for k, v in dict(data_age).items()
                                   if str((v or {}).get("level")) in ("stale", "dead"))

    use_council = bool(getattr(cfg, "agents_council", False))
    tg_votes = bool(getattr(cfg, "agent_tg_votes", False))
    # (09/11, B-045) Cung 1 `decision_id` cho MOI phieu cua cung 1 setup ⇒ ghep
    # phieu <-> lenh la tra cuu chinh xac (xem `council_evals.pair_cases`).
    _did = str(decision_id or "")

    def _tg_once(text: str) -> None:
        if not (tg_votes and text):
            return
        try:
            tg(cfg, text[:900])
        except Exception:  # noqa: BLE001
            pass

    if use_council and bool(getattr(cfg, "agents_council_multi_model", False)):
        # cho council_decision 1 model 3 vai. Model treo/loi = phieu trang (fail-open).
        # Ket qua ghi vao journal voi status="COUNCIL" de tich luy bang chung cap
        # quyen veto. Van la SHADOW (agents_shadow=true, khong chan lenh).
        def _job_multi():
            res = multi_model_council(cfg, pay, role="critic", log=log)
            hit = False
            for mname, dec in (res.get("votes") or {}).items():
                if dec is None:
                    continue
                # (14/10) `votes` la DICT (da to_dict) -> doc cache_hit theo ca 2 dang.
                ch = dec.get("cache_hit") if isinstance(dec, dict) else getattr(dec, "cache_hit", False)
                hit = hit or bool(ch)
                layer.log_decision(dec, extra={
                    "symbol": sym, "direction": direction,
                    "status": "COUNCIL", "model": mname,
                    "provider": _provider_label(mname),
                    "decision_id": _did,
                    "final_action": res.get("action")})
            # Log ca model treo (abstained) de co so lieu day du
            skipped = res.get("skipped") or {}
            for mname in (res.get("abstained") or []):
                # (15/10) Model bi danh sach SKIP loai: ghi LY DO that (khong phai "treo").
                note = ("bo qua: " + str(skipped.get(mname))
                        if mname in skipped else "treo/loi/het gio")
                d = Decision(role="critic", agent=mname, action="NO_OPINION",
                              note=note, ts=time.time())
                layer.log_decision(d, extra={
                    "symbol": sym, "direction": direction,
                    "status": "COUNCIL", "model": mname,
                    "provider": _provider_label(mname),
                    "decision_id": _did,
                    "abstained": True, "final_action": res.get("action")})
            action = str(res.get("action") or "NO_OPINION").upper()
            conf = float(res.get("confidence") or 0)
            why = str(res.get("why") or "")
            n_votes = len(res.get("votes") or {})
            if action == "VETO":
                log.warning("MULTI-COUNCIL VETO %s %s (conf=%.2f, %d/%d model) [shadow]",
                            direction, sym, conf, n_votes,
                            n_votes + len(res.get("abstained") or []))
            if not hit:
                _tg_once(f"🧠 MULTI-COUNCIL {sym.split('/')[0]} {direction.upper()} -> "
                         f"{action} (conf={conf:.2f}, {n_votes} model: {why})")
        _agent_submit(_job_multi)
        return
    elif use_council:
        def _job_council():
            res = council_decision(layer, pay, log=log)
            hit = False
            for role in COUNCIL_ROLES:
                d = (res.get("stages") or {}).get(role)
                if d is None:
                    continue
                hit = hit or bool(d.cache_hit)
                layer.log_decision(d, extra={
                    "symbol": sym, "direction": direction, "stage": role,
                    "consensus": res.get("consensus"),
                    "decision_id": _did,
                    "final_action": res.get("action"),
                    "status": "COUNCIL" if role == "arbiter" else "SETUP"})
            if res.get("action") == "VETO":
                log.warning("COUNCIL VETO %s %s (%s, conf=%.2f) [shadow]", direction, sym,
                            res.get("consensus"), float(res.get("confidence") or 0))
            if not hit:                      # chi gui khi co cuoc goi THAT (khong cache)
                _tg_once(council_summary_text(sym, direction, res))

        _agent_submit(_job_council)
        return

    def _job():
        lines = []
        cached = False
        for role in ("macro", "critic"):
            d = layer.vote(role, pay)
            cached = cached or bool(d.cache_hit)
            layer.log_decision(d, extra={"symbol": sym, "direction": direction,
                                         "status": "SETUP", "decision_id": _did})
            lines.append(f"{role}: {d.action} {float(d.confidence or 0):.2f}")
            if d.action == "VETO":
                log.warning("AGENT %s VETO %s %s (conf=%.2f): %s [shadow=%s]",
                            role, direction, sym, d.confidence,
                            "; ".join(d.reasons)[:120], d.shadow)
        if not cached:
            _tg_once(f"🧠 AGENTS {sym.split('/')[0]} {direction.upper()} -> "
                     + " | ".join(lines))

    _agent_submit(_job)


def agent_authority_cached(cfg, ttl_sec: float = 3600.0) -> dict:
    """Phase 4: cache ket qua cap quyen veto (tinh tu journal, khong ton LLM)."""
    import time as _t
    now = _t.time()
    if _AGENT_AUTH["res"] is not None and (now - _AGENT_AUTH["ts"]) < ttl_sec:
        return _AGENT_AUTH["res"]
    try:
        from agents import agent_authority as _auth
        res = _auth(str(getattr(cfg, "agent_journal_path", "logs/journal.jsonl")),
                    min_n=int(getattr(cfg, "agent_veto_min_n", 10) or 10),
                    min_n_allow=int(getattr(cfg, "agent_veto_min_allow", 10) or 10),
                    min_gap=float(getattr(cfg, "agent_veto_min_gap", 0.15) or 0.15),
                    status=str(getattr(cfg, "agent_veto_source", "SETUP") or "SETUP"),
                    rule=str(getattr(cfg, "agent_veto_rule", "two_cohort") or "two_cohort"),
                    baseline_min_n=int(getattr(cfg, "agent_veto_baseline_min_n", 30) or 30))
    except Exception as e:  # noqa: BLE001
        res = {"granted": False, "reason": f"loi tinh authority: {str(e)[:80]}"}
    _AGENT_AUTH["ts"] = now
    _AGENT_AUTH["res"] = res
    if res.get("granted"):
        log.warning("AGENTS: DA CAP QUYEN VETO (%s)", res.get("reason"))
    return res


def agent_veto(cfg, sym: str, direction: str, alpha: float, strat: str, tech: dict,
               senti, regime: str, decision_id: str = "") -> dict:
    """Phase 4 (opt-in): hoi agent DONG BO truoc khi mo lenh -> co the BO QUA lenh.

    An toan:
      * CHI chay khi `AGENTS_VETO_ENABLED=true` VA authority da duoc cap (bang chung
        shadow: nhom VETO te hon ALLOW >= min_gap, n >= min_n);
      * (13/10) CHAN CUNG khi bang chung NGUOC DAU: neu `gap_vs_baseline <= 0`
        (nhom bi veto KHONG te hon baseline) thi KHONG BAO GIO chan — vi luc do veto
        dang chan nham lenh tot (do that 13/10: COUNCIL veto avgR +0.0717 vs baseline
        -0.0050 ⇒ veto NGUOC DAU). Veto chi duoc PHEP bo qua lenh (giam rui ro) —
        khong tang size, khong doi SL/TP, khong dong lenh;
      * loi/timeout/het ngan sach -> KHONG chan (fail-open).
    Tra {"block": bool, "reason": str, "decision": dict|None}.
    """
    if not getattr(cfg, "agents_veto_enabled", False):
        return {"block": False, "reason": "veto dang TAT (AGENTS_VETO_ENABLED=false)",
                "decision": None}
    layer = agent_layer(cfg)
    if layer is None:
        return {"block": False, "reason": "agent khong khoi tao duoc", "decision": None}
    auth = agent_authority_cached(cfg)
    if not auth.get("granted"):
        return {"block": False, "reason": "chua duoc cap quyen: " + str(auth.get("reason")),
                "decision": None}
    # (13/10) Chot chan cuoi: bang chung phai KHONG nguoc dau so voi baseline.
    # Chi ap khi CO truong nay (tuong thich voi dict cu / test gia khong co truong).
    _gb = auth.get("gap_vs_baseline")
    if _gb is not None and float(_gb) <= 0:
        log.error("AGENT VETO: bang chung NGUOC DAU (veto avgR=%+.4f >= baseline %+.4f) "
                  "-> KHONG chan lenh nao; xem `python agents.py --authority --rule baseline`",
                  float(auth.get("veto_avg_r") or 0.0),
                  float(auth.get("baseline_avg_r") or 0.0))
        return {"block": False, "reason": "bang chung veto nguoc dau (fail-safe)", "decision": None}
    try:
        from agents import Decision, setup_payload, veto_decision
        pay = setup_payload(sym, direction, alpha, strat, tech,
                            {"score": getattr(senti, "score", 0.0),
                             "urgent_bearish": getattr(senti, "urgent_bearish", 0)},
                            regime)
        v = veto_decision(cfg, layer, pay)
        dec = v.get("decision") or {}
        if v.get("block"):
            d = Decision(**{k: dec.get(k) for k in
                            ("role", "agent", "action", "confidence", "reasons",
                             "risk_flags", "provider", "model", "shadow", "cache_hit",
                             "latency_ms", "tokens_in", "tokens_out", "cost_usd",
                             "ts", "note", "raw_text") if k in dec})
            layer.log_decision(d, extra={"symbol": sym, "direction": direction,
                                         "status": "VETO_ENFORCED",
                                         "decision_id": str(decision_id or ""),
                                         "reason_code": RC.code_for_status("VETO_ENFORCED")})
            reason = "; ".join(d.reasons)[:140]
            log.warning("AGENT VETO CHAN LENH %s %s (conf=%.2f): %s",
                        direction, sym, d.confidence, reason)
            return {"block": True, "reason": reason, "decision": dec}
        return {"block": False, "reason": "agent khong phan doi", "decision": dec}
    except Exception as e:  # noqa: BLE001
        log.warning("AGENTS veto loi (bo qua, khong chan): %s", e)
        return {"block": False, "reason": f"loi: {str(e)[:100]}", "decision": None}


def agent_vote_review(cfg, sym: str, direction: str, r_multiple: float, won: bool,
                      reason: str, strat: str, extra: dict | None = None,
                      decision_id: str = "") -> None:
    """Ghi y kien review sau khi dong lenh — CHAY NEN, chi ghi nhan.

    `extra` (01/10): truoc day review chi duoc gui symbol/direction/R/strategy ->
    agent tra NO_OPINION "thieu du lieu" (strategy=NONE, khong co entry/SL/TP/MFE).
    Nay gui them entry/sl/tp/mfe_r/pnl/partial de agent rut duoc bai hoc that.
    """
    layer = agent_layer(cfg)
    if layer is None:
        return
    # (13/10) Provider cua review dang BI CHAN (vd Copilot het quota thang) -> bo qua
    # NGAY, khong goi. Do that: 48h co 134 ban ghi review 100% NO_OPINION voi ly do
    # "agent dang TAT: ... copilot CLI ... quota" = ton 1 cuoc goi + rac journal moi
    # lan dong lenh, khong dem lai gi.
    try:
        from agents import _provider_blocked as _blocked
        prov = str(getattr(getattr(layer, "provider", None), "name", "") or "")
        if prov:
            why = _blocked(prov, cfg)
            if why:
                log.info("AGENTS review BO QUA: provider '%s' dang bi chan (%s)", prov, why)
                return
    except Exception:  # noqa: BLE001
        pass
    try:
        _ex = dict(extra or {})
        # (09/11, #7) Noi review voi LENH da dong: cung `decision_id` ⇒ phieu hau kiem
        # khong con "mo coi" (truoc day khong co khoa nao).
        if decision_id:
            _ex["decision_id"] = str(decision_id)
        pay = review_payload(sym, direction, r_multiple, won, reason, strat, _ex)
    except Exception as e:  # noqa: BLE001
        log.warning("AGENTS: payload review loi (bo qua): %s", e)
        return

    def _job():
        d = layer.vote("review", pay)
        layer.log_decision(d, extra={"symbol": sym, "direction": direction,
                                     "status": "CLOSED",
                                     "decision_id": str(decision_id or "")})

    _agent_submit(_job)


_MARGIN_DONE: dict = {}   # (16/10) cap -> margin type da dat trong phien (tranh goi lai)


ARM_TRIES = 3                      # so luot dat SL/TP cho lenh vua khop, cach nhau 1 giay
NO_SL_PAUSE_SEC = 1800.0           # san khong nhan lenh cat lo -> nghi mo lenh moi 30 phut


def entry_hold(bot) -> dict | None:
    """(28/12, B-119/B-120) Ly do tam KHONG mo lenh moi; None = mo binh thuong."""
    if getattr(bot, "_adopt_due", ""):
        return {"symbol": "-", "status": "SKIP_DATA", "reason": bot._adopt_due}
    left = float(getattr(bot, "_no_sl_until", 0.0) or 0.0) - time.time()
    if left > 0:
        return {"symbol": "-", "status": "PAUSED", "reason_code": "SL_TP_MISSING",
                "reason": "san vua khong nhan lenh cat lo, nghi them %d phut" % (left // 60 + 1)}
    return None


def arm_new(bot, sym: str) -> bool | None:
    """(28/12, B-120) Dat SL/TP cho vi the VUA khop; hong thi thu lai ngay, khong doi vong sau.

    True = san dang giu lenh cat lo (thieu TP thi `_rearm_missing` dat bu) · False = CHAC CHAN khong
    co lenh cat lo · None = khong doc duoc (vi the van trong so sach, phut sau soi lai).
    """
    ex, pos, mt = bot.exchange, bot.portfolio.positions[sym], bot.managed[sym]
    _PROT_TRY.pop(sym, None)                  # dem loi cua vi the CU tren cap nay khong duoc lam cham
    _PROT_FAIL.pop(sym, None)
    legs, known = ("sl", "tp"), True
    for i in range(ARM_TRIES):
        if i:
            time.sleep(1.0)
        heartbeat({"phase": "arm", "symbol": sym})
        if known:                             # khong doc duoc thi khong dat them: de trung lenh (B-071)
            try:
                record_protection(mt, ex.stop_tp_orders(sym, pos.direction, pos.qty, pos.sl, pos.tp,
                                                        cancel_first=not i, legs=legs))
                return True
            except Exception as e:  # noqa: BLE001
                log.warning("dat %s cho %s loi (luot %d/%d): %s", "+".join(legs).upper(), sym,
                            i + 1, ARM_TRIES, str(e)[:160])
        prot = ex.fetch_protection(sym) or {}
        known = not prot.get("unknown")
        legs = tuple(k for k in ("sl", "tp") if not prot.get(k))
        if known and not legs:
            return True
    return None if not known else "sl" not in legs


def open_protected(bot, cfg, sym: str, direction: str, qty: float, lv: dict, strat) -> dict:
    """(28/12, B-120) Duong DUY NHAT mo lenh cua vong quet: ghi so -> gui lenh -> SL/TP ngay.

    1. Vi the sap mo duoc ghi vao `managed_state.json` TRUOC khi gui lenh: bot bi tat giua chung thi
       lan bat lai van nhan ra lenh cua minh. Truoc day file chi luu cuoi vong ⇒ vi the thanh "cua
       nguon khac", khong ai dat SL/TP (ADOPT_EXTERNAL_POSITIONS=false).
    2. Loi mang ma khong biet da khop chua: giu ban ghi + `_adopt_due` ⇒ doc lai san truoc khi mo
       them; co vi the thi nhan voi dung SL/TP da tinh, khong co thi ban ghi tu bi xoa.
    3. SL/TP dat ngay sau khi khop, truoc khi hoi gia khop, ghi nhat ky, Telegram va hoi dong AI.
    """
    ex = bot.exchange
    pos = Position(sym, direction, lv["entry"], qty, lv["sl"], lv["tp"])
    mt = new_trade(sym, direction, lv["entry"], qty, lv["sl"], lv["tp"])
    mt.strategy = str(strat or "NONE")        # (19/11, B-060) song qua restart
    bot.managed[sym] = mt
    if not ms_save(cfg.managed_state_path, bot):
        bot.managed.pop(sym, None)
        return {"status": "ORDER_FAILED", "reason": "khong ghi duoc file state -> chua gui lenh"}
    order, err = None, ""
    try:
        order = ex.market_entry(sym, direction, qty)
    except Exception as e:  # noqa: BLE001
        err = str(e)[:200] or type(e).__name__
        if order_rejected(e):                 # chac chan khong vao: co vi the thi la cua nguon khac
            bot.managed.pop(sym, None)
            ms_save(cfg.managed_state_path, bot)
            return {"status": "ORDER_FAILED", "reason": err}
        # P0-4: loi mang co the xay ra SAU khi san da khop -> kiem tra vi the THAT.
        # Neu khong kiem tra, vong sau bot se mo them 1 lenh nua = gap doi risk va
        # vi the "mo ho" khong ai quan ly.
        landed = ex.position_qty(sym, direction=direction)
        if not landed:
            bot._adopt_due = "chua ro lenh vao %s da khop chua" % sym
            log.error("LENH VAO %s KHONG RO ket qua (%s) -> doc lai vi the tren san truoc khi "
                      "mo them lenh", sym, err[:120])
            return {"status": "ORDER_FAILED", "reason": err}
        pos.qty = mt.qty = mt.init_qty = float(landed)
        log.warning("TURBO OPEN %s %s bao loi nhung vi the DA mo qty=%s -> "
                    "ghi nhan (recovered)", direction, sym, landed)
    # Bypass MAX_POSITIONS: ghi thang vao portfolio (van cam trung symbol)
    bot.portfolio.positions[sym] = pos
    armed = arm_new(bot, sym)
    # (27/11, B-075) Gia vao THAT (khop trung binh) thay cho gia KE HOACH: moi moc
    # R/BE/partial va cot `entry` trong journal lay tu day. Truoc day plan price bi
    # lech so voi san (MOG 0.07926 vs 0.07963) ⇒ R sai theo. San khong tra
    # `average` ⇒ (24/12, B-106) hoi lai dung lenh do; van khong co thi giu gia ke hoach.
    fill = entry_fill(ex, sym, order)
    if fill > 0:
        lv = {**lv, "entry": float(fill)}
        pos.entry = mt.entry = lv["entry"]
    else:
        log.warning("GIA KHOP %s: san khong tra gia, nhat ky ghi gia ke hoach %s", sym, lv["entry"])
    ms_save(cfg.managed_state_path, bot)      # gia khop + clientOrderId cua lenh bao ve
    return {"status": "OPENED", "qty": pos.qty, "lv": lv, "order": order, "armed": armed,
            "recovered": bool(err), "reason": err}


def close_unprotected(bot, cfg, sym: str) -> dict:
    """(28/12, B-120) San KHONG nhan lenh cat lo cho vi the vua mo ⇒ dong ngay, nghi mo lenh moi.

    Giu lai thi vi the chi co bot canh bang phan mem (3-5 phut/lan, bot tat la het). Mo tiep cap
    khac cung vo ich: loi nay la cua san/tai khoan, khong rieng cap nao.
    """
    mt = bot.managed[sym]
    bot._no_sl_until = time.time() + NO_SL_PAUSE_SEC
    _last_close[sym] = time.time()
    _pending_feats.pop(sym, None)
    try:
        px = bot._guard_price(sym)
    except Exception:  # noqa: BLE001
        px = mt.entry
    bot._record_exit(sym, mt, px, "NO_SL")
    ms_save(cfg.managed_state_path, bot)
    why = ("san khong nhan lenh cat lo cho %s: %s, ngung mo lenh moi %d phut"
           % (sym, "CHUA dong duoc, bot tiep tuc canh va thu lai" if sym in bot.portfolio.positions
              else "da dong lenh ngay", NO_SL_PAUSE_SEC // 60))
    log.error("KHONG CO SL: %s", why)
    tg(cfg, "[CANH BAO] " + why)
    return {"symbol": sym, "status": "NO_SL", "reason": why, "reason_code": "SL_TP_MISSING"}


def turbo_round(bot: TradingBot) -> list[dict]:
    """Moi cap chua co vi the -> tu danh gia doc lap -> mo lenh neu dat alpha."""
    cfg = bot.cfg
    # (16/10) Cong tam dung vao lenh: doc LAI MOI VONG (xem `entries_gate`). Vi the dang mo
    # VAN duoc quan ly (manage_open_positions chay o vong khac) — chi khong mo lenh MOI.
    _paused, _why = entries_gate.paused(cfg)
    if _paused:
        log.warning("ENTRIES PAUSED: %s -> bo qua vong danh gia (khong mo lenh moi)", _why)
        heartbeat({"phase": "entries_paused", "reason": _why[:120]})
        return [{"symbol": "-", "status": "PAUSED", "reason": _why,
                 "reason_code": RC.code_for_status("PAUSED")}]
    _hold = entry_hold(bot)
    if _hold:
        log.warning("CHUA mo lenh moi: %s", _hold["reason"])
        heartbeat({"phase": "entries_held", "reason": _hold["reason"]})
        return [{"reason_code": RC.code_for_status(_hold["status"]), **_hold}]
    # (19/11, B-068) Do tre truoc khi quet: ngay sau restart hoac ngay sau khi ban IP het
    # han, tai trong weight cua cua so 1 phut dang sat tran ⇒ quet ngay = cham `-1003`
    # (do that: 11:18 -> 11:59 -> 20:30). `SCAN_WARMUP_SEC` (0 = khong cho).
    global _scan_seq, _scan_first, _resume_after_ban
    _wait = SP.warmup_seconds(getattr(cfg, "scan_warmup_sec", 0),
                              first_round=_scan_first,
                              just_unbanned=_resume_after_ban)
    if _wait > 0:
        log.warning("SCAN warmup: cho %.0fs truoc vong quet (tai trong IP vua reset)", _wait)
        heartbeat({"phase": "warmup", "sec": int(_wait)})
        time.sleep(_wait)
    _scan_first = False
    _resume_after_ban = False
    syms = active_symbols(cfg)  # SYMBOLS + EXTRA_SYMBOLS (env) — giu nguong mo lenh nguyen
    if not cfg.dry_run and (not bool(getattr(cfg, "adopt_external_positions", True))
                            or str(getattr(cfg, "adopt_skip_symbols", "") or "").strip()):
        _ex_rows = bot.exchange.fetch_positions()
        if _ex_rows or not getattr(bot.exchange, "last_error", ""):
            bot._external_open = external_open_symbols(_ex_rows, bot.portfolio.positions)
    busy_syms = set(bot.portfolio.positions) | (
        set(getattr(bot, "_external_open", ()) or ()) & set(syms)
    )
    # (19/11, B-068) Chia danh sach thanh TUNG DOT: 2 instance chung 1 IP, 40 cap/vong lam
    # tai trong weight sat tran ⇒ `-1003` (moi request trong luc bi chan lai cong gio).
    # `SCAN_BATCH` (0 = quet het nhu cu); vi the dang mo / cap trung lap khong chiem dot quet.
    _batch = int(getattr(cfg, "scan_batch", 0) or 0)
    todo_all = [s for s in syms if s not in busy_syms]
    if _batch > 0 and len(todo_all) > _batch:
        todo = SP.pick_scan_batch(todo_all, _batch, _scan_seq)
        _scan_list = [s for s in syms if s in busy_syms] + todo
        log.info("SCAN batch: %d/%d cap (dot so %d)", len(todo), len(todo_all), _scan_seq)
    else:
        todo = todo_all
        _scan_list = syms
    _scan_seq += 1
    bot._max_atr_pct = 0.0  # P0-2: ATR% lon nhat trong vong -> cho kill-switch bien dong
    senti = bot.sentiment.get(cfg.cryptopanic_token)
    results: list[dict] = []
    bal_now = bot.exchange.fetch_balance_usdt() if not cfg.dry_run else cfg.balance_usdt
    live_bal = bal_now
    if live_bal is not None and live_bal > 0:
        bot.balance = min(cfg.balance_usdt, live_bal) / 1.0
    elif not bot.equity_known:
        # (28/12, B-117) Vua bat len, chua doc duoc von that lan nao: `bot.balance` dang la
        # BALANCE_USDT (1000) => vi LIVE ~45 USDT se vao lenh to gap ~22 lan.
        _why = "chua doc duoc von that tren san"
        log.warning("BO QUA vong quet: %s -> khong mo lenh moi", _why)
        return [{"symbol": "-", "status": "SKIP_DATA", "reason": _why,
                 "reason_code": RC.code_for_status("SKIP_DATA")}]
    # BTC regime 1 lan/vong (cache 60s) — 4 cap dung chung, KHONG fetch lai 4 lan
    regime_b = 0.0
    try:
        if time.time() - _btc_cache.get("ts", 0) > 60 or _btc_cache.get("df") is None:
            _btc_cache["df"], _btc_cache["ctx"] = btc_frames(bot.exchange, cfg)
            _btc_cache["ts"] = time.time()
        btc_df = _btc_cache["df"]
        # (11/10) ATR% cua BTC = thuoc do bien dong TOAN THI TRUONG cho kill-switch.
        # Truoc day chot bien dong dung ATR **lon nhat trong cac cap dang quet** ⇒ voi ~460 cap
        # thi LUON co cap > 2% ⇒ trip lien tuc (da gap that 11/10 16:15 "volatility ATR 2.86%").
        _bt = technical_score(btc_df, cfg.atr_period)
        bot._btc_atr_pct = float(_bt.get("atr_pct") or 0.0)
        regime_b = 1.0 if float(btc_df["close"].iloc[-1]) > float(
            btc_df["close"].rolling(50).mean().iloc[-1]) else -1.0
    except Exception as e:  # noqa: BLE001
        regime_b = 0.0
        log.warning("BTC regime khong tinh duoc (chot bien dong dung so cu): %s", str(e)[:120])
    # Song song hoa: fetch toan bo cap chua co vi the cung luc
    fetched: dict[str, dict] = {}
    if todo:
        # (11/10) TRAN so luong fetch song song: voi ~450 cap, `max_workers=len(todo)` se
        # tao 450 thread + 450 ket noi dong thoi -> de bi san chan rate-limit/timeout.
        # `SCAN_WORKERS` (mac dinh 16) giu tai o muc an toan; tang khi may khoe + cap it.
        _sw = int(os.getenv("SCAN_WORKERS", "16") or 16)
        todo_workers = max(1, min(len(todo), _sw))
        # P0-watchdog: 1 HTTP call treo se chan CA vong lap (pool.map khong timeout).
        # -> gioi han thoi gian cho ca cum fetch; cap nao qua han thi bo qua vong nay.
        pool = _fut.ThreadPoolExecutor(max_workers=todo_workers)
        try:
            futs = {pool.submit(_fetch_one, (bot, s)): s for s in todo}
            done, pending = _fut.wait(futs, timeout=float(cfg.round_timeout_sec),
                                      return_when=_fut.ALL_COMPLETED)
            for fut in done:
                try:
                    r = fut.result()
                    fetched[r["sym"]] = r
                except Exception as e:  # noqa: BLE001
                    fetched[futs[fut]] = {"sym": futs[fut],
                                          "error": f"FETCH_FAIL {str(e)[:100]}"}
            for fut in pending:
                fetched[futs[fut]] = {"sym": futs[fut],
                                      "error": "FETCH_TIMEOUT round_timeout_sec"}
                log.warning("fetch %s qua han %ss -> bo qua vong nay",
                            futs[fut], cfg.round_timeout_sec)
        finally:
            pool.shutdown(wait=False)
    mkt = None                # (B-099) boi canh toan thi truong cho bang diem
    if (str(getattr(cfg, "entry_scorecard", "off")) in ("shadow", "enforce")
            and _btc_cache.get("ctx") is not None):
        mkt = warm_market(bot, cfg, syms)
        if not mkt["ok"]:
            log.info("BANG DIEM: dang gom du lieu toan thi truong %d/%d cap", mkt["n"], mkt["need"])
    for sym in _scan_list:
        if sym in bot.portfolio.positions:
            results.append({"symbol": sym, "status": "SKIP_OPEN"})
            continue
        if sym in busy_syms:
            results.append({"symbol": sym, "status": "SKIP_OPEN",
                            "reason": "da co vi the ngoai bot tren san — bo qua de xet cap khac",
                            "reason_code": "DUP_SYMBOL"})
            continue
        # Cooldown: tranh vao lai ngay sau khi SL/TP tren cung cap (chong overtrade).
        if sym in _last_close and (time.time() - _last_close[sym]) < cfg.cooldown_sec:
            results.append({"symbol": sym, "status": "COOLDOWN"})
            continue
        # (15/11, B-057) Cooldown THEO CAP doc tu JOURNAL: cap vua THUA thi khong vao lai trong
        # `PAIR_COOLDOWN_MIN` phut. Khac cai tren (RAM, doi xung, mat khi restart) ⇒ day la thu
        # duy nhat con hieu luc sau khi bot restart giua luc cap do vua SL.
        _cd, _cd_why = entries_gate.in_cooldown(sym, cfg)
        if _cd:
            results.append({"symbol": sym, "status": "COOLDOWN", "reason": _cd_why,
                            "reason_code": "COOLDOWN"})
            continue
        fr = fetched.get(sym, {})
        if fr.get("error"):
            results.append({"symbol": sym, "status": "DATA_FAIL", "reason": fr["error"]})
            continue
        try:
            df = fr["df"]
            t = fr["t"]
        except Exception as e:  # noqa: BLE001
            results.append({"symbol": sym, "status": "DATA_FAIL", "reason": str(e)[:120]})
            continue
        bot._max_atr_pct = max(float(getattr(bot, "_max_atr_pct", 0.0)),
                               float(t.get("atr_pct") or 0.0))
        # (11/10) Bo qua TUNG CAP qua bien dong (thay vi trip kill-switch toan cuc): quet ~460 cap
        # thi luon co vai cap ATR cao — chi nen KHONG vao lenh cap do, khong dung ca bot.
        _atr = float(t.get("atr_pct") or 0.0)
        _atr_max = float(getattr(cfg, "max_atr_pct", 0.02) or 0.02)
        if _atr >= _atr_max:
            results.append({"symbol": sym, "status": "SKIP_VOL",
                            "reason": "ATR %.2f%% >= %.2f%% (bien dong cao)"
                                      % (100.0 * _atr, 100.0 * _atr_max)})
            continue
        # (09/11, #4 REPO_IDEAS §29.3) TUOI DU LIEU theo tung nguon: nen phai tuoi, con
        # OI/thanh ly/tin tuc chi la boi canh (cu thi GHI RO trong context, khong chan).
        # Truoc day khong co buoc nay ⇒ nen 20 giay va nen 3 gio cho ra cung quyet dinh.
        _now = time.time()
        _ages: dict = {"candles": freshness.age_sec(fr.get("candles_ts"), _now)}
        for _src, _key in (("deriv", "deriv_ts"), ("liq", "liq_ts")):
            if fr.get(_key):
                _ages[_src] = freshness.age_sec(fr.get(_key), _now)
        _news_ts = getattr(senti, "ts", None)
        if _news_ts:
            _ages["news"] = freshness.age_sec(_news_ts, _now)
        _fresh = freshness.evaluate(_ages, freshness.ttl_from_cfg(cfg, cfg.timeframe),
                                    freshness.hard_mult_from_cfg(cfg))
        # (15/11, RESEARCH muc 11) THUNG LO du lieu: `age_sec` chi biet nen CU, khong biet nen
        # BI THIEU o giua (chuoi bi gay ⇒ chi so sai ma van "tuoi"). Chi ghi nhan + canh bao,
        # KHONG chan lenh (thieu vai nen chua chac da sai huong).
        try:
            # (B-104) pandas 3 giu cot `ts` theo mili giay, chia 1e9 thi ca chuoi thanh 1 moc ⇒ luon "du 1/1 nen"
            _stamps = [x / 1000.0 for x in to_epoch_ms(fr["df"]["ts"]).tolist()]
        except Exception:  # noqa: BLE001
            _stamps = []
        _gaps = freshness.candle_gaps(_stamps, cfg.timeframe)
        if _gaps["missing"]:
            log.warning("NEN THUNG LO %s: thieu %d/%d nen (phu %.0f%%, lo lon nhat %.0fs)",
                        sym, _gaps["missing"], _gaps["expected"],
                        100.0 * _gaps["coverage"], _gaps["max_gap_sec"])
        if not _fresh["ok"]:
            _why = ("du lieu CHET: %s (tuoi/ttl vuot %.0fx) — khong quyet dinh tren du lieu nay"
                    % (", ".join(_fresh["blocking"]), freshness.hard_mult_from_cfg(cfg)))
            if bool(getattr(cfg, "data_ttl_enforce", True)):
                results.append({"symbol": sym, "status": "SKIP_STALE", "reason": _why,
                                "data_age": _fresh["by_source"]})
                continue
            log.warning("DATA CU (van chay vi DATA_TTL_ENFORCE=false): %s %s", sym, _why)
        mtf_b = fr.get("mtf_b", 0)
        deriv = fr.get("deriv", {})
        liq = fr.get("liq", {})
        alpha = composite_alpha(t["score"], senti.score, cfg.w_tech, cfg.w_sent)
        direction = "LONG" if alpha > 0 else ("SHORT" if alpha < 0 else "FLAT")
        if abs(alpha) < cfg.min_alpha_score or direction == "FLAT":
            results.append({"symbol": sym, "status": "WAIT",
                            "reason": f"alpha {alpha} < min {cfg.min_alpha_score}"})
            continue
        # Urgent macro veto: chi chan LONG khi QUA NHIEU tin khan cap (>=20)
        # nguong cu 3 lam bot bi block vi 11 tin urgent_bearish -> khong bao gio trade
        urg = getattr(senti, "urgent_bearish", 0)
        if direction == "LONG" and urg >= 20:
            results.append({"symbol": sym, "status": "BLOCKED_URGENT",
                            "reason": f"{urg} tin khan cap vi mo"})
            continue
        if sentiment_veto(direction, senti.score, cfg.block_long_below, cfg.block_short_above):
            results.append({"symbol": sym, "status": "BLOCKED_SENT"})
            continue
        # Deep-learning nhe: trich features + hoi learner (da hoc tu lich su thang/thua)
        # Kien truc tu duy bot (muc 20): NEWS->MACRO->BTC REGIME->ALT->STRUCT->CANDLE
        # ->VOLUME->OI->FUNDING->RISK->ENTRY->SL/TP. BTC la leader regime (muc 21).
        # (regime_b da fetch 1 lan dau vong + cache; mtf/deriv/liq lay tu fetch song song)
        st = structure_score(df)
        reg = market_regime(df)  # regime rieng cua pair (muc 4) + BTC leader ben duoi
        # score100 khung moi (muc 14): them liquidity zone + BTC align
        liq_zone = bool(t.get("eq_high") is not None or t.get("eq_low") is not None
                        or t.get("near_sr") is not None)
        btc_align_now = (regime_b == 0.0) or ((regime_b > 0) == (direction == "LONG"))
        liq_bias = 0.0  # Long bi thanh ly ap dao -> hoi phuc ky thuat; nguoc lai cho Short
        try:
            liq_bias = -float(liq.get("dominance") or 0.0)
        except Exception:
            liq_bias = 0.0
        nf = news_features(getattr(senti, "headlines", []))
        if getattr(cfg, "econ_event_gate", False):
            _ev_reason = econ_event_veto(direction, float(getattr(senti, "score", 0.0) or 0.0),
                                         bool(nf.get("econ_event")), bool(t.get("vol_confirm")))
            if _ev_reason:
                results.append({"symbol": sym, "status": "BLOCKED_SENT", "reason": _ev_reason})
                continue
        if getattr(cfg, "trend_quality_gate", False):
            _tq_block, _tq_why = trend_quality_gate(
                direction, t,
                use_supertrend=bool(getattr(cfg, "supertrend_gate", True)),
                adx_min=float(getattr(cfg, "adx_min", 25.0) or 0.0),
                use_vwma=bool(getattr(cfg, "vwma_gate", False)),
                use_atr_exp=bool(getattr(cfg, "atr_exp_gate", False)),
            )
            if _tq_block:
                results.append({"symbol": sym, "status": "NO_TRADE", "reason": _tq_why,
                                "alpha": alpha, "reason_code": "CTX_CONTRADICT"})
                continue
        news_risk = min(nf["macro_risk"] + nf["crypto_risk"], 0.0)
        # (B-101) score100 cham lenh DANG XET: chi bao co huong phai nhan chieu lenh, neu khong moi
        # SHORT thuan xu huong bi tru diem (nhat ky: LONG thuan 1h + BTC tb +31,5; SHORT thuan -35,7).
        _d = 1.0 if direction == "LONG" else -1.0
        sig100 = signal_score_100(regime_b * _d, int((mtf_b or 0) * _d), st["struct"] * _d,
                                  t.get("near_sr"),
                                  float(t.get("pattern_bias") or 0.0) * _d, t.get("vol_confirm", False),
                                  float(deriv.get("oi_chg_24h") or 0.0),
                                  float(deriv.get("funding") or 0.0) * _d,
                                  news_risk, t.get("atr_pct", 0.005),
                                  liq_zone, btc_align_now)
        # NO-TRADE khung moi (muc 14/17): score100 (<MIN_SCORE_100) + alpha yeu; deriv cuc doan
        guard = derivatives_guard(float(deriv.get("oi") or 0.0),
                                  float(deriv.get("funding") or 0.0),
                                  float(deriv.get("ls_ratio") or 0.0))
        _raw_min_s100 = getattr(cfg, "min_score_100", 60.0)
        min_score_100 = 60.0 if _raw_min_s100 is None else float(_raw_min_s100)
        no_trade = None
        if float(sig100["total"]) < min_score_100 and abs(alpha) < 0.15:
            no_trade = (f"NO-TRADE score {sig100['total']} grade {sig100['grade']} "
                        f"(<{min_score_100:g}, muc 14: setup khong ro)")
        elif guard["halve"] and abs(alpha) < 0.10:
            no_trade = f"NO-TRADE deriv: {guard['warn']}"
        if no_trade:
            results.append({"symbol": sym, "status": "NO_TRADE", "reason": no_trade,
                            "alpha": alpha, "score100": sig100["total"]})
            continue
        size_mult = 0.5 if guard["halve"] else 1.0
        # Muc 15 tai lieu: phan loai setup A/B/C/D de thong ke rieng tung strategy
        _rt = retest_ok(df, direction)
        strat = classify_strategy(direction, regime=str(reg.get("regime", "")),
                                  struct=float(st.get("struct", 0.0)),
                                  bos=str(st.get("bos", "NONE")),
                                  retest=bool(_rt.get("ok", False)),
                                  sweep=bool(t.get("sweep")),
                                  sweep_bias=float(t.get("sweep_bias") or 0.0),
                                  near_sr=t.get("near_sr"),
                                  pattern_bias=float(t.get("pattern_bias") or 0.0),
                                  vol_confirm=bool(t.get("vol_confirm")),
                                  htf=mtf_b, rsi=float(t.get("rsi") or 50.0))
        # Strategy gate: chan setup thuoc strategy dang am du mau (khong ha nguong,
        # khong loai strategy khac). Ghi BLOCKED_STRAT de monitor dem.
        # (19/11, B-067) Truoc do: chan lenh DUA GIA — pha vung ma khong retest/vol-confirm
        # (strategy=NONE + BOS_*) ⇒ nhom lo o CA HAI instance (LIVE -54, TESTNET -74 USDT).
        if getattr(cfg, "chase_gate", True) and is_chase_entry(
                strat, str(st.get("bos", "NONE")),
                retest=bool(_rt.get("ok", False)),
                vol_confirm=bool(t.get("vol_confirm"))):
            results.append({"symbol": sym, "status": "SKIP_CHASE",
                            "reason": f"pha vung {st.get('bos')} nhung KHONG retest/vol-confirm "
                                      "⇒ duoi gia (B-067)", "alpha": alpha,
                            "score100": sig100["total"],
                            "reason_code": "BREAKOUT_CHASE"})
            continue
        if cfg.strategy_gate:
            try:
                _g = strat_gate(strat, min_n=cfg.strat_min_n, avg_r=cfg.strat_avg_r,
                                path=cfg.strat_stats_path,
                                blocklist=tuple(getattr(cfg, "strategy_block", ()) or ()))
            except Exception:  # noqa: BLE001
                _g = {"blocked": False}
            if _g.get("blocked"):
                results.append({"symbol": sym, "status": "BLOCKED_STRAT",
                                "reason": _g.get("reason", ""), "strategy": strat})
                continue
        feats = extract_features(t["score"], senti.score, t.get("rsi", 50.0),
                                 t.get("ema50", 0.0), t.get("ema200", 1.0),
                                 t.get("macd_hist", 0.0), t.get("atr_pct", 0.005),
                                 t.get("vol_ratio", 1.0), t.get("vol_confirm", False),
                                 t.get("pattern_bias", 0.0), t.get("near_sr"),
                                 t.get("bb_pctb"), regime_b, mtf_b,
                                 st.get("struct", 0.0),
                                 float(deriv.get("oi_chg_24h") or 0.0),
                                 float(deriv.get("funding") or 0.0), liq_bias,
                                 bool(t.get("above_vwap", False)),
                                 float(t.get("sweep_bias") or 0.0),
                                 bool(retest_ok(df, direction).get("ok", False)),
                                 float(liq.get("dominance") or 0.0))
        learn_edge = _learner.edge(feats, direction)
        min_learn_edge = _effective_learn_min_edge(cfg, _learner)
        if learn_edge < min_learn_edge:
            results.append({"symbol": sym, "status": "BLOCKED_LEARN",
                            "reason": f"learner edge {learn_edge:.2f} < {min_learn_edge:.2f} "
                                      "(da hoc: mo kieu nay hay thua)"})
            continue
        # (13/10) Lessons gate: chan TO HOP (strategy x setup x regime x huong) da co
        # bang chung am tu chinh journal (`python tools/learn_review.py`). Mac dinh TAT;
        # bat bang LESSONS_ENFORCE=true. Nguong cong khai trong logs/lessons.json.
        _lg = lessons_gate(cfg, strat=strat, setup=str(st.get("bos", "NONE")),
                           regime=str(reg.get("regime", "")), direction=direction)
        if _lg.get("block"):
            results.append({"symbol": sym, "status": "SKIP_LESSON",
                            "reason": _lg.get("reason", ""), "strategy": strat})
            continue
        # (24/12, B-099) Tin tuc va cac chot o tren da cho qua; gio MOI chi bao cung cham diem.
        _sc = scorecard_gate(cfg, fr.get("kl"), direction, mkt, _btc_cache.get("ctx"))
        if _sc["block"]:
            results.append({"symbol": sym, "status": "SKIP_SCORECARD", "reason": _sc["reason"],
                            "direction": direction, "alpha": alpha, "strategy": strat})
            continue
        # Phase 4 (opt-in): VETO cua agent — CHI khi da duoc cap quyen bang bang chung
        # shadow (agent_authority) va AGENTS_VETO_ENABLED=true. Chi BO QUA lenh.
        # (09/11, B-045) `decision_id`: khoa NOI phieu hoi dong <-> quyet dinh VAO lenh.
        # Truoc day khong co khoa nay nen `council_eval` phai ghep theo (symbol, huong,
        # 1 gio) va chi ghep duoc 31/133 phieu. Nay cung 1 id duoc ghi o CA HAI dau.
        _did = RC.new_id("d")
        _v = agent_veto(cfg, sym, direction, alpha, strat, t, senti,
                        str(reg.get("regime", "")), decision_id=_did)
        if _v.get("block"):
            results.append({"symbol": sym, "status": "SKIP_AGENT_VETO",
                            "reason": _v.get("reason", ""), "direction": direction,
                            "alpha": alpha, "decision_id": _did})
            continue
        # (11/10) Du lieu xau (close/atr = 0) tung lam HONG CA VONG khi quet ~460 cap
        # (`ValueError: entry and atr must be positive`) -> chan rieng tung cap.
        if not (float(t.get("close") or 0) > 0 and float(t.get("atr") or 0) > 0):
            results.append({"symbol": sym, "status": "SKIP_DATA",
                            "reason": "close=%s atr=%s khong hop le"
                                      % (t.get("close"), t.get("atr"))})
            continue
        _px, _why_px = order_price(bot.exchange, cfg, sym, float(t["close"]), fr.get("kl") is not None)
        if _why_px:
            results.append({"symbol": sym, "status": "SKIP_DATA", "reason": _why_px,
                            "reason_code": "DATA_CONFLICT"})
            continue
        try:
            lv = atr_levels(_px, t["atr"], direction, cfg.sl_atr_mult, cfg.tp_atr_mult)
            if min(lv["sl"], lv["tp"]) <= 0:      # (29/12, B-120) san khong nhan ⇒ thieu SL/TP mai
                raise ValueError("moc SL/TP <= 0")
        except Exception as e:  # noqa: BLE001
            results.append({"symbol": sym, "status": "SKIP_DATA",
                            "reason": "atr_levels loi: %s" % str(e)[:90]})
            continue
        # Loc 1: TP phai du lon de cover phi round-trip (MIN_TP_PCT).
        # FOMO MODE: chi canh bao, van cho vao lenh (demo von ao, uu tien toc do test).
        tp_pct = lv["tp_dist"] / max(lv["entry"], 1e-9)
        tp_small = tp_pct < cfg.min_tp_pct
        # Loc 2: TP phai gap it nhat 1.5x phi (log canh bao, khong chan).
        fee_thin = lv["tp_dist"] < lv["sl_dist"] * 2.0 + lv["entry"] * FEE_ROUNDTRIP_PCT
        qty = bot.exchange.quantize_qty(
            sym, position_size(bot.balance, cfg.risk_per_trade_pct, lv["entry"], lv["sl"]) * size_mult)
        if qty <= 0:
            results.append({"symbol": sym, "status": "BLOCKED_QTY"})
            continue
        # Minh bach mau so sizing (hoi dong 14 model da thac mac "1000 hay 4947?"):
        # `size_base` = bot.balance = min(BALANCE_USDT, equity thuc) = TRAN size;
        # risk thuc = risk_pct% x size_base. Ghi vao log + journal de khong con tranh cai.
        size_base = float(bot.balance)
        risk_usdt = planned_risk_usd(lv["entry"], lv["sl"], qty)
        need = qty * lv["entry"] / max(cfg.leverage, 1)
        # Margin con lai = wallet - margin dang dung (neu doc duoc chi tiet).
        # Tranh mo them khi sap het margin -> -2019 lien tuc.
        try:
            bal_full = bot.exchange._client.fetch_balance() if bot.exchange._client else None
            info = (bal_full.get("info") or {}) if bal_full else {}
            wallet = float(info.get("totalWalletBalance") or 0)
            init_margin = float(info.get("totalInitialMargin") or 0)
            free_margin = wallet - init_margin
        except Exception:
            free_margin = bal_now if bal_now is not None else 0.0
        if free_margin is not None and need > max(free_margin * 0.8, 0):
            results.append({"symbol": sym, "status": "SKIP_MARGIN",
                            "need": round(need, 2), "free": round(float(free_margin), 2),
                            "reason": "het margin kha dung, giu vi the hien tai"})
            continue
        # (19/10) Chot `MAX_POSITIONS`: turbo_demo bo qua o DEMO, nhung TON TRONG tren LIVE
        # (truoc day bo qua VO DIEU KIEN ⇒ `MAX_POSITIONS=1` tren LIVE la chot gia: do that
        # 19/10 LIVE 8 vi the / TESTNET 14 vi the). Chan SOM de khong ton vong quet + ro log.
        _blocked, _why_block = max_positions_block(cfg, bot.portfolio.positions, sym)
        if _blocked:
            results.append({"symbol": sym, "status": "SKIP_MAX_POS", "reason": _why_block})
            continue
        # P0-6: tran TONG risk danh muc. 4 cap crypto tuong quan ~1 -> 4 vi the 1%
        # KHONG phai 4 canh bac doc lap ma la mot canh bac 4%, vuot tran lo ngay 2%.
        # (09/11, B-049) MAU SO = `size_base` (cung goc von voi tu so), KHONG phai
        # `bot.equity` tho: do that TESTNET equity demo ~3000 > BALANCE_USDT 1000 nen
        # tran 1,6% tung cho phep 13 vi the (mo trong 45 giay) va dot het ngan sach.
        new_risk = planned_risk_usd(lv["entry"], lv["sl"], qty)
        _cap_base = risk_cap_base(size_base, bot.equity)
        _sl0 = {s: m.initial_sl for s, m in bot.managed.items()}
        _fit = fit_to_cap(bot.portfolio.positions, _cap_base, cfg.max_total_risk_pct, new_risk, _sl0)
        if 0 < _fit < 1:       # (24/12, B-106) bu phan khop lech cua cac lenh dang giu; tran giu nguyen
            qty = bot.exchange.quantize_qty(sym, qty * _fit)
            risk_usdt = new_risk = planned_risk_usd(lv["entry"], lv["sl"], qty)
        ok_risk, why_risk = can_add_risk(
            bot.portfolio.positions, _cap_base, cfg.max_total_risk_pct, new_risk, _sl0)
        if not ok_risk:
            results.append({"symbol": sym, "status": "SKIP_RISK", "reason": why_risk,
                            "new_risk_usdt": round(new_risk, 2),
                            "cap_base": round(_cap_base, 2)})
            continue
        # (13/10) Chan SOM khi notional qua nho: san TU CHOI `-4164 Order's notional
        # must be no smaller than 5` (LIVE equity ~19 USDT + SL xa => notional < 5).
        # Ban cu van gui lenh -> ORDER_FAILED moi vong (rac log, ton vong quet) va
        # khong bao gio vao duoc lenh. Kiem tra truoc cho minh bach.
        _notional = float(qty) * float(lv["entry"])
        if _notional < float(cfg.min_notional_usdt):
            # (21/10) Mau TP/SL cua nguoi van hanh (SL 14xATR15m ~ -9.5%) tren von nho:
            # notional theo risk < min 5 USDT ⇒ truoc day SKIP_NOTIONAL (khong bao gio vao
            # lenh). Neu bat `SIZE_TO_MIN_NOTIONAL`: NANG qty len dung minNotional roi
            # KIEM LAI tran risk (risk thuc tang: minNotional x SL% / equity).
            _floor_q = (qty_for_min_notional(
                lv["entry"], cfg.min_notional_usdt,
                bot.exchange.qty_step(sym) if hasattr(bot.exchange, "qty_step") else 0.0)
                if bool(getattr(cfg, "size_to_min_notional", False)) else 0.0)
            if _floor_q <= 0:
                results.append({"symbol": sym, "status": "SKIP_NOTIONAL",
                                "notional": round(_notional, 2),
                                "reason": "notional %.2f < minNotional %.2f (SL qua xa so voi "
                                          "von) — bo qua thay vi de san tu choi -4164"
                                          % (_notional, float(cfg.min_notional_usdt))})
                continue
            _risk2 = planned_risk_usd(lv["entry"], lv["sl"], _floor_q)
            _ok2, _why2 = can_add_risk(
                bot.portfolio.positions, _cap_base, cfg.max_total_risk_pct,
                _risk2, {s: m.initial_sl for s, m in bot.managed.items()})
            if not _ok2:
                results.append({"symbol": sym, "status": "SKIP_RISK",
                                "reason": _why2 + " (sau khi nang qty len minNotional)",
                                "new_risk_usdt": round(_risk2, 2),
                                "cap_base": round(_cap_base, 2)})
                continue
            log.info("SIZE %s: notional %.2f < minNotional -> nang len %.2f "
                     "(risk %.2f USDT = %.2f%% cua size_base)", sym, _notional,
                     _floor_q * float(lv["entry"]), _risk2,
                     _risk2 / max(float(_cap_base), 1e-9) * 100)
            qty = _floor_q
            risk_usdt = _risk2
            _notional = _floor_q * float(lv["entry"])
        # (15/11, RESEARCH_1115) PHI vs KY VONG: phi 2 chieu co an qua ky vong khong?
        # Ti le nay KHONG phu thuoc von (xem `fee_edge.py`) — no chi phu thuoc SL% va exp_r,
        # nen voi tai khoan 38 USDT van quyet dinh duoc ma khong can "> 150 USDT".
        _sl_pct = float(lv["sl_dist"]) / max(float(lv["entry"]), 1e-9)
        _fe = fee_edge.plan(equity=size_base, risk_usdt=risk_usdt, stop_pct=_sl_pct,
                            exp_r=float(getattr(cfg, "exp_r_assumed", 0.0) or 0.0),
                            notional=_notional, min_notional=float(cfg.min_notional_usdt),
                            cfg=cfg)
        if float(getattr(cfg, "max_fee_ratio", 0.0) or 0.0) > 0 and not _fe["ok"]:
            results.append({"symbol": sym, "status": "SKIP_FEE_EDGE", "reason": _fe["why"],
                            "fee_ratio": round(float(_fe["fee_ratio"]), 3),
                            "need_stop_pct": _fe["need_stop_pct"],
                            "sl_pct": round(100.0 * _sl_pct, 2)})
            continue
        # (23/12, B-089) Kiem LAI ngay truoc khi vao lenh: `_external_open` chi doc 1 lan dau
        # vong (va chi thay VI THE), trong khi nguon khac co the vao lenh giua luc bot quet.
        # Trung ⇒ bo qua, vong lap tu xet cap ke tiep.
        _fa = getattr(bot.exchange, "foreign_activity", None)
        _foreign = _fa(sym) if callable(_fa) and not cfg.dry_run else ""
        if _foreign:
            log.info("BO QUA %s: %s -> xet cap khac", sym, _foreign)
            results.append({"symbol": sym, "status": "SKIP_OPEN", "reason": _foreign,
                            "reason_code": "DUP_SYMBOL"})
            continue
        try:
            # (16/10) MARGIN_TYPE=ISOLATED: tach margin tung vi the (xem
            # `exchange.set_margin_mode`). Phai dat khi cap CON PHANG (ngay truoc lenh).
            _mode = str(getattr(cfg, "margin_type", "") or "").strip().upper()
            if _mode in ("ISOLATED", "CROSS") and _MARGIN_DONE.get(sym) != _mode:
                if bot.exchange.set_margin_mode(sym, _mode):
                    _MARGIN_DONE[sym] = _mode
                    log.info("MARGIN %s -> %s (dat truoc khi vao lenh)", sym, _mode)
                else:
                    log.warning("MARGIN %s: KHONG doi duoc sang %s (cap con vi the/lenh cho?)"
                                " -> tiep tuc voi che do hien tai", sym, _mode)
            bot.exchange.set_leverage(sym, cfg.leverage)
            _op = open_protected(bot, cfg, sym, direction, qty, lv, strat)
        except Exception as e:  # noqa: BLE001
            _op = {"status": "ORDER_FAILED", "reason": str(e)[:200]}
        if _op["status"] != "OPENED":
            results.append({"symbol": sym, "status": "ORDER_FAILED",
                            "reason": _op["reason"], "decision_id": _did})
            if getattr(bot, "_adopt_due", ""):
                break                 # chua ro lenh nay da vao chua -> khong mo them
            continue
        qty, lv, entry_res = _op["qty"], _op["lv"], _op["order"]
        oid = entry_res.get("id") if isinstance(entry_res, dict) else None
        _done = {"symbol": sym, "status": "OPENED", "direction": direction,
                 "qty": qty, "alpha": alpha, "orderId": oid}
        if _op["recovered"]:
            _done.update(recovered=True, decision_id=_did, reason=_op["reason"])
        try:
            _pending_feats[sym] = {"feats": feats, "direction": direction,
                                   "strategy": strat, "entry": lv["entry"],
                                   "sl": lv["sl"], "tp": lv["tp"],
                                   "decision_id": _did}

            # Nhat ky giao dich day du (muc 17): regime/struct/OI/funding/news/score100
            # (09/11, B-045) `decision_id` + `reason_code`: cung khoa voi phieu hoi dong
            # o tren ⇒ dem duoc "vi sao VAO" va ghep phieu <-> lenh chinh xac.
            log_trade(event="OPEN", pair=sym, direction=direction, timeframe=cfg.timeframe,
                      decision_id=_did, reason_code=RC.STATUS_CODES["OPENED"],
                      data_age=_fresh["by_source"],
                      data_gaps=_gaps,
                      entry=lv["entry"], sl=lv["sl"], tp=lv["tp"], qty=qty,
                      leverage=cfg.leverage, risk_pct=cfg.risk_per_trade_pct,
                      rr=lv.get("rr"), alpha=alpha, score100=sig100["total"],
                      market_regime=reg.get("regime"), btc_regime=regime_b,
                      htf_bias=mtf_b,
                      setup_type=st.get("bos", "NONE"), candlestick=t.get("pattern"),
                      volume_ratio=t.get("vol_ratio"),
                      vwap_side="ABOVE" if t.get("above_vwap") else "BELOW",
                      sweep=t.get("sweep"), retest=retest_ok(df, direction).get("ok"),
                      oi_chg=deriv.get("oi_chg_24h"), funding=deriv.get("funding"),
                      ls_ratio=deriv.get("ls_ratio"),
                      long_liq=liq.get("long_liq"), short_liq=liq.get("short_liq"),
                      news_score=senti.score,
                      econ_event=nf.get("econ_event"), sentiment_n=senti.n_articles,
                      strategy=strat, kelly_size_mult=size_mult,
                      size_base=size_base, risk_usdt=round(risk_usdt, 4),
                      scorecard=_sc["info"], feats=feats)
            flag = (" [TP_MONG]" if tp_small else "") + (" [FEE_THIN]" if fee_thin else "")
            log.info("TURBO OPEN %s %s qty=%s SL=%s TP=%s alpha=%s strat=%s%s | size_base=%.2f "
                     "risk=%.2f$ (%.2f%% cua size_base)", direction,
                     sym, qty, lv["sl"], lv["tp"], alpha, strat, flag,
                     size_base, risk_usdt, float(cfg.risk_per_trade_pct))
            if _op["armed"] is not False:       # False: bi dong ngay o duoi, khong bao "da mo"
                tg(cfg, fmt_open(sym, direction, qty, lv["entry"], lv["sl"], lv["tp"],
                                 alpha, oid, flag))
                # Phase 1: agent CHI CO VAN — ghi y kien macro/critic vao journal.
                agent_vote_setup(cfg, sym, direction, alpha, strat, t, senti,
                                 str(reg.get("regime", "")), decision_id=_did,
                                 data_age=_fresh["by_source"])
        except Exception as e:  # noqa: BLE001
            # Vi the DA nam trong so sach va DA co SL/TP: ghi chep loi thi chi bao, khong dung toi no.
            log.exception("ghi chep sau khi mo %s loi: %s", sym, e)
        if _op["armed"] is False:
            results.append(close_unprotected(bot, cfg, sym))
            break
        results.append(_done)
        if _op["armed"] is None:
            break                     # chua biet cat lo da nam tren san chua -> soi lai da, khong mo them
    # (09/11, B-045) Gan MA LY DO chuan hoa cho MOI ket qua cua vong quet o MOT cho:
    # sua 20 nhanh `results.append(...)` de them ma la 20 cho de quen (va nhanh moi se
    # quen tiep). Map o day ⇒ khong nhanh nao bi bo sot.
    for _r in results:
        if not _r.get("reason_code"):
            _r["reason_code"] = RC.code_for_status(_r.get("status"))
    return results


def _kill_cleared(path: str) -> bool:
    """True neu nguoi van hanh DA GO lenh ngung (02/10).

    `python risk.py --reset` se xoa/ghi lai file state: file mat hoac `tripped=false` ->
    coi nhu da go. File hong/khong doc duoc -> KHONG coi la da go (fail-closed, dung
    nguyen tac voi `risk.load_state`).
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return True
    except Exception:  # noqa: BLE001
        return False
    return not bool(d.get("tripped", False))


def sync_equity(bot, cfg, ex) -> bool:
    """Doc VON THAT tren san vao `bot.equity` + `bot.balance`. True = doc duoc.

    (28/12, B-117) San khong tra so du o ~1% so lan doc. Truoc day `equity` luc do van la
    BALANCE_USDT ma bi dung lam moc lo ngay: TESTNET 1000 thay vi ~4700 (ngat lai khi moi lo
    1,5%), LIVE 1000 thay vi ~45 (tran lo ngay thanh 60 USDT = khong con tac dung).
    """
    try:
        eq = float(ex.fetch_balance_usdt() or 0.0)
    except Exception as e:  # noqa: BLE001
        log.warning("doc so du loi: %s", str(e)[:120])
        eq = 0.0
    if eq > 0:
        bot.equity = eq
        bot.balance = min(cfg.balance_usdt, eq)
        bot.equity_known = True
    elif not cfg.dry_run:
        log.warning("KHONG doc duoc so du tren san (%s) -> giu so cu, vong sau doc lai",
                    str(getattr(ex, "last_error", "") or "?")[:160])
    return eq > 0


ADOPT_ERR = "khong doc duoc vi the tren san"


def _adopt_failed(bot, cfg, log, why) -> dict:
    """(28/12, B-119) Khong doc duoc vi the tren san: GIU so sach + file state, vong sau doc lai.

    Truoc day `[]` cua lan doc LOI bi hieu la "san khong con vi the nao" ⇒ xoa sach state (LIVE 20/11
    10:28:51, 4 vi the). Tu 12/2026 vi the khong co state la "cua nguon khac" ⇒ bo mac mai mai.
    """
    first, bot._adopt_due = getattr(bot, "_adopt_due", "") != ADOPT_ERR, ADOPT_ERR
    log.error("ADOPT: %s (%s) -> giu nguyen so sach, chua mo lenh moi, vong sau doc lai",
              ADOPT_ERR, str(why)[:160])
    if first:                                 # bao 1 lan, khong nhac moi vong
        tg(cfg, f"[CANH BAO] Khong doc duoc vi the tren san ({str(why)[:120]}): bot giu nguyen so "
                "sach, chua mo lenh moi, se tu doc lai.")
    return {}


def adopt_now(bot, cfg, ex, log, syms) -> dict:
    """ADOPT vi the THAT tren san: nap state + arm lai SL/TP + dong bo equity.

    Khong bao gio mo them lenh. Dung o luc khoi dong VA trong monitor-only (02/10) —
    muc dich: vi the dang mo luon co nguoi quan ly, ke ca khi kill-switch dang ngung.
    """
    if not (cfg.adopt_positions and not cfg.dry_run):
        return {}
    try:
        # P0-watchdog: ADOPT goi san nhieu lan (fetch positions + ATR + arm SL/TP)
        # -> co the lau hon WATCHDOG_SEC. Nhip tim phai duoc ghi TRUOC/SAU buoc nay,
        # neu khong supervisor se kill bot dang lam viec that (da xay ra 01/10).
        heartbeat({"phase": "adopt"})
        _adopt_ext = bool(getattr(cfg, "adopt_external_positions", True))
        _ms = filter_bot_managed(ms_load(cfg.managed_state_path), _adopt_ext)
        if not _adopt_ext:
            for _s, _mt in list(getattr(bot, "managed", {}).items()):
                if not str(getattr(_mt, "strategy", "") or "").strip():
                    bot.managed.pop(_s, None)
                    bot.portfolio.positions.pop(_s, None)
        n_state = ms_load_into(bot, _ms)
        # (28/12, B-119) Doc TAT CA roi moi loc: cap bot dang giu ma vua bi bo khoi danh sach quet van
        # phai duoc nhan, va mot cap bi san huy niem yet khong duoc lam hong ca lan doc.
        _want = set(syms) | set(_ms.get("trades") or {}) | set(bot.portfolio.positions)
        _rows = ex.fetch_positions()
        if not _rows and str(getattr(ex, "last_error", "") or ""):
            return _adopt_failed(bot, cfg, log, ex.last_error)
        _gone = unproven_gone(bot, ex, _ms, _rows)
        if _gone:
            return _adopt_failed(bot, cfg, log, "san khong tra %s, ma khong co lenh khop nao dong"
                                 % ", ".join(_gone))
        rep = adopt_positions(bot, [r for r in _rows if str((r or {}).get("symbol")) in _want],
                              atr_fn=lambda s: atr_of(ex, cfg, s),
                              managed=_ms.get("trades"),
                              skip_symbols=[x.strip() for x in
                                            str(getattr(cfg, "adopt_skip_symbols", "")
                                                or "").split(",") if x.strip()],
                              alert=lambda t: tg(cfg, t),
                              # (19/11, B-050) ghi OPEN cho vi the adopt ⇒ journal khop
                              journal_fn=log_trade,
                              # (26/11, B-073) chi ghi OPEN khi vi the CHUA co OPEN chua
                              # CLOSE — chan ban ghi lap moi lan restart / vong ADOPT
                              # (27/11, B-076) so khop MEM (cap+huong+gia vao ±0,5%, BO qty)
                              # vi journal ghi gia KE HOACH va qty da giam sau partial.
                              unclosed_fn=lambda **kw: journal.matches_pending(
                                  _pending_rows(cfg, with_sl=True), **kw),
                              adopt_external=_adopt_ext)
        bot._adopt_due = ""
        bot._external_open = set(rep.get("external") or ()) | set(rep.get("ignored") or ())
        heartbeat({"phase": "adopt_done", "adopted": len(rep["adopted"])})
        if rep.get("external"):
            log.warning("ADOPT: BO QUA %d vi the ngoai bot (khong chiem slot, bo qua de xet cap khac): %s",
                        len(rep["external"]), rep["external"])
        if rep.get("ignored"):
            # (15/10) Vi the do nguoi dung/bot khac mo (ADOPT_SKIP_SYMBOLS): bot KHONG
            # quan ly — khong dat SL/TP, khong chot loi, khong tinh vao slot.
            log.warning("ADOPT: BO QUA %d vi the theo ADOPT_SKIP_SYMBOLS: %s",
                        len(rep["ignored"]), rep["ignored"])
        log.warning("ADOPT vi the san: adopted=%s armed=%s KHONG-arm-duoc-tren-san=%s "
                    "chua-bao-ve=%s skipped=%s errors=%s (state nap=%s)",
                    rep["adopted"], rep["armed"], rep["unarmed"],
                    rep["unmanaged"], rep["skipped"], rep["errors"], n_state)
        if rep.get("entry_fix"):
            # (27/11, B-075) state giu gia KE HOACH, san tra gia khop THAT ⇒ moc R da duoc
            # dong bo lai. Ghi ro de doc lai duoc lich su (khong sua state trong im lang).
            log.warning("ADOPT: dong bo gia vao theo SAN (state lech > %.2f%%): %s",
                        100.0 * float(ENTRY_RESYNC_PCT), rep["entry_fix"])
        if rep["unarmed"]:
            log.error("ADOPT: %d vi the KHONG dat duoc SL/TP TREN SAN (%s) — dang duoc "
                      "bao ve bang MONITOR phan mem (bot tu dong khi gia cham SL/TP). "
                      "Kiem tra bang: python arm_protection.py",
                      len(rep["unarmed"]), rep["unarmed"])
        if rep["adopted"] or rep["unmanaged"] or n_state:
            tg(cfg, (f"[KHOI DONG LAI] adopt={rep['adopted']} armed={rep['armed']} "
                     f"khong-SL-tren-san={rep['unarmed']} "
                     f"chua-bao-ve={rep['unmanaged']} state-nap={n_state}"))
        sync_equity(bot, cfg, ex)
        if bot.equity_known:            # B-117: chua biet von that thi de vong lap chinh dat moc
            bot.kill.note_equity(bot.equity, mode=("demo" if cfg.testnet else "live"))
        ms_save(cfg.managed_state_path, bot)
        save_risk_state(cfg.risk_state_path, bot.kill)
        return rep
    except Exception as e:  # noqa: BLE001
        log.exception("adopt vi the that bai: %s", e)
        return _adopt_failed(bot, cfg, log, e)


def manage_open_positions(bot, cfg, log) -> dict:
    """Cham soc vi the dang mo: monitor, doi soat bao ve, ghi so khi dong, kiem kill-switch.

    Tach ra (02/10) de dung chung cho CA vong trade binh thuong VA che do MONITOR-ONLY:
    nho vay vi the dang mo luon duoc theo doi ke ca khi kill-switch dang ngung.
    Tra {"mon": <ket qua _monitor>, "tripped": bool, "fatal": str|None, "closed": [symbol]}.
    """
    before = set(bot.portfolio.positions)
    # (23/12, B-092) Lenh SAN DA TU DONG phai duoc ghi + dem TRUOC khi soi gia: gia bat lai thi
    # `_monitor` khong bao gio thay SL da khop, va lenh thua do bien mat khoi chuoi thua.
    gone = settle_vanished(bot, cfg, log)
    if "_error" in gone:
        return {"mon": gone, "tripped": True, "fatal": str(gone), "closed": []}
    mon = bot._monitor()
    if gone and isinstance(mon, dict) and "_error" not in mon:
        mon = {**gone, **mon}
    # 01/10 -> 02/10: DOI SOAT BAO VE MOI VONG (throttle PROTECT_CHECK_SEC/cap). Truoc
    # day chi kiem tra moi 5 vong -> neu SL tren san bi mat/huy thi toi ~5 vong moi phat
    # hien. Nay: cap nao chua xac nhan du SL+TP thi thu arm lai ngay (khong doi).
    if bot.portfolio.positions:
        for _s in _rearm_missing(bot, log):
            tg(cfg, f"🔒 da dat lai SL/TP tren san cho {_s}")
        if getattr(bot, "_stop_crossed", False):
            bot._stop_crossed = False         # (B-121) san bao gia DA vuot moc -> xet dong lai ngay
            again = bot._monitor()
            mon = again if "_error" in again else {**(mon or {}), **again}
    if isinstance(mon, dict) and "_error" in mon:
        # P0-3: ban cu log warning roi VAN vao lenh moi ngay sau khi da flatten
        return {"mon": mon, "tripped": True, "fatal": str(mon), "closed": []}
    # (02/10) Xu ly theo THU TU THOI GIAN (cu -> moi): chuoi "thua lien tiep" phai dem dung
    # thu tu; truoc day lap qua set() nen thu tu tuy y theo hash -> ket qua khong lap lai duoc.
    closed_syms = sorted(before - set(bot.portfolio.positions),
                         key=lambda s: float((bot.last_exits.get(s) or {}).get("ts") or 0.0))
    for sym in closed_syms:
        _last_close[sym] = time.time()
        pend = _pending_feats.pop(sym, None)
        reason = (mon or {}).get(sym, "?")
        won = reason == "TP"  # TP (ke ca partial-win/trail) = thang, SL/SENT = thua
        exr = bot.last_exits.get(sym) or {}
        r_real = float(exr.get("r") or 0.0)
        # Thong ke rieng tung strategy (muc 15): A/B/C/D — phat hien nhom keo PF xuong
        # (19/11, B-060) `pend` chi song trong RAM ⇒ sau restart luon roi ve "NONE" va
        # `strategy_stats.json` dung im. Nay: RAM -> managed (da luu state) -> last_exits.
        _mt = (getattr(bot, "managed", {}) or {}).get(sym)
        strat = str((pend or {}).get("strategy")
                    or getattr(_mt, "strategy", "")
                    or exr.get("strategy") or "NONE")
        try:
            srep = strat_bump(strat, bool(exr.get("won", won)), r_real)
            log.info("STRAT %s n=%s WR=%.0f%% avgR=%s", strat, srep.get("n"),
                     100.0 * float(srep.get("wins", 0)) / max(int(srep.get("n", 1)), 1),
                     round(float(srep.get("sum_r", 0.0)) / max(int(srep.get("n", 1)), 1), 2))
        except Exception as e:  # noqa: BLE001
            log.warning("strat_bump fail: %s", e)
        # Phase 1: agent CHI CO VAN — ghi "bai hoc" sau khi dong lenh (shadow).
        agent_vote_review(cfg, sym,
                          str((pend or {}).get("direction") or exr.get("direction") or "?"),
                          r_real, bool(exr.get("won", won)), str(reason), strat,
                          extra={"entry": (pend or {}).get("entry"),
                                 "sl": (pend or {}).get("sl"),
                                 "tp": (pend or {}).get("tp"),
                                 "mfe_r": exr.get("mfe_r"),
                                 "pnl": exr.get("pnl"),
                                 "partial": exr.get("partial"),
                                 "had_feats": bool(pend)},
                          decision_id=str((pend or {}).get("decision_id") or ""))
        if pend:
            try:
                # (28/10) B-032 — nhan cho learner phai la SU THAT TIEN (`pnl > 0`), khong dung
                # nhan theo LY DO thoat. Do that tren journal TESTNET: **220/1717 lenh LAI bi
                # danh dau THUA (13%)** (chu yeu FLATTEN=189, DUST=28, CLOSE=3) va **0 chieu
                # nguoc lai** ⇒ learner lech MOT CHIEU ve phia bi quan ⇒ sinh "edge -0.90" va
                # chan gan het setup (`BLOCKED_LEARN`), bot dung yen.
                won_learn = money_label(exr.get("pnl"), fallback_won=bool(won))
                upd = _learner.update(pend["feats"], pend["direction"], won_learn)
                log.info("LEARN %s %s (%s) R=%.2f n=%s w=%s", sym,
                         "WIN" if won_learn else "LOSS", reason, r_real, upd["n"], upd["w"])
            except Exception as e:  # noqa: BLE001
                log.warning("learner update fail: %s", e)
        else:
            log.info("close %s (%s) - khong co feats (vi the cu)", sym, reason)
        tg(cfg, fmt_close(sym, f"{reason} R={r_real:+.2f}"))
        # P0-2 / B-091: chi dem kill-switch khi `_record_exit` chua dem (`kill_counted`).
        # Duong dong `SENT`/`_dust_close` khong qua `_record_exit` van duoc dem dung 1 lan.
        if not exr.get("kill_counted"):
            if bot.kill.register_close(bool(exr.get("won", won)), bot.equity or bot.balance,
                                       pnl=exr.get("pnl")):
                log.error("KILL-SWITCH (sau khi dong lenh): %s", bot.kill.reason)
                tg(cfg, fmt_kill(bot.kill.reason))
                bot._flatten("kill-switch")
        log.info("cooldown %s %ss (vua dong)", sym, cfg.cooldown_sec)
    return {"mon": mon, "tripped": bool(bot.kill.tripped), "fatal": None,
            "closed": closed_syms}


def recover_stale(cfg, ex, log, rep) -> list:
    """Vi the ADOPT vua don khoi so sach (san da dong) -> ghi bu CLOSE tu fill NGAY. Tra cac dong vua ghi.

    (23/12, B-092) Truong hop `settle_vanished` khong kip thay: san dong luc bot dang TAT, hoac
    giua luc quet ngay truoc vong ADOPT. Truoc day phai doi lan khoi dong sau (va > 1 gio).
    """
    syms = sorted(set((rep or {}).get("stale") or ()))
    if not syms or cfg.dry_run or not cfg.reconcile_journal:
        return []
    try:
        return list(reconcile_journal(cfg, ex, log=log, symbols=syms).get("rows") or [])
    except Exception as e:  # noqa: BLE001
        log.warning("ghi bu CLOSE cho %s loi: %s", syms, str(e)[:160])
        return []


def uncounted_closes(cfg, since: float) -> list:
    """CLOSE do `reconcile` ghi bu (`recon_at`) SAU `since` = lan cuoi bot luu kill-switch.

    (23/12, B-092) Tuc la chua vao chuoi thua: ghi bu luc khoi dong, bot bi tat truoc khi kip
    dem, hoac nguoi van hanh chay `reconcile.py --apply` trong luc bot tat.
    """
    return [c for c in journal_records(getattr(cfg, "journal_path", "logs/journal.jsonl"))[1]
            if float(c.get("recon_at") or 0) > since]


def count_recovered(bot, cfg, log, rows) -> list:
    """Dua cac CLOSE vua GHI BU tu fill san vao chuoi "thua lien tiep". Tra phan con phai cho.

    (23/12, B-092) `reconcile` chi ghi journal ⇒ lenh thua dong luc bot tat khong bao gio vao
    kill-switch. Quy tac:
      - chi tinh lenh dong trong NGAY UTC hien tai (bo dem ve 0 moi ngay, `note_equity`);
        chua sang ngay moi thi cho vong sau, neu khong se bi xoa mat ngay sau do;
      - dung THU TU THOI GIAN: lo TRUOC mot lenh thang (da ghi hay vua ghi bu) thi khong thuoc
        chuoi hien tai; lenh thang ghi bu chi xoa nhung lan thua TRUOC no.
    """
    rows = sorted(rows or [], key=lambda r: float(r.get("ts") or 0))
    if not rows or bot.kill.day != utc_day():
        return rows
    key = lambda r: (str(r.get("pair")), round(float(r.get("ts") or 0), 3))  # noqa: E731
    mine = {key(r) for r in rows}
    today = [c for c in journal_records(getattr(cfg, "journal_path", "logs/journal.jsonl"))[1]
             if utc_day(float(c.get("ts") or 0)) == bot.kill.day
             and str(c.get("reason")) != "FLATTEN"]         # FLATTEN khong vao chuoi thua
    before, trip = bot.kill.consec_losses, False
    thr = effective_min_loss(bot.equity or bot.balance)     # B-094: nguong theo equity
    effect = lambda c: streak_effect(float(c.get("pnl") or 0), thr)  # noqa: E731  (B-113: theo TIEN)
    for r in rows:
        t, pnl = float(r.get("ts") or 0), float(r.get("pnl") or 0)
        if utc_day(t) != bot.kill.day:
            continue
        after = [c for c in today if float(c.get("ts") or 0) > t]
        if effect(r) < 0:                         # lan thua ghi bu SAU no: vong lap se cong
            n = sum(1 for c in after if key(c) not in mine and effect(c) > 0)
            bot.kill.consec_losses = min(bot.kill.consec_losses, n)
            bot.kill.note_bot_pnl(pnl)                 # B-095: van tinh vao PnL bot hom nay
        elif not any(effect(c) < 0 for c in after):
            trip = bot.kill.register_close(False, bot.equity or bot.balance, pnl=pnl) or trip
        else:
            bot.kill.note_bot_pnl(pnl)                 # lo TRUOC mot lenh thang: khong vao chuoi
    log.warning("KILL-SWITCH: xet %d lenh san tu dong vua ghi bu -> chuoi thua %d -> %d",
                len(rows), before, bot.kill.consec_losses)
    if trip:
        bot._flatten("kill-switch: thua lien tiep")
    save_risk_state(cfg.risk_state_path, bot.kill)
    return []


def halt_on_fatal(bot, cfg, log, fatal) -> None:
    """Dung bot vi loi monitor / kill-switch trip NGAY TRONG `_monitor()` — LUU STATE roi moi thoat.

    (23/12, B-086) Nhanh nay truoc day `break` ma KHONG luu `risk_state.json` ⇒ `tripped` chi
    nam trong RAM ⇒ supervisor bat lai sau 15s va bot TRADE TIEP nhu chua co gi. Do that
    TESTNET 23/12: 05:23:51 trip "5 consecutive losses" → 05:23:55 thoat → 05:27:25 mo 4 lenh
    moi; file state van `tripped=false, trip_ts=0`. P0-2 (01/10) chi va nhanh `mng["tripped"]`.
    Luu TRUOC khi flatten (flatten co the nem loi) va luu lai SAU flatten.
    """
    log.error("monitor loi -> flatten + dung: %s", fatal)
    save_risk_state(cfg.risk_state_path, bot.kill)
    ms_save(cfg.managed_state_path, bot)
    tg(cfg, fmt_kill(str(fatal)))
    try:
        bot._flatten("monitor error")
    finally:
        save_risk_state(cfg.risk_state_path, bot.kill)
        ms_save(cfg.managed_state_path, bot)


def monitor_only_loop(bot, cfg, ex, log, syms, *, sleep_sec=None, max_rounds=None) -> bool:
    """Che do CHI QUAN LY vi the khi kill-switch dang ngung (khong bao gio mo lenh moi).

    Vi sao (02/10, tu thuc te 01-02/10): kill-switch trip luc khoi dong -> ban cu `return`
    ngay, KHONG adopt -> vi the con tren san bi BO QUEN: demo chan moi lenh stop (-4045)
    nen khong co SL tren san, va monitor mem cung khong chay = dung kieu "vi the mo coi"
    da xay ra 01/10 (BTC short 0.0568). Nay: van adopt + monitor + thu arm lai, chi KHONG
    mo lenh moi, va tu phat hien khi nguoi van hanh go lenh ngung.

    Tra True neu kill-switch da duoc go (caller quay lai trade); False neu het `max_rounds`.
    """
    sleep_s = float(cfg.poll_interval_sec if sleep_sec is None else sleep_sec)
    log.error("KILL-SWITCH dang NGUNG: %s | KHONG mo lenh moi — CHI quan ly vi the dang mo. "
              "Go bang `python risk.py --reset` (hoac xoa %s).",
              bot.kill.reason, cfg.risk_state_path)
    tg(cfg, fmt_kill(f"{bot.kill.reason} — bot chi QUAN LY vi the dang mo, khong mo lenh moi"))
    adopt_now(bot, cfg, ex, log, syms)          # vi the tren san phai duoc theo doi
    n = 0
    _last_sig: tuple | None = None              # chi ghi lai state khi CO THAY DOI
    while True:
        n += 1
        heartbeat({"round": n, "phase": "monitor_only"})
        # (02/10) KIEM TRUOC KHI GHI: ban dau kiem SAU khi save_risk_state -> chinh vong lap
        # lai tao file tripped=true moi vong -> `risk.py --reset` (xoa file) khong bao gio
        # duoc phat hien (da gap that khi chay lai bot: reset roi bot van bao "van ngung").
        # (28/12, B-115) `auto_reset` truoc day chi duoc goi trong `kill.check`, ma vong nay khong
        # goi `check` => KILL_AUTO_RESET_HOURS khong bao gio co tac dung. Chi TESTNET, xem `bot.py`.
        why, auto = bot.kill.reason, bot.kill.auto_reset()
        if auto or _kill_cleared(cfg.risk_state_path):
            if auto or not os.path.exists(cfg.risk_state_path):
                # (B-093) `risk.py --reset` xoa file -> load_state khong doi gi => bo dem cu
                # (consec_losses/errors/bot_daily_pnl) va moc DD cu van o RAM, trip lai ngay.
                if not cfg.dry_run:
                    sync_equity(bot, cfg, ex)
                # B-117: chua biet von that -> 0 = giu moc cu
                bot.kill.clear_after_reset(float(bot.equity) if bot.equity_known else 0.0)
            else:
                # file con (sua tay `tripped=false`) -> doc lai state, GIU bo dem
                load_risk_state(cfg.risk_state_path, bot.kill,
                                warn=lambda m: log.warning("%s", m))
                bot.kill.tripped = False
                bot.kill.reason = ""
                bot.kill.trip_ts = 0.0
            how = ""
            if auto:
                save_risk_state(cfg.risk_state_path, bot.kill)   # restart khong duoc thay "ngat" lai
                how = f" TU DONG sau {bot.kill.auto_reset_hours:g} gio (ly do ngat: {why})"
            log.warning("KILL-SWITCH da duoc go%s -> quay lai trade binh thuong", how)
            tg(cfg, f"✅ kill-switch da duoc go{how} -> bot quay lai trade binh thuong")
            return True
        try:
            if getattr(bot, "_adopt_due", ""):          # (B-119) lan doc vi the truoc bi loi
                adopt_now(bot, cfg, ex, log, syms)
            mng = manage_open_positions(bot, cfg, log)
            if mng["fatal"]:
                log.error("MONITOR-ONLY: monitor loi (%s) — dung de khong lam gi sai",
                          mng["fatal"])
                tg(cfg, fmt_kill(f"monitor-only dung: {mng['fatal']}"))
                break
            if n % 10 == 1:      # dinh ky -> nguoi van hanh biet bot con song
                log.warning("MONITOR-ONLY: dang giu %d vi the (%s) — kill-switch van ngung",
                            len(bot.portfolio.positions),
                            ", ".join(sorted(bot.portfolio.positions)) or "khong co")
        except Exception as e:  # noqa: BLE001
            log.exception("monitor-only loi: %s", e)
        # Chi luu khi state DOI (trip/consec/errors/day/equity): tranh "hoi sinh" file
        # tripped sau khi nguoi van hanh xoa luc bot dang cho giua 2 vong.
        sig = (bool(bot.kill.tripped), int(bot.kill.consec_losses), int(bot.kill.errors),
               str(bot.kill.day), float(bot.kill.start_equity or 0),
               float(bot.kill.peak_balance or 0),
               round(float(getattr(bot.kill, "bot_daily_pnl", 0.0) or 0.0), 6))
        if sig != _last_sig:
            save_risk_state(cfg.risk_state_path, bot.kill)
            _last_sig = sig
        ms_save(cfg.managed_state_path, bot)
        beat = {"phase": "monitor_only_end", "round": n,
                "positions": len(bot.portfolio.positions)}
        heartbeat(beat)
        if max_rounds and n >= int(max_rounds):
            return False
        guarded_sleep(bot, cfg, log, sleep_s, beat)
    save_risk_state(cfg.risk_state_path, bot.kill)   # monitor loi -> luu roi dung han
    ms_save(cfg.managed_state_path, bot)
    return False


def watch_until_flat(bot, cfg, ex, log, syms) -> None:
    """(28/12, B-122) Interlock LIVE chan giao dich nhung con vi the ⇒ van canh SL/TP toi khi dong het.

    Truoc day `main` thoat ngay: supervisor bat lai lien tuc ma khong ai dat lai SL/TP bi mat hay ghi
    so lenh san vua dong. KHONG bao gio mo lenh moi.
    """
    adopt_now(bot, cfg, ex, log, syms)
    n = 0
    while bot.portfolio.positions or getattr(bot, "_adopt_due", ""):
        n += 1
        beat = {"phase": "blocked_watch", "round": n, "positions": len(bot.portfolio.positions)}
        heartbeat(beat)
        if n % 10 == 1:
            log.warning("LIVE bi chan giao dich, van canh %d vi the: %s", len(bot.portfolio.positions),
                        ", ".join(sorted(bot.portfolio.positions)) or "(chua doc duoc tren san)")
        if api_ban_until() <= time.time():
            if getattr(bot, "_adopt_due", ""):
                adopt_now(bot, cfg, ex, log, syms)
            mng = manage_open_positions(bot, cfg, log)
            save_risk_state(cfg.risk_state_path, bot.kill)
            ms_save(cfg.managed_state_path, bot)
            if mng["fatal"] or mng["tripped"]:
                return                        # state da luu -> lan bat lai vao che do chi quan ly
        if bot.portfolio.positions or getattr(bot, "_adopt_due", ""):
            guarded_sleep(bot, cfg, log, cfg.poll_interval_sec, beat)


def main() -> None:
    cfg = Settings()
    ex = BinanceFutures(cfg.api_key, cfg.api_secret, cfg.testnet, cfg.dry_run,
                        protect_trigger=cfg.protect_trigger)
    bot = TradingBot(cfg, exchange=ex)
    # P0-watchdog: chan socket -> 1 HTTP call khong treo ca bot vo han
    socket.setdefaulttimeout(float(cfg.socket_timeout_sec))
    heartbeat({"phase": "boot"})
    # (B-092) Moc "bot da dem toi dau" = lan luu kill-switch cuoi. Khong co file = nguoi van hanh
    # vua `--reset` -> khong dem lai lenh cu nao.
    try:
        _counted_at = os.path.getmtime(cfg.risk_state_path)
    except OSError:
        _counted_at = float("inf")
    # P0-2: nap kill-switch da luu -> restart/supervisor KHONG con reset duoc lenh ngung
    load_risk_state(cfg.risk_state_path, bot.kill,
                    warn=lambda m: log.warning("%s", m))
    syms0 = active_symbols(cfg)
    # P0-reconcile: doi chieu journal voi FILL THAT tren san -> ghi bu CLOSE bi thieu
    # (chay CA KHI kill-switch dang ngung: ghi bu chi la so lieu, khong phai giao dich).
    if cfg.reconcile_journal and not cfg.dry_run:
        try:
            _rc = reconcile_journal(cfg, ex, log=log)
            if _rc.get("written"):
                log.warning("RECONCILE: da ghi bu %s lenh dong bi thieu "
                            "(backup=%s)", _rc["written"], _rc.get("backup"))
                tg(cfg, f"[RECONCILE] Journal bi thieu {_rc['written']} lenh dong "
                         f"-> da ghi bu tu fill san (n/PF se dung hon).")
        except Exception as e:  # noqa: BLE001
            log.warning("reconcile journal loi (bo qua, khong anh huong trade): %s", e)
    # (18/10) LOI THAT DA SUA — THU TU: kill-switch phai xu ly TRUOC interlock LIVE.
    # `live_guard` coi "kill-switch dang tripped" la MOT BLOCKER => interlock `return` ngay
    # => bot THOAT, supervisor restart moi 300s => **VONG LAP CRASH** (do that 18/10: lan
    # #254, log 2.6MB) va KHONG BAO GIO vao duoc che do monitor-only (tuc la khong con ai
    # theo doi vi the/bao ve SL). Nay: tripped -> monitor-only (song, van quan ly, tu phat
    # hien khi nguoi van hanh go lenh ngung); het blocker khac moi xet interlock.
    if bot.kill.tripped and getattr(cfg, "kill_monitor_only", True):
        # (02/10) Truoc day: `return` ngay -> vi the con tren san bi bo quen (khong SL tren
        # san vi demo chan -4045, cung khong co monitor mem). Nay: CHI QUAN LY, khong mo moi.
        log.info("TURBO QUET %d cap: %s (kill-switch dang ngung -> chi quan ly vi the)",
                 len(syms0), list(syms0))
        if not monitor_only_loop(bot, cfg, ex, log, syms0):
            return          # van bi chan (hoac monitor loi) -> thoat, supervisor quyet dinh
        # nguoi van hanh da `risk.py --reset` -> roi xuong vong lap trade BINH THUONG
        log.info("kill-switch da duoc go -> bat dau trade binh thuong")
        _counted_at = time.time()       # B-092: lenh thua TRUOC khi nguoi van hanh go thi thoi
    # Phase 5: INTERLOCK LIVE — chan cung khi chua du dieu kien sang tien that
    # (LIVE_CONFIRM, n>=50, PF>=1.2, risk<=2%, lev<=10, kill-switch sach).
    # Dat TRUOC reconcile/adopt de khong ton tien API khi cau hinh chua hop le.
    if not cfg.testnet:
        _lg = live_guard_enforce(cfg, log=log)
        if not _lg["ok"]:
            msg = "LIVE interlock chan: " + "; ".join(_lg["blockers"])
            tg(cfg, fmt_kill(msg))
            watch_until_flat(bot, cfg, ex, log, syms0)
            return
    if bot.kill.tripped:
        log.info("TURBO QUET %d cap: %s (dang ngung boi kill-switch -> khong trade)",
                 len(syms0), list(syms0))
        log.error("KILL-SWITCH dang NGUNG: %s | khong trade. Kiem tra roi chay "
                  "`python risk.py --reset` de xoa %s", bot.kill.reason, cfg.risk_state_path)
        tg(cfg, fmt_kill(f"{bot.kill.reason} - state da luu, bot KHONG trade"))
        return
    # P0-1: ADOPT vi the dang mo THAT tren san (ban cu chi log roi bo qua -> mo trung)
    recover_stale(cfg, ex, log, adopt_now(bot, cfg, ex, log, syms0))
    # B-092: lenh thua dong luc bot tat -> dem NGAY (chua sang ngay moi thi doi `note_equity`)
    _late = count_recovered(bot, cfg, log, uncounted_closes(cfg, _counted_at))
    rounds = int(sys.argv[sys.argv.index("--rounds") + 1]) if "--rounds" in sys.argv else 0
    i = 0
    log.info("TURBO DEMO start: %s (dry_run=%s, SL/TP chay theo gia %s)", syms0, cfg.dry_run,
             getattr(ex, "protect_trigger", "last"))
    tg(cfg, f"🤖 Bot DEMO started (dry_run={cfg.dry_run}). Quét {len(syms0)} cặp / {cfg.poll_interval_sec}s. Chat OK.")
    import datetime as _dt
    _last_heartbeat = time.time()
    global _resume_after_ban          # (19/11, B-068)
    while True:
        i += 1
        heartbeat({"round": i, "phase": "start"})
        # (06/11, B-044) SAN CHAN IP (`-1003` / `418`): moi request tiep theo lam ban
        # dai them (Binance: 2 phut -> 3 ngay). Do that LIVE: 367 dong "I'm a teapot",
        # `banned until ...` lap lai tu 16:33 -> 23:20 vi bot van quet 40 cap moi vong.
        # Nay: co moc bi chan ⇒ BO QUA vong quet (khong gui request), chi ngu.
        _ban = api_ban_until()
        if _ban > time.time():
            log.warning("API BAN: san dang chan IP toi %s -> bo qua vong quet "
                        "(khong gui them request)",
                        time.strftime("%H:%M:%S", time.localtime(_ban)))
            heartbeat({"round": i, "phase": "api_ban"})
            # (19/11, B-068) danh dau de vong quet DAU TIEN sau khi ban het duoc do tre
            _resume_after_ban = True
            time.sleep(max(5.0, min(60.0, _ban - time.time())))
            continue
        # P0-2: kiem tra kill-switch NGAY trong vong lap that (ban cu khong he goi).
        # (02/10) Mac dinh khong thoat han nua: chuyen sang MONITOR-ONLY (van quan ly vi the
        # dang mo, khong mo lenh moi). Dat KILL_MONITOR_ONLY=false de quay lai hanh vi cu.
        if bot.kill.tripped:
            log.error("KILL-SWITCH: %s -> khong mo lenh moi", bot.kill.reason)
            tg(cfg, fmt_kill(bot.kill.reason))
            if getattr(cfg, "kill_monitor_only", True):
                if monitor_only_loop(bot, cfg, ex, log, syms0):
                    _counted_at = time.time()      # B-093: nhu luc khoi dong, khong dem lai lenh cu
                    _late = []
                    continue          # da duoc go lenh ngung -> trade tiep
            bot._flatten("kill-switch")
            break
        if getattr(bot, "_adopt_due", ""):       # (B-119) lan doc vi the truoc bi loi -> doc lai
            _late += recover_stale(cfg, ex, log, adopt_now(bot, cfg, ex, log, syms0))
        # 0) P0-6: dong bo EQUITY THAT (moc DD) — TACH khoi `balance` (chi la tran size
        # cua demo). Gop 2 thu se lam DD sai: balance 1000 vs equity that 4974 -> trip sai.
        if sync_equity(bot, cfg, bot.exchange):
            if bot.kill.note_equity(bot.equity, mode=("demo" if cfg.testnet else "live")):
                log.info("NGAY MOI (UTC %s): moc DD = %.2f USDT", bot.kill.day,
                         bot.kill.start_equity)
        if _late:                      # (B-092) sau `note_equity` (da sang ngay), TRUOC khi mo lenh
            _late = count_recovered(bot, cfg, log, _late)
        # 1) monitor + ghi so khi dong + kiem kill-switch (dung chung voi monitor-only)
        mng = manage_open_positions(bot, cfg, log)
        mon = mng["mon"]
        if mng.get("closed"):
            # (B-092) Luu NGAY: vong quet con vai phut nua, bi tat giua chung thi khong quen lenh thua.
            save_risk_state(cfg.risk_state_path, bot.kill)
            ms_save(cfg.managed_state_path, bot)
        if mng["fatal"]:
            # P0-3: ban cu log warning roi VAN vao lenh moi ngay sau khi da flatten
            halt_on_fatal(bot, cfg, log, mng["fatal"])      # B-086: luu state truoc khi thoat
            break
        if mng["tripped"]:
            log.error("KILL-SWITCH truoc round -> dung trade: %s", bot.kill.reason)
            tg(cfg, fmt_kill(bot.kill.reason))
            # P0-2 fix (01/10): PHAI luu state NGAY tai day. Ban cu break luon ->
            # file logs/risk_state.json giu ban CU (trupped=False, chua tinh lan thua
            # thu 5) -> supervisor restart la bot TU MO LAI va trade tiep du vua trip
            # "5 thua lien tiep". Thuc te gap luc 20:25 (trip roi van chay lai).
            save_risk_state(cfg.risk_state_path, bot.kill)
            ms_save(cfg.managed_state_path, bot)
            if getattr(cfg, "kill_monitor_only", True):
                # (02/10) Khong thoat han nua: chi ngung MO lenh moi, van quan ly vi the.
                log.warning("KILL-SWITCH dang ngung -> chuyen sang MONITOR-ONLY "
                            "(khong mo lenh moi; go bang `python risk.py --reset`)")
                if monitor_only_loop(bot, cfg, ex, log, syms0):
                    _counted_at = time.time()      # B-093
                    _late = []
                    continue          # nguoi van hanh da go lenh ngung -> trade tiep
            break
        try:
            res = turbo_round(bot)
        except Exception as e:  # noqa: BLE001
            log.exception("round %d loi: %s", i, e)
            tg(cfg, f"⚠️ Bot loi round {i}: {str(e)[:200]}")
            res = [{"status": "ERROR", "reason": str(e)[:200]}]
        # (06/11, B-044) Ghi moc bi chan IP neu thay trong ket qua vong nay ⇒ vong sau
        # KHONG quet nua (tranh lam ban dai them) va nguoi van hanh duoc bao 1 lan.
        try:
            _blob = json.dumps(res, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            _blob = str(res)
        _cls = classify_error(_blob)
        _until = float(_cls["ban_until"])
        if _until > time.time() and set_api_ban(_until, reason=_cls["code"]):
            log.error("API BAN: san chan IP toi %s (-1003) -> TAM DUNG quet den luc do",
                      time.strftime("%H:%M:%S", time.localtime(_until)))
            tg(cfg, f"⚠️ Sàn chặn IP tới {time.strftime('%H:%M', time.localtime(_until))} "
                    f"(-1003) → tạm dừng quét, tự chạy lại sau đó.")
        if i % 20 == 0:
            log.info("learner state n=%s w=%s b=%.3f", _learner.n_updates,
                     {k: round(v, 3) for k, v in _learner.w.items()}, _learner.b)
            # (13/10) Nhac lai bai hoc tu journal (advisory) — de nguoi van hanh va
            # hoi dong thay "dang hoc duoc gi" ma khong phai mo file.
            try:
                _les = lessons_gate(cfg, strat="?", setup="?", regime="?", direction="?")
                _n_gates = len(_LESSONS.get("gates") or ())
                if _n_gates or _LESSONS.get("hits"):
                    log.info("LESSONS: %d to hop dang chan | da chan %s lan | %s",
                             _n_gates, sum(_LESSONS["hits"].values()),
                             _LESSONS["hits"] or "chua chan lan nao")
                del _les
            except Exception:  # noqa: BLE001
                pass
        # (13/10) ADOPT DINH KY: ban cu chi adopt luc khoi dong, nen vi the mo/dong
        # trong luc bot chay bi bo quen (entry 'ma' trong managed/portfolio) va lenh
        # dieu kien con lai cua vi the da dong khong duoc don -> tich tu (do that
        # 13/10: LIVE con BNB trong managed trong khi san chi con 3 vi the khac).
        # Adopt lai se: nap vi the that, tinh lai SL/TP neu thieu, don state 'xac',
        # HUY lenh mo coi. Mac dinh 10 vong/lan; 0 = tat.
        _adopt_every = int(os.getenv("ADOPT_EVERY_ROUNDS", "10") or 10)
        if _adopt_every > 0 and i % _adopt_every == 0:
            try:
                rep = adopt_now(bot, cfg, ex, log, syms0)
                _late += recover_stale(cfg, ex, log, rep)
                _late = count_recovered(bot, cfg, log, _late)   # dem NGAY, khong de qua giac ngu
                if rep.get("stale") or rep.get("cleaned") or rep.get("adopted"):
                    log.warning("ADOPT DINH KY vong %d: adopted=%s stale=%s da-don-lenh=%s",
                                i, rep.get("adopted"), rep.get("stale"),
                                rep.get("cleaned"))
            except Exception as e:  # noqa: BLE001
                log.warning("ADOPT DINH KY vong %d loi (bo qua, vong sau thu lai): %s",
                            i, str(e)[:120])
        log.info("round %d monitor=%s -> %s", i, mon, res)
        # P0-6 + P0-2: kiem tra DD ngay (theo equity THAT) va bien dong ATR that su,
        # roi persist state — restart khong duoc quen trang thai ngung.
        if bot.kill.check(bot.equity or bot.balance,
                          float(getattr(bot, "_btc_atr_pct", 0.0) or 0.0),
                          bot_open_pnl=bot.open_bot_pnl()):
            log.error("KILL-SWITCH: %s -> flatten + dung", bot.kill.reason)
            tg(cfg, fmt_kill(bot.kill.reason))
            bot._flatten("kill-switch")
            save_risk_state(cfg.risk_state_path, bot.kill)
            ms_save(cfg.managed_state_path, bot)
            break
        save_risk_state(cfg.risk_state_path, bot.kill)
        ms_save(cfg.managed_state_path, bot)
        _beat = {"round": i, "phase": "end",
                 "equity": round(float(bot.equity or bot.balance or 0), 2)}
        heartbeat(_beat)
        # Het vong bao Telegram: tom tat quyet dinh + alpha/score tung cap (log day realtime)
        # Mac dinh TAT (TELEGRAM_EVERY_ROUND=false) de tranh spam — chi gui khi co lenh.
        try:
            acted = [r for r in res if str(r.get("status", "")).upper() in
                     ("OPENED", "CLOSE", "CLOSED", "KILL", "KILLED", "ORDER_FAILED", "ERROR")]
            _sum = []
            for r in (acted if acted else res):
                s = r.get("symbol", "?").split("/")[0]
                stt = r.get("status", "?")
                extra = ""
                if r.get("alpha") is not None:
                    extra += f" a={r['alpha']:.3f}"
                if r.get("score100") is not None:
                    extra += f" s={r['score100']}"
                if r.get("reason"):
                    extra += f" ({str(r['reason'])[:60]})"
                _sum.append(f"{s}:{stt}{extra}")
            if acted:
                tg(cfg, f"📋 Round {i} | {' | '.join(_sum)}")
            else:
                tg_round(cfg, f"📋 Round {i} | {' | '.join(_sum)}")
        except Exception:
            pass
        if time.time() - _last_heartbeat >= 1800:
            _last_heartbeat = time.time()
            try:
                _b = bot.exchange.fetch_balance_usdt()
                _pos = ", ".join(f"{s}:{p.direction} {round(p.qty,4)}"
                                 for s, p in bot.portfolio.positions.items()) or "trong"
                tg(cfg, f"💓 Heartbeat {_dt.datetime.now().strftime('%H:%M %d/%m')} | wallet~{_b} | vi the: {_pos} | round {i}")
            except Exception:
                pass
        if rounds and i >= rounds:
            break
        guarded_sleep(bot, cfg, log, cfg.poll_interval_sec, _beat)


if __name__ == "__main__":
    main()
