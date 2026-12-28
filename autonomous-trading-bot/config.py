"""Central configuration — loads from environment (.env supported)."""
from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field

try:
    from dotenv import dotenv_values, load_dotenv  # type: ignore
except Exception:  # noqa: BLE001
    dotenv_values = None  # type: ignore
    load_dotenv = None  # type: ignore


@contextlib.contextmanager
def scoped_instance_env(instance_dir_or_target):
    """Context manager tam nap `.env` cua `testnet`/`live` va khoi phuc `os.environ` khi thoat (`H-09`)."""
    from pathlib import Path as _P
    raw = str(instance_dir_or_target or "").strip()
    low = raw.lower()
    root_dir = _P(__file__).resolve().parent
    if low == "testnet":
        base = root_dir
    elif low == "live":
        base = root_dir.parent / "atb-live"
    else:
        base = _P(raw)
    env_file = base / ".env"
    if not env_file.is_file():
        raise FileNotFoundError(f"scoped_instance_env: khong thay {env_file}")
    if dotenv_values is not None:
        vals = {k: str(v) for k, v in (dotenv_values(str(env_file)) or {}).items() if v is not None}
    else:
        vals = {}
        for ln in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            s = ln.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, _, v = s.partition("=")
            vals[k.strip()] = v.strip().strip('"').strip("'")
    snap = dict(os.environ)
    try:
        os.environ.update(vals)
        yield {"root": str(base), "env_file": str(env_file), "values": dict(vals)}
    finally:
        os.environ.clear()
        os.environ.update(snap)


def load_instance_env(instance_dir) -> str:
    """Nạp `.env` của MỘT INSTANCE khác vào tiến trình hiện tại (override=True).

    (15/10) Vì sao cần: `load_dotenv()` tìm `.env` theo **thư mục của module này**
    (không theo cwd) ⇒ tool chạy từ repo chính nhưng làm việc cho `../atb-live` vẫn dùng
    `.env` testnet (`BINANCE_TESTNET=true` + key demo) ⇒ `-2015 Invalid API-key`, và báo
    cáo sai: snapshot của LIVE ghi `testnet=true` khiến `live_guard` **bỏ qua mọi chốt
    chặn**. Hàm này nạp lại đúng file của instance đích ở thời điểm gọi (không phụ thuộc
    thứ tự import). Trả đường dẫn file đã nạp ('' nếu không có).
    """
    from pathlib import Path as _P
    p = _P(instance_dir) / ".env"
    if load_dotenv is None or not p.exists():
        return ""
    try:
        load_dotenv(str(p), override=True)
        return str(p)
    except Exception:  # noqa: BLE001
        return ""


if load_dotenv is not None:
    # `ATB_ENV_FILE`: chọn `.env` của instance đích NGAY khi import (xem trên).
    _ENV_FILE = os.environ.get("ATB_ENV_FILE", "").strip()
    try:
        if _ENV_FILE:
            load_dotenv(_ENV_FILE, override=True)   # ghi đè: đây là chỉ định rõ ràng
        else:
            load_dotenv()
    except Exception:  # noqa: BLE001
        pass


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _get_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _get_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, str(default))))
    except ValueError:
        return default


def _get_bool(name: str, default: bool) -> bool:
    v = os.getenv(name, str(default)).strip().lower()
    return v in ("1", "true", "yes", "y", "on")


def _default_turbo_bypass() -> bool:
    """(19/10) `turbo_demo` co duoc BO QUA `MAX_POSITIONS` khong? — mac dinh: chi o DEMO.

    Vi sao: `turbo_demo.py` (mo song song nhieu cap de thu mau nhanh) **bo qua
    `MAX_POSITIONS`** va `run_forever.py` chay CHINH script do cho CA HAI instance ⇒
    tren LIVE `MAX_POSITIONS=1` trong `.env` la **chot gia** (do that 19/10: LIVE 8 vi
    the, TESTNET 14 vi the du dat 1). Nay: DEMO ⇒ bo qua (giu toc do thu mau);
    LIVE ⇒ TON TRONG `MAX_POSITIONS`, muon bo qua phai BAT TAY bang
    `TURBO_BYPASS_MAX_POSITIONS=true` (khong khuyen nghi).
    """
    return _get_bool("TURBO_BYPASS_MAX_POSITIONS", _get_bool("BINANCE_TESTNET", True))


_KMO_WARNED = False


def _kill_monitor_only() -> bool:
    """(02/10) KILL_MONITOR_ONLY — BAT BUOC true o DEMO/testnet.

    Vi sao: san demo chan MOI lenh stop (`-4045 Reach max stop order limit`, da kiem chung
    02/10 ngay ca khi so lenh treo = 0) -> khong the co SL tren san, nen monitor mem la
    lop bao ve DUY NHAT. Neu bot thoat han khi kill-switch trip thi vi the con lai tren
    san bi bo quen (dung kieu "vi the mo coi" 01/10). Chi LIVE moi cho phep tat.
    """
    want = _get_bool("KILL_MONITOR_ONLY", True)
    if want or not _get_bool("BINANCE_TESTNET", True):
        return want
    global _KMO_WARNED
    if not _KMO_WARNED:
        _KMO_WARNED = True
        import logging
        logging.getLogger("config").error(
            "KILL_MONITOR_ONLY=false bi BO QUA o DEMO: san demo chan moi lenh stop (-4045) "
            "nen monitor mem la lop bao ve DUY NHAT -> ep bat lai (chi LIVE moi cho phep tat).")
    return True


def _get_tuple(name: str, default: tuple) -> tuple:
    """Parse danh sach symbol cach nhau boi dau phay — dung cho SYMBOLS/EXTRA_SYMBOLS.

    Tra tuple string da strip, loai bo phan tu rong. Neu env khong dat hoac rong
    thi tra default (giup unit test khong can env van chay qua default 4 cap cu).
    """
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    vals = tuple(s.strip() for s in raw.split(",") if s.strip())
    return vals or default


@dataclass(frozen=True)
class Settings:
    # Binance
    api_key: str = field(default_factory=lambda: _get("BINANCE_API_KEY"))
    api_secret: str = field(default_factory=lambda: _get("BINANCE_API_SECRET"))
    # (09/10) KEY LIVE rieng — de san trong .env de KHONG dung den key demo dang chay
    # testnet. state_sync.py dung cap nay de doc VI THAT; khi tu sang LIVE se ghi cap
    # nay vao BINANCE_API_KEY/SECRET. Rong = chua co key live (=> khong the sang LIVE).
    live_api_key: str = field(default_factory=lambda: _get("BINANCE_LIVE_API_KEY"))
    live_api_secret: str = field(default_factory=lambda: _get("BINANCE_LIVE_API_SECRET"))
    testnet: bool = field(default_factory=lambda: _get_bool("BINANCE_TESTNET", True))
    # Phase 5: interlock LIVE — phai bat tay xac nhan moi cho phep chay tien that
    # (xem live_guard.py: con phai dat n>=50, PF>=1.2, risk<=2%, lev<=10, khong tripped).
    live_confirm: bool = field(default_factory=lambda: _get_bool("LIVE_CONFIRM", False))

    # Universe
    symbols: tuple = field(default_factory=lambda: _get_tuple(
        "SYMBOLS", ("BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT")))
    # Cap mo rong khi muon tang toc thu mau testnet (khong bat buoc).
    # Giu DRY vi turbo_demo chi mo them khi con slot trong MAX_POSITIONS.
    extra_symbols: tuple = field(default_factory=lambda: _get_tuple("EXTRA_SYMBOLS", ()))
    timeframe: str = field(default_factory=lambda: _get("TIMEFRAME", "15m"))
    ohlcv_limit: int = field(default_factory=lambda: _get_int("OHLCV_LIMIT", 200))

    # Behaviour
    dry_run: bool = field(default_factory=lambda: _get_bool("DRY_RUN", True))
    poll_interval_sec: int = field(default_factory=lambda: _get_int("POLL_INTERVAL_SEC", 60))
    leverage: int = field(default_factory=lambda: _get_int("LEVERAGE", 5))
    risk_per_trade_pct: float = field(default_factory=lambda: _get_float("RISK_PER_TRADE_PCT", 1.0))
    balance_usdt: float = field(default_factory=lambda: _get_float("BALANCE_USDT", 1000.0))

    # Ranking
    w_tech: float = field(default_factory=lambda: _get_float("W_TECH", 0.65))
    w_sent: float = field(default_factory=lambda: _get_float("W_SENT", 0.35))
    min_alpha_score: float = field(default_factory=lambda: _get_float("MIN_ALPHA_SCORE", 0.35))
    min_edge: float = field(default_factory=lambda: _get_float("MIN_EDGE", 0.10))
    min_score_100: float = field(default_factory=lambda: _get_float("MIN_SCORE_100", 60.0))
    learn_min_edge: float = field(default_factory=lambda: _get_float("LEARN_MIN_EDGE", -0.30))
    max_positions: int = field(default_factory=lambda: _get_int("MAX_POSITIONS", 1))
    # (19/10) Bo qua `MAX_POSITIONS` (xem `_default_turbo_bypass`): DEMO = co, LIVE = KHONG.
    turbo_bypass_max_positions: bool = field(
        default_factory=lambda: _default_turbo_bypass())
    allow_hedge_opposite: bool = field(default_factory=lambda: _get_bool("ALLOW_HEDGE_OPPOSITE", False))

    # Risk / ATR                       (sweep best: SL 2.0, TP 5.0 -> PF 1.242 PASS, E +0.0756R)
    atr_period: int = field(default_factory=lambda: _get_int("ATR_PERIOD", 14))
    sl_atr_mult: float = field(default_factory=lambda: _get_float("SL_ATR_MULT", 2.0))
    tp_atr_mult: float = field(default_factory=lambda: _get_float("TP_ATR_MULT", 5.0))
    max_daily_loss_pct: float = field(default_factory=lambda: _get_float("MAX_DAILY_LOSS_PCT", 2.0))
    #: (22/10) Tu dong go kill-switch sau N gio (0 = tat, phai reset tay). Xem `risk.auto_reset`.
    #: (28/12, B-115) Chi co tac dung tren TESTNET; LIVE luon coi la 0 (`bot.py`).
    kill_auto_reset_hours: float = field(
        default_factory=lambda: _get_float("KILL_AUTO_RESET_HOURS", 0.0))
    #: (23/12, B-095) DD ngay chi tinh PnL CUA BOT (dong + dang mo), khong tinh nap/rut/lenh tay.
    kill_bot_only_dd: bool = field(default_factory=lambda: _get_bool("KILL_BOT_ONLY_DD", True))
    max_atr_pct: float = field(default_factory=lambda: _get_float("MAX_ATR_PCT", 0.05))
    max_consecutive_errors: int = field(default_factory=lambda: _get_int("MAX_CONSECUTIVE_ERRORS", 5))
    min_tp_pct: float = field(default_factory=lambda: _get_float("MIN_TP_PCT", 0.0))
    # Notional toi thieu cua san: Binance USDT-M LIVE = 5 USDT; DEMO/testnet doi khi
    # bao -4164 "notional must be no smaller than 20". Mac dinh theo CHE DO dang chay
    # (co the ghi de bang MIN_NOTIONAL_USDT trong .env) — hoi dong 14 model 01/10 da
    # chi ra rang de 20 tren live se lam bot coi vai vi the nho la "bui" va ghi CLOSE
    # trong khi lenh van con tren san.
    min_notional_usdt: float = field(default_factory=lambda: _get_float(
        "MIN_NOTIONAL_USDT", 20.0 if _get_bool("BINANCE_TESTNET", True) else 5.0))

    # Position life-cycle management (muc 12/13 tai lieu): partial / breakeven / trail
    partial_at_r: float = field(default_factory=lambda: _get_float("PARTIAL_AT_R", 0.3))
    partial_pct: float = field(default_factory=lambda: _get_float("PARTIAL_PCT", 0.5))
    be_at_r: float = field(default_factory=lambda: _get_float("BE_AT_R", 1.0))
    trail_atr_mult: float = field(default_factory=lambda: _get_float("TRAIL_ATR_MULT", 1.0))
    cooldown_sec: int = field(default_factory=lambda: _get_int("COOLDOWN_SEC", 0))
    # (15/11, B-057) Cooldown THEO CAP sau 1 lenh THUA, doc tu JOURNAL (song qua restart).
    # Khac `COOLDOWN_SEC`: cai do la RAM + doi xung (thang cung nghi). 0 = tat.
    pair_cooldown_min: float = field(default_factory=lambda: _get_float("PAIR_COOLDOWN_MIN", 60.0))
    # (15/11, RESEARCH_1115) Phi vs ky vong — quyet dinh duoc ca voi von nho (ti le KHONG phu
    # thuoc von, chi phu thuoc SL% va exp_r). `max_fee_ratio=0` => TAT kiem tra.
    fee_taker_pct: float = field(default_factory=lambda: _get_float("FEE_TAKER_PCT", 0.05))
    max_fee_ratio: float = field(default_factory=lambda: _get_float("MAX_FEE_RATIO", 0.35))
    #: Ky vong R moi lenh — CAP NHAT tu `python tools\perf_report.py --bot-only` (do that 15/11: 0,086).
    exp_r_assumed: float = field(default_factory=lambda: _get_float("EXP_R_ASSUMED", 0.086))
    tg_token: str = field(default_factory=lambda: _get("TELEGRAM_BOT_TOKEN"))
    tg_chat: str = field(default_factory=lambda: _get("TELEGRAM_CHAT_ID"))

    # ---- An toan / P0 hardening (xem README muc 6) ----
    # Tran TONG risk dong thoi (% equity). MAX_POSITIONS=4 x risk 1% = 4% la qua cao
    # cho tien that -> mac dinh 3%, khuyen nghi 2% khi moi len live.
    max_total_risk_pct: float = field(default_factory=lambda: _get_float("MAX_TOTAL_RISK_PCT", 3.0))
    adopt_positions: bool = field(default_factory=lambda: _get_bool("ADOPT_POSITIONS", True))
    # (15/10) Vi the do NGUOI DUNG/bot khac mo -> BO QUA hoan toan (khong adopt, khong
    # dat SL/TP, khong tinh vao slot). Vi du: `ADOPT_SKIP_SYMBOLS=BTW` hoac
    # `BTW/USDT:USDT,SOL/USDT:USDT` (nhan ca 2 dang ten).
    adopt_skip_symbols: str = field(
        default_factory=lambda: _get("ADOPT_SKIP_SYMBOLS", ""))
    # Khi False: vi the mo tay/ngoai bot tren san chi duoc danh dau DUP_SYMBOL de BO QUA
    # (khong mo trung, khong chiem slot MAX_POSITIONS, khong can thiep SL/TP tay), bot tiep tuc
    # xet cac cap khac con phang de vao du slot cua rieng bot.
    adopt_external_positions: bool = field(
        default_factory=lambda: _get_bool("ADOPT_EXTERNAL_POSITIONS", True))
    # (16/10) 'ISOLATED' = tach margin tung vi the (dat ngay truoc khi vao lenh) de vi the
    # do NGUOI DUNG/bot khac mo o che do CROSS khong keo vi the cua bot vao thanh ly.
    # Rong = khong doi (giu nguyen che do san dang co).
    margin_type: str = field(default_factory=lambda: _get("MARGIN_TYPE", ""))
    # (21/10) Von nho + SL rong (mau nguoi van hanh: SL 14xATR15m ~ -9.5%) ⇒ qty theo risk
    # cho notional < minNotional san (5 USDT) ⇒ truoc day `SKIP_NOTIONAL` (mat co hoi).
    # Bat = NANG qty len dung minNotional. Rui ro TANG (tran: minNotional x SL% / equity
    # ~1.5% voi LIVE $40) nen mac dinh TAT; bat qua `SIZE_TO_MIN_NOTIONAL=true`.
    size_to_min_notional: bool = field(
        default_factory=lambda: _get_bool("SIZE_TO_MIN_NOTIONAL", False))
    # DAI (mac dinh 12 gio) thay vi pause 30 phut: loi thanh toan KHONG tu het, thu lai chi
    # ton 5 cuoc goi moi vong + rac journal.
    agent_provider_billing_pause_sec: float = field(
        default_factory=lambda: _get_float("AGENT_PROVIDER_BILLING_PAUSE_SEC", 43200.0))
    round_timeout_sec: int = field(default_factory=lambda: _get_int("ROUND_TIMEOUT_SEC", 90))
    socket_timeout_sec: int = field(default_factory=lambda: _get_int("SOCKET_TIMEOUT_SEC", 20))
    risk_state_path: str = field(default_factory=lambda: _get("RISK_STATE_PATH", "logs/risk_state.json"))
    managed_state_path: str = field(
        default_factory=lambda: _get("MANAGED_STATE_PATH", "logs/managed_state.json"))

    # ---- P0-reconcile: doi chieu journal voi fill san, ghi bu CLOSE bi thieu ----
    # Vi sao can: bot tat/restart trong luc mo vi the -> san dong bang SL/TP nhung
    # khong ai ghi CLOSE -> n/WR/PF/LONG-SHORT thieu -> gate LIVE bi lech.
    # Chi ghi log, KHONG sua risk_state, KHONG gui lenh len san.
    # (Duong dan journal KHONG cau hinh qua env: phai trung voi cho bot ghi.)
    reconcile_journal: bool = field(
        default_factory=lambda: _get_bool("RECONCILE_JOURNAL", True))

    # (02/10) Kill-switch dang ngung -> CHI quan ly vi the dang mo (khong mo lenh moi) thay vi
    # thoat han. Ly do: demo chan moi lenh stop (-4045) nen khi bot thoat, vi the con tren san
    # khong co SL tren san VA cung khong co monitor mem = "vi the mo coi" (da xay ra 01/10).
    # Dat KILL_MONITOR_ONLY=false de quay lai hanh vi cu (thoat + supervisor restart).
    kill_monitor_only: bool = field(default_factory=_kill_monitor_only)

    reconcile_days: int = field(default_factory=lambda: _get_int("RECONCILE_DAYS", 7))
    # Tran tan suat goi API (supervisor spawn lai nhieu lan -> khong quet lien tuc).
    reconcile_min_interval_sec: int = field(
        default_factory=lambda: _get_int("RECONCILE_MIN_INTERVAL_SEC", 3600))

    # ---- Strategy gate: chan setup thuoc strategy dang am (khong ha nguong entry) ----
    # Muc dich: loai nhom setup keo PF xuong (vi du A_TREND_PULLBACK avgR -0.59 30/09)
    # ma khong noim loang tieu chuan vao lenh cho cac strategy khac. Gate chi bat khi
    # du mau (STRAT_MIN_N) va avgR am ro (duoi -STRAT_AVG_R). Tat = STRATEGY_GATE=false.
    strategy_gate: bool = field(default_factory=lambda: _get_bool("STRATEGY_GATE", True))
    # (19/11, B-067) Chan lenh DUA GIA: pha vung (BOS_UP/BOS_DOWN) nhung `classify_strategy`
    # khong tra B_BREAKOUT_RETEST (thieu retest/vol-confirm) ⇒ score la ly do duy nhat de vao.
    # Do that: LIVE n=83 PF 0.53-0.67 (-54 USDT); TESTNET n=152 PF 0.67-0.91 (-74).
    chase_gate: bool = field(default_factory=lambda: _get_bool("CHASE_GATE", True))
    # (19/11, B-068) Chia danh sach cap thanh TUNG DOT (0 = quet het nhu cu). Ly do: 2 instance
    # chung 1 IP, 40 cap/vong ⇒ tai trong weight 1 phut sat tran ⇒ `-1003`, va moi request
    # trong luc bi chan lam ban DAI them (19/11: 11:18 -> 11:59 -> 20:30).
    scan_batch: int = field(default_factory=lambda: _get_int("SCAN_BATCH", 0))
    # Do tre (giay) truoc vong quet DAU TIEN sau restart / sau khi ban het han (0 = khong cho)
    scan_warmup_sec: int = field(default_factory=lambda: _get_int("SCAN_WARMUP_SEC", 0))
    strat_min_n: int = field(default_factory=lambda: _get_int("STRAT_MIN_N", 10))
    strat_avg_r: float = field(default_factory=lambda: _get_float("STRAT_AVG_R", 0.10))
    # Blocklist chu dong: cac strategy da co bang chung am tu BACKTEST (khong can
    # cho du mau journal). Vi du: A_TREND_PULLBACK am ben 14d (n=162) + 30d (n=394).
    strategy_block: tuple = field(
        default_factory=lambda: _get_tuple("STRATEGY_BLOCK", ()))
    strat_stats_path: str = field(
        default_factory=lambda: _get("STRAT_STATS_PATH", "logs/strategy_stats.json"))

    # ---- (13/10) Lessons gate: chan TO HOP dieu kien co bang chung am tu JOURNAL ----
    # Khac strategy_gate (theo 1 truc strategy): day la to hop
    # strategy x setup_type x market_regime x huong, lay tu chinh journal cua instance
    # (`python tools/learn_review.py`). Mac dinh TAT — bat sau khi xem so lieu that.
    lessons_enforce: bool = field(default_factory=lambda: _get_bool("LESSONS_ENFORCE", False))
    lessons_min_n: int = field(default_factory=lambda: _get_int("LESSONS_MIN_N", 20))
    lessons_max_avg_r: float = field(
        default_factory=lambda: _get_float("LESSONS_MAX_AVG_R", -0.20))
    lessons_path: str = field(default_factory=lambda: _get("LESSONS_PATH", "logs/lessons.json"))

    # ---- Phase 1: tang multi-AI agent (CHI CO VAN, mac dinh TAT) ----
    # Agent khong duoc sua qty/SL/TP/kill-switch; quyet dinh cua agent chi duoc
    # ghi vao journal (event=AGENT) de do luong ("shadow"). Bat lenh thuc thi
    # phai la mot thay doi co chu dich sau khi shadow cho thay co loi.
    agents_enabled: bool = field(default_factory=lambda: _get_bool("AGENTS_ENABLED", False))
    agents_shadow: bool = field(default_factory=lambda: _get_bool("AGENTS_SHADOW", True))
    # stub = offline (khong can key) | openai | anthropic (REST, can key trong .env)
    agent_provider: str = field(default_factory=lambda: _get("AGENT_PROVIDER", "stub"))
    agent_model: str = field(default_factory=lambda: _get("AGENT_MODEL", ""))
    agent_role_arbiter_provider: str = field(
        default_factory=lambda: _get("AGENT_ROLE_ARBITER_PROVIDER", ""))
    agent_role_arbiter_model: str = field(
        default_factory=lambda: _get("AGENT_ROLE_ARBITER_MODEL", ""))
    agent_role_reflect_provider: str = field(
        default_factory=lambda: _get("AGENT_ROLE_REFLECT_PROVIDER", ""))
    agent_role_reflect_model: str = field(
        default_factory=lambda: _get("AGENT_ROLE_REFLECT_MODEL", ""))
    agent_role_switch_at: str = field(
        default_factory=lambda: _get("AGENT_ROLE_SWITCH_AT", ""))
    agent_role_macro_provider_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_MACRO_PROVIDER_AFTER", ""))
    agent_role_macro_model_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_MACRO_MODEL_AFTER", ""))
    agent_role_macro_base_url_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_MACRO_BASE_URL_AFTER", ""))
    agent_role_critic_provider_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_CRITIC_PROVIDER_AFTER", ""))
    agent_role_critic_model_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_CRITIC_MODEL_AFTER", ""))
    agent_role_critic_base_url_after: str = field(
        default_factory=lambda: _get("AGENT_ROLE_CRITIC_BASE_URL_AFTER", ""))
    agent_timeout_sec: int = field(default_factory=lambda: _get_int("AGENT_TIMEOUT_SEC", 6))
    agent_antigravity_bin: str = field(
        default_factory=lambda: _get("AGENT_ANTIGRAVITY_BIN", "agy"))
    agent_antigravity_timeout_sec: int = field(
        default_factory=lambda: _get_int("AGENT_ANTIGRAVITY_TIMEOUT_SEC", 30))
    agent_cache_sec: int = field(default_factory=lambda: _get_int("AGENT_CACHE_SEC", 900))
    agent_daily_calls: int = field(default_factory=lambda: _get_int("AGENT_DAILY_CALLS", 200))
    agent_daily_budget_usd: float = field(
        default_factory=lambda: _get_float("AGENT_DAILY_BUDGET_USD", 1.0))
    agent_max_errors: int = field(default_factory=lambda: _get_int("AGENT_MAX_ERRORS", 5))
    agent_max_prompt_tokens: int = field(
        default_factory=lambda: _get_int("AGENT_MAX_PROMPT_TOKENS", 1200))
    # (09/11, B-045) Hieu chuan: ha tran confidence khi bang chung it mau.
    # Do that: brier 0.341 (>0.25 = doan bua) ⇒ hoi dong khai 83% ma chi thang 57%.
    agent_calib_cap: bool = field(default_factory=lambda: _get_bool("AGENT_CALIB_CAP", True))
    agent_calib_n_full: int = field(
        default_factory=lambda: _get_int("AGENT_CALIB_N_FULL", 20))
    agent_calib_max_conf: float = field(
        default_factory=lambda: _get_float("AGENT_CALIB_MAX_CONF", 0.7))
    # ---- (09/11, #4 REPO_IDEAS §29.3) TUOI DU LIEU (freshness/TTL theo nguon) ------
    # Truoc day: nen fetch moi vong, OI/funding cache 600 s, tin tuc khong co moc thoi
    # gian ⇒ hoi dong quyet dinh tren "boi canh" ma khong biet phan nao da cu.
    data_ttl_sec: str = field(default_factory=lambda: _get("DATA_TTL_SEC", ""))
    data_ttl_hard_mult: float = field(
        default_factory=lambda: _get_float("DATA_TTL_HARD_MULT", 3.0))
    data_ttl_candles_base: float = field(
        default_factory=lambda: _get_float("DATA_TTL_CANDLES_BASE", 0.0))
    # Chan cung khi co nguon CHET (qua TTL*he_so). Tat = chi canh bao (van quyet dinh).
    data_ttl_enforce: bool = field(default_factory=lambda: _get_bool("DATA_TTL_ENFORCE", True))
    agent_state_path: str = field(
        default_factory=lambda: _get("AGENT_STATE_PATH", "logs/agent_state.json"))
    # Phase 3: agent phan tich -> de xuat -> gate tat dinh -> file cho nguoi duyet.
    agent_proposals_path: str = field(
        default_factory=lambda: _get("AGENT_PROPOSALS_PATH", "logs/agent_proposals.jsonl"))
    reflect_min_n: int = field(default_factory=lambda: _get_int("REFLECT_MIN_N", 20))

    # ---- Council (hoi dong 2 vong + chu toa) — 01/10, MAC DINH TAT ----
    # Bat: macro -> critic (doc y kien macro) -> arbiter (chu toa) theo quy tac quorum
    # tat dinh trong agents._final_from_council. Van la SHADOW (chi ghi nhan/di Telegram).
    agents_council: bool = field(default_factory=lambda: _get_bool("AGENTS_COUNCIL", False))
    # Hoi dong NHIEU MODEL THAT chay song song (vd claude-sonnet-5.5, gemini-3.8-flash,
    # grok-4.6, kimi-k3...) thay vi 1 model dong 3 vai. Model treo/loi = phieu trang,
    # KHONG co buoc chon 1 model "hop ly nhat". Danh sach: AGENT_COUNCIL_MODELS (csv),
    # trong = dung agents.COUNCIL_MULTI_MODELS (da kiem chung qua CLI 01/10/2026).
    agents_council_multi_model: bool = field(
        default_factory=lambda: _get_bool("AGENTS_COUNCIL_MULTI_MODEL", False))
    agent_council_models: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MODELS", ""))
    # (12/11, B-052) Model Copilot DU PHONG: chi duoc tu them vao hoi dong khi
    # `tools/provider_probe.py --copilot` da do thay chung chay duoc (cache
    # `logs/model_probe.json`). Muc dich: khi nang goi Copilot, KHONG phai sua `.env`
    # hay restart — lan do ke tiep tu dua ten model vao hoi dong.
    # Vi sao can: ten model trong tai lieu CLI khong co trong goi => `MODEL_GATED`
    # (15/15 o B-051); neu dat thang vao AGENT_COUNCIL_MODELS thi MOI vong sinh them
    # 1 cuoc goi that bai + 1 phieu abstain (rac journal, doi khi con lam provider
    # bi coi la "het").
    agent_council_models_candidates: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MODELS_CANDIDATES", ""))
    # (12/11, B-052) Ket qua do model con dung duoc bao lau (ngay). Qua han => hoi dong
    # KHONG tu them candidate nua (tranh dung ten model vua bi go khoi goi).
    agent_council_probe_ttl_days: float = field(
        default_factory=lambda: _get_float("AGENT_COUNCIL_PROBE_TTL_DAYS", 7.0))
    # (15/10) Model bi LOAI khoi phieu (csv). Bang chung: tools/council_eval.py do duoc
    # `local/llama3.2-3b-local` value_r = -1.303 => phieu cua no lam nguoc ket qua.
    # Van ghi journal (de do tiep), chi KHONG tinh vao ket qua hoi dong.
    agent_council_ignore: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_IGNORE", ""))
    agent_council_antigravity: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_ANTIGRAVITY", ""))
    # (05/10) Tam nghi 1 bo hoi dong theo ngay (ISO YYYY-MM-DD): bo QuaProvider do den
    # het ngay nay (vd Copilot het quota hang thang -> AGENT_COUNCIL_COPILOT_UNTIL=2026-11-01).
    # Rong = khong chan. Provider con lai tu lam 100% (khong treo, khong ngat viec).
    agent_council_copilot_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_COPILOT_UNTIL", ""))
    agent_council_antigravity_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_ANTIGRAVITY_UNTIL", ""))
    # Model Muse (Meta Model API, muse/...) tham gia hoi dong (06/10): csv | rong = tat.
    # Can MUSE_API_KEY tai https://dev.meta.ai. Tam nghi theo ngay: AGENT_COUNCIL_MUSE_UNTIL.
    agent_council_muse: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MUSE", ""))
    agent_council_muse_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MUSE_UNTIL", ""))
    # (08/10) Muse Code CLI (muse exec headless) — dung APP Muse trong hoi dong.
    # Can 1 lan `muse login` hoac META_API_KEY; bin = duong dan binary muse.
    agent_council_muse_cli: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MUSE_CLI", ""))
    agent_council_muse_cli_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_MUSE_CLI_UNTIL", ""))
    agent_muse_cli_bin: str = field(
        default_factory=lambda: _get("AGENT_MUSE_CLI_BIN", "muse"))
    agent_muse_cli_args: str = field(
        default_factory=lambda: _get("AGENT_MUSE_CLI_ARGS",
                                     "exec {prompt} --max-model-steps 2 --disable-approval"))
    # Ngan sach LINH HOAT theo do kho: van de de (hau het model dong thuan, it phieu
    # trang) -> dung ngan sach thuong (AGENT_TIMEOUT_SEC/AGENT_DAILY_CALLS/BUDGET o
    # tren), KHONG ton them. Van de kho (hoa phieu HOAC >= AGENT_HARD_ABSTAIN_RATIO
    # model bi treo) -> tu dong thu lai CAC MODEL TREO voi ngan sach "hard" o duoi
    # (bo qua chi phi, uu tien co cau tra loi). Tat bang AGENT_BUDGET_ADAPTIVE=false.
    agent_budget_adaptive: bool = field(
        default_factory=lambda: _get_bool("AGENT_BUDGET_ADAPTIVE", True))
    agent_hard_abstain_ratio: float = field(
        default_factory=lambda: _get_float("AGENT_HARD_ABSTAIN_RATIO", 0.3))
    agent_timeout_sec_hard: float = field(
        default_factory=lambda: _get_float("AGENT_TIMEOUT_SEC_HARD", 240.0))
    agent_daily_calls_hard: int = field(
        default_factory=lambda: _get_int("AGENT_DAILY_CALLS_HARD", 2000))
    agent_daily_budget_usd_hard: float = field(
        default_factory=lambda: _get_float("AGENT_DAILY_BUDGET_USD_HARD", 1000.0))
    # Gui tom tat phien hop hoi dong len Telegram (mac dinh TAT de khong spam).
    agent_tg_votes: bool = field(default_factory=lambda: _get_bool("AGENT_TG_VOTES", False))
    # Hoi dong 2 VONG phan bien (05/10): vong 1 vote mu -> tong hop -> vong 2 moi agent
    # thay y kien cua nhau (peer votes) -> vote lai. Tang chat luong khi hoa phieu/chia re.
    # Dat >=2 de bat; =1 hoac 0 = tat (hanh vi cu: 1 vong duy nhat).
    council_rounds: int = field(default_factory=lambda: _get_int("COUNCIL_ROUNDS", 2))
    # Nguon bang chung de cap quyen veto: "SETUP" (macro/critic) hoac "COUNCIL" (arbiter).
    agent_veto_source: str = field(
        default_factory=lambda: _get("AGENT_VETO_SOURCE", "SETUP").strip().upper() or "SETUP")

    # ---- Phase 4: cap quyen hanh dong CHO AGENT, nhung phai co bang chung shadow ----
    # MAC DINH TAT: chi bat khi agent_authority() chung minh nhom VETO te hon ALLOW
    # (n_veto >= AGENT_VETO_MIN_N va gap >= AGENT_VETO_MIN_GAP). Veto chi duoc PHEP
    # BO QUA 1 lenh (giam rui ro) — khong the tang size/doi SL-TP/dong lenh.
    agents_veto_enabled: bool = field(
        default_factory=lambda: _get_bool("AGENTS_VETO_ENABLED", False))
    agent_veto_min_conf: float = field(
        default_factory=lambda: _get_float("AGENT_VETO_MIN_CONF", 0.7))
    agent_veto_min_n: int = field(default_factory=lambda: _get_int("AGENT_VETO_MIN_N", 10))
    # (08/10) PHAI du ca 2 nhom: chi doi n_veto >= min_n thi CHI CAN 1 lenh ALLOW la
    # du de "chung minh" -> cap quyen veto tren mau vo nghia (thuc te 08/10:
    # COUNCIL granted=True voi n_allow=1). Doi them n_allow >= AGENT_VETO_MIN_ALLOW.
    agent_veto_min_allow: int = field(
        default_factory=lambda: _get_int("AGENT_VETO_MIN_ALLOW", 10))
    agent_veto_min_gap: float = field(
        default_factory=lambda: _get_float("AGENT_VETO_MIN_GAP", 0.15))
    # (13/10) Luat cap quyen: "two_cohort" (cu: VETO vs ALLOW, doi n_allow>=10) hoac
    # "baseline" (VETO vs TOAN BO lenh tang agent da thay — dung khi hoi dong tra
    # nhieu NO_OPINION nen nhom ALLOW qua it de so sanh).
    agent_veto_rule: str = field(
        default_factory=lambda: (_get("AGENT_VETO_RULE", "two_cohort") or "two_cohort").strip().lower())
    agent_veto_baseline_min_n: int = field(
        default_factory=lambda: _get_int("AGENT_VETO_BASELINE_MIN_N", 30))
    # Tu dong ap dung de xuat block/unblock (sau gate tat dinh). MAC DINH TAT.
    agent_auto_apply: bool = field(
        default_factory=lambda: _get_bool("AGENT_AUTO_APPLY", False))

    # ---- (08/10) Dong bo "bo nho du an" (state_sync.py) + TU DONG SANG LIVE ----
    # STATE_SYNC_SEC: supervisor goi `state_sync.py --git --auto-live` moi N giay
    # (0 = tat). Moi lan chay: ghi STATE.md + commit/push len GitHub.
    state_sync_sec: int = field(default_factory=lambda: _get_int("STATE_SYNC_SEC", 1800))
    # AUTO_LIVE_ARMED=true: cho phep state_sync TU doi BINANCE_TESTNET=false khi du
    # CA 5 chot: armed + live_ready OK + live_guard OK + vi THAT >= AUTO_LIVE_MIN_EQUITY
    # + chua doi lan nao (marker logs/.live_flipped). Mac dinh false = khong bao gio tu doi.
    auto_live_armed: bool = field(default_factory=lambda: _get_bool("AUTO_LIVE_ARMED", False))
    auto_live_min_equity: float = field(
        default_factory=lambda: _get_float("AUTO_LIVE_MIN_EQUITY", 100.0))
    auto_sync_live_parity: bool = field(
        default_factory=lambda: _get_bool("AUTO_SYNC_LIVE_PARITY", False))
    auto_resume_atb_live: bool = field(
        default_factory=lambda: _get_bool("AUTO_RESUME_ATB_LIVE", False))
    auto_review_decide: bool = field(
        default_factory=lambda: _get_bool("AUTO_REVIEW_DECIDE", False))
    # Phase 2 — duong KHONG can API key (dung subscription Copilot):
    #   AGENT_PROVIDER=copilot_cli  -> shell ra `copilot -p <prompt>` (can cai that)
    #   AGENT_PROVIDER=vscode_lm    -> POST toi bridge extension dang chay
    agent_copilot_bin: str = field(default_factory=lambda: _get("AGENT_COPILOT_BIN", "copilot"))
    # Vi du chan tool: "-p {prompt} --model {model} --deny-tool write --deny-tool shell"
    agent_copilot_args: str = field(
        default_factory=lambda: _get("AGENT_COPILOT_ARGS", "-p {prompt}"))
    agent_vscode_lm_url: str = field(
        default_factory=lambda: _get("AGENT_VSCODE_LM_URL", "http://127.0.0.1:8765/complete"))
    agent_vscode_lm_token: str = field(
        default_factory=lambda: _get("AGENT_VSCODE_LM_TOKEN", ""))
    # (08/10) Provider thu 4: Qwen Code (QwenLM/qwen-code) headless `qwen -p <prompt>`.
    # Tuong tu AGENT_COPILOT_BIN/ARGS; khong can API key (dung cau hinh qwen-code).
    agent_qwen_bin: str = field(default_factory=lambda: _get("AGENT_QWEN_BIN", "qwen"))
    agent_qwen_args: str = field(
        default_factory=lambda: _get("AGENT_QWEN_ARGS", "-p {prompt}"))
    agent_council_qwen: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_QWEN", ""))
    agent_council_qwen_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_QWEN_UNTIL", ""))
    # QwenCloud hosted OpenAI-compatible API; separate from Qwen Code CLI and local endpoint.
    agent_council_qwencloud: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_QWENCLOUD", ""))
    agent_council_qwencloud_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_QWENCLOUD_UNTIL", ""))
    agent_qwencloud_base_url: str = field(default_factory=lambda: _get(
        "QWENCLOUD_BASE_URL",
        "https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1"))
    agent_qwencloud_api_key: str = field(
        default_factory=lambda: _get("DASHSCOPE_API_KEY", ""))
    agent_qwencloud_timeout_sec: float = field(
        default_factory=lambda: _get_float("QWENCLOUD_TIMEOUT_SEC", 60.0))
    agent_qwencloud_max_tokens: int = field(
        default_factory=lambda: _get_int("QWENCLOUD_MAX_TOKENS", 512))
    agent_qwencloud_reasoning_effort: str = field(
        default_factory=lambda: _get("QWENCLOUD_REASONING_EFFORT", "medium"))
    # Google Gemini API (AI Studio / Vertex AI OpenAI-compatible endpoint).
    agent_council_gemini: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_GEMINI", ""))
    agent_council_gemini_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_GEMINI_UNTIL", ""))
    agent_gemini_base_url: str = field(default_factory=lambda: _get(
        "GEMINI_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta/openai"))
    agent_gemini_api_key: str = field(
        default_factory=lambda: _get("GEMINI_API_KEY", "") or _get("GOOGLE_API_KEY", ""))
    agent_gemini_use_adc: bool = field(
        default_factory=lambda: _get_bool("GEMINI_USE_ADC", False))
    agent_gemini_timeout_sec: float = field(
        default_factory=lambda: _get_float("GEMINI_TIMEOUT_SEC", 45.0))
    agent_gemini_max_tokens: int = field(
        default_factory=lambda: _get_int("GEMINI_MAX_TOKENS", 1024))
    agent_gemini_reasoning_effort: str = field(
        default_factory=lambda: _get("GEMINI_REASONING_EFFORT", "low"))
    gemini_skip_models: str = field(
        default_factory=lambda: _get("GEMINI_SKIP_MODELS", ""))
    # (08/10) Retry loi tam thoi (429/5xx/timeout) truoc khi NO_OPINION (tong so lan goi).
    agent_retry_attempts: int = field(
        default_factory=lambda: _get_int("AGENT_RETRY_ATTEMPTS", 3))
    # Tran chi phi THEO VONG council (USD, 0 = tat - chi tinh chi phi/ngay nhu cu).
    agent_round_budget_usd: float = field(
        default_factory=lambda: _get_float("AGENT_ROUND_BUDGET_USD", 0.0))
    # Provider exhausted lan 1 -> PAUSE so giay nay roi tu mo lai (lan 2 -> block han).
    agent_provider_pause_sec: float = field(
        default_factory=lambda: _get_float("AGENT_PROVIDER_PAUSE_SEC", 1800.0))
    # Fallback chain theo model: 'primary>f1,f2|primary2>g1' (tu dong trong nhom co tien to).
    agent_council_fallbacks: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_FALLBACKS", ""))
    # (08/10) JSON repair: model tra van ban thay vi JSON -> hoi lai 1 lan voi chi dan
    # cuc chat (thay cho fine-tune/structured-output khong phai noi nao cung ho tro).
    agent_json_repair: bool = field(
        default_factory=lambda: _get_bool("AGENT_JSON_REPAIR", True))
    # (08/10) Routing theo bang quyet dinh: viec QUA DE -> chi 1 model (kieu SINGLE LLM
    # CALL $ LOW). 0 = tat (luon dung tier lite/core/hard nhu cu).
    agent_council_single_below: float = field(
        default_factory=lambda: _get_float("AGENT_COUNCIL_SINGLE_BELOW", 0.0))
    # (08/10) Routing URGENT (kieu LPU - do tre thap): tin khan cap >= AGENT_URGENT_MIN
    # -> dung AGENT_COUNCIL_URGENT (csv) thay vi tier thuong. Rong = tat.
    agent_council_urgent: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_URGENT", ""))
    agent_urgent_min: int = field(default_factory=lambda: _get_int("AGENT_URGENT_MIN", 10))
    # (08/10) Model LOCAL mien phi (kieu NPU: $0, private, do tre thap) qua server
    # OpenAI-compatible chay tai may (Ollama/vLLM/llama.cpp). Can AGENT_LOCAL_BASE_URL.
    agent_council_local: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_LOCAL", ""))
    agent_council_local_until: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_LOCAL_UNTIL", ""))
    agent_council_local_enable_at: str = field(
        default_factory=lambda: _get("AGENT_COUNCIL_LOCAL_ENABLE_AT", ""))
    agent_local_base_url: str = field(
        default_factory=lambda: _get("AGENT_LOCAL_BASE_URL", ""))
    agent_local_api_key: str = field(
        default_factory=lambda: _get("AGENT_LOCAL_API_KEY", "local"))
    # (08/10) Timeout rieng cho model LOCAL (CPU cham): 3B ~ 10-30s/cau.
    agent_local_timeout_sec: float = field(
        default_factory=lambda: _get_float("AGENT_LOCAL_TIMEOUT_SEC", 180.0))


    # Sentiment
    cryptopanic_token: str = field(default_factory=lambda: _get("CRYPTOPANIC_TOKEN"))
    sentiment_cache_sec: int = field(default_factory=lambda: _get_int("SENTIMENT_CACHE_SEC", 300))
    block_long_below: float = field(default_factory=lambda: _get_float("BLOCK_LONG_BELOW", -0.5))
    block_short_above: float = field(default_factory=lambda: _get_float("BLOCK_SHORT_ABOVE", 0.5))
    econ_event_gate: bool = field(default_factory=lambda: _get_bool("ECON_EVENT_GATE", False))
    # (07/12) Indicator research upgrades (COMBO_B: Supertrend + ADX>=25; COMBO_E toggles)
    trend_quality_gate: bool = field(default_factory=lambda: _get_bool("TREND_QUALITY_GATE", False))
    supertrend_gate: bool = field(default_factory=lambda: _get_bool("SUPERTREND_GATE", True))
    adx_min: float = field(default_factory=lambda: _get_float("ADX_MIN", 25.0))
    vwma_gate: bool = field(default_factory=lambda: _get_bool("VWMA_GATE", False))
    atr_exp_gate: bool = field(default_factory=lambda: _get_bool("ATR_EXP_GATE", False))
    # (24/12, B-099) Bang diem moi chi bao, trong so hoc tu nen that (`tools/scorecard_train.py`).
    # off = tat · shadow = chi ghi nhat ky · enforce = khong dong y thi khong vao lenh.
    entry_scorecard: str = field(default_factory=lambda: _get("ENTRY_SCORECARD", "off").strip().lower())
    entry_scorecard_top_pct: float = field(
        default_factory=lambda: _get_float("ENTRY_SCORECARD_TOP_PCT", 20.0))
    entry_scorecard_path: str = field(
        default_factory=lambda: _get("ENTRY_SCORECARD_PATH", "scorecard/entry_scorecard.json"))
    # Nen de PHAN TICH: real = san that (ke ca khi giao dich tren demo) · exchange = nhu cu.
    signal_candles: str = field(default_factory=lambda: _get("SIGNAL_CANDLES", "real").strip().lower())
    # Gia san demo lech gia that qua nguong nay (%) thi bo qua cap do.
    signal_max_dev_pct: float = field(default_factory=lambda: _get_float("SIGNAL_MAX_DEV_PCT", 1.0))
    # (27/12, B-114) SL/TP chay theo gia nao: mark = gia mark · last = gia khop · auto = DEMO dung
    # mark (gia khop testnet hay giat ao), LIVE dung last. Xem `exchange.protect_price_type`.
    protect_trigger: str = field(default_factory=lambda: _get("PROTECT_TRIGGER", "auto").strip().lower())
    use_llm_sentiment: bool = field(default_factory=lambda: _get_bool("USE_LLM_SENTIMENT", False))

    def __post_init__(self) -> None:
        total = self.w_tech + self.w_sent
        if total <= 0:
            raise ValueError("W_TECH + W_SENT must be > 0")
        if self.tp_atr_mult / max(self.sl_atr_mult, 1e-9) < 2.0 - 1e-9:
            raise ValueError("TP_ATR_MULT / SL_ATR_MULT must be >= 2.0 (R:R >= 1:2)")
        if self.max_total_risk_pct <= 0:
            raise ValueError("MAX_TOTAL_RISK_PCT must be > 0")
        if self.round_timeout_sec < 10:
            raise ValueError("ROUND_TIMEOUT_SEC must be >= 10 (tranh vong lap bi treo)")
        if not self.symbols:
            raise ValueError("SYMBOLS must be non-empty")
        if len(set(self.extra_symbols) & set(self.symbols)):
            raise ValueError("EXTRA_SYMBOLS must not overlap SYMBOLS")
        # (B-099) Go sai ma im lang thi cong bang diem TAT ma khong ai biet.
        if self.entry_scorecard not in ("off", "shadow", "enforce"):
            raise ValueError("ENTRY_SCORECARD must be off | shadow | enforce")
        if self.signal_candles not in ("real", "exchange"):
            raise ValueError("SIGNAL_CANDLES must be real | exchange")
        if self.protect_trigger not in ("auto", "mark", "last"):
            raise ValueError("PROTECT_TRIGGER must be auto | mark | last")

