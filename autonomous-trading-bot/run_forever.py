"""Supervisor chay turbo_demo lien tuc, tu restart khi crash.

Chay bang pythonw.exe (khong co cua so console) de song doc lap VS Code:
    pythonw run_forever.py

- Chi 1 instance (khoa theo PID trong logs/.supervisor.lock).
- Ghi marker [supervisor] vao logs/turbo_err.log truoc/sau moi lan restart.
- Tu start lai sau 15s neu turbo_demo thoat (crash/loi mang/...).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import atomic
import hermes_guards as HG

_STORE_HEALTH = HG.StoreHealthProbe(throttle_sec=60.0)
BOOT_FINGERPRINT: dict = {}

ROOT = Path(__file__).resolve().parent
PY = sys.executable
try:                       # doc WATCHDOG_SEC... tu .env (giong config.py)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except Exception:  # noqa: BLE001
    pass
ERR = ROOT / "logs" / "turbo_err.log"
OUT = ROOT / "logs" / "turbo_out.log"
SYNC_OUT = ROOT / "logs" / "state_sync.log"
# (08/10) Dong bo bo nho du an + tu dong sang LIVE: supervisor goi state_sync.py
# moi STATE_SYNC_SEC giay (0 = tat). Xem state_sync.py (5 chot an toan truoc khi doi).
STATE_SYNC_SEC = int(os.getenv("STATE_SYNC_SEC", "1800"))
LOCK = ROOT / "logs" / ".supervisor.lock"
HEARTBEAT = ROOT / "logs" / "heartbeat.json"
RESTART_DELAY_SEC = 15
# P0-spin: 2026-09-30 thuc te — kill-switch tripped lam turbo exit sau ~1s, supervisor
# restart moi 20s => 3500+ lan trong 1 dem: log phinh, dong ERROR that bi chon trong
# bien. Bot thoat NHANH lien tuc thi phai backoff (x2, tran 5 phut).
FAST_EXIT_SEC = 30
BACKOFF_MAX_SEC = 300
# Kill-switch dang TRIPPED thi du restart cung KHONG the trade (turbo tu thoat ngay).
# Ban cu: cu restart moi 300s -> 1 dem ~288 lan + 1 dong loi lap lai => nhin nhu
# "kill-switch trip lien tuc" du that ra chi 1 lan trip. Gio: backoff rieng, dai hon
# (600s -> 1200 -> 2400 -> 3600), va ghi ro phai lam gi (risk.py --reset).
KILL_BLOCKED = "KILL-SWITCH dang NGUNG"
KILL_MIN_SEC = 600
KILL_CAP_SEC = int(os.getenv("SUPERVISOR_KILL_CAP_SEC", "3600"))
# P0-watchdog: bot co the TREO (HTTP khong tra ve) trong khi tien trinh VAN SONG ->
# `p.wait()` khong bao gio tra ve nen supervisor cu KHONG bao gio restart. Nhip tim
# (logs/heartbeat.json, turbo_demo.py ghi moi vong) la kenh duy nhat phat hien duoc:
# qua WATCHDOG_SEC khong co nhip moi -> coi nhu treo -> kill ca cay + restart.
WATCHDOG_SEC = int(os.getenv("WATCHDOG_SEC", "180"))
POLL_SEC = 5


def heartbeat_age(path=None, now=None) -> float | None:
    """So giay ke tu nhip tim cuoi. None = chua co file (bot chua ghi lan nao)."""
    p = HEARTBEAT if path is None else path
    try:
        ts = time.time() if now is None else now
        return max(0.0, ts - p.stat().st_mtime)
    except OSError:
        return None


def should_restart(age: float | None, child_alive: bool, limit: float) -> bool:
    """Chi restart khi: tien trinh con SONG ma nhip tim da cu hon `limit`."""
    if not child_alive or age is None:
        return False
    return float(age) > float(limit)


def touch_heartbeat(path=None) -> None:
    """Ghi nhịp tim TRƯỚC khi spawn — để watchdog không kill con MỚI ngay lập tức.

    (11/10) Ghi **dict** và GIỮ các trường cũ (pid/round của con): bản cũ ghi số trần
    `str(time.time())` ⇒ file lúc là số lúc là dict ⇒ `state_sync` đọc được số và crash
    `'float' object has no attribute 'get'` ⇒ state_sync/auto-live/git NGỪNG chạy.
    """
    p = HEARTBEAT if path is None else path
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        d: dict = {}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                d = raw
        except Exception:  # noqa: BLE001
            d = {}
        d["ts"] = time.time()
        d.setdefault("phase", "supervisor_touch")
        if BOOT_FINGERPRINT:
            d["boot_code_sha"] = BOOT_FINGERPRINT.get("combined")
            d["boot_code_files"] = BOOT_FINGERPRINT.get("files")
        if _STORE_HEALTH.should_attempt_write():
            atomic.write_json_atomic(p, d, indent=None)
            _STORE_HEALTH.note_recovered()
    except OSError as e:
        if _STORE_HEALTH.note_error(e):
            _mark(f"store_health degraded khi ghi heartbeat: {str(e)[:120]}")


def rotate_log(path, max_bytes: int = 5 * 1024 * 1024, keep: int = 2) -> bool:
    """Xoay vong log khi qua `max_bytes` (giu `keep` ban .1/.2, bo ban cu nhat).

    Vi sao: turbo_err.log phinh mai (1.9 MB/ngay + moi lan restart ghi tiep) -> doc
    log cham, va dong ERROR that bi chon trong bien. Goi 1 lan luc supervisor start
    (truoc khi mo file handle de append) nen khong tranh chap voi tien trinh con.
    """
    p = Path(path)
    try:
        if not p.exists() or p.stat().st_size <= int(max_bytes):
            return False
        for i in range(int(keep), 1, -1):
            src = p.with_suffix(p.suffix + f".{i - 1}")
            if src.exists():
                src.replace(p.with_suffix(p.suffix + f".{i}"))
        p.replace(p.with_suffix(p.suffix + ".1"))
        return True
    except OSError:
        return False


def next_delay(run_sec: float, prev_delay: float,
               base: int = RESTART_DELAY_SEC, fast_exit: float = FAST_EXIT_SEC,
               cap: int = BACKOFF_MAX_SEC) -> int:
    """Cho bao lau moi restart lai.

    - Bot chay du lau (>= fast_exit) roi moi thoat/crash -> cho `base` (15s).
    - Bot thoat NGAY (< fast_exit): khong the chay vi ly do ben vung (kill-switch
      tripped, loi cau hinh, thieu key...) -> tang dan 15s -> 30 -> 60 ... tran `cap`.
    """
    if float(run_sec) >= float(fast_exit):
        return int(base)
    return int(min(cap, max(base, float(prev_delay) * 2)))


def tail_has(path, marker: str, nbytes: int = 8192) -> bool:
    """Doc DUOI file log, kiem tra co `marker` khong (mac dinh: kill-switch chan).

    Dung sau khi tien trinh con thoat de phan biet "bi kill-switch chan" (cho doi
    dai, khong phai crash) voi crash that (backoff thuong).
    """
    try:
        with open(path, "rb") as f:
            try:
                f.seek(-int(nbytes), os.SEEK_END)
            except OSError:
                f.seek(0)
            data = f.read()
        return marker.encode("utf-8") in data
    except OSError:
        return False


def plan_delay(run_sec: float, prev_delay: float, kill_blocked: bool = False,
               base: int = RESTART_DELAY_SEC, fast_exit: float = FAST_EXIT_SEC,
               cap: int = BACKOFF_MAX_SEC, kill_min: int = KILL_MIN_SEC,
               kill_cap: int = KILL_CAP_SEC) -> int:
    """Delay cho lan restart ke tiep.

    kill_blocked=True (log duoi co 'KILL-SWITCH dang NGUNG') -> cho lau hon han:
    max(kill_min, prev*2) tran kill_cap. Vi sao: chi nguoi van hanh `python
    risk.py --reset` moi go duoc, restart lien tuc chi lam phinh log.
    """
    if kill_blocked:
        return int(min(kill_cap, max(int(kill_min), int(prev_delay) * 2)))
    return next_delay(run_sec, prev_delay, base, fast_exit, cap)


# ---- (15/10) TU CHAY LLAMAFILE: hoi dong gio chi con model LOCAL bo phieu ------------
# Do duoc 15/10 (3 gio): 10 VETO / 1 ALLOW — TAT CA tu `local/llama3.2-3b-local`.
# Model local = llamafile (server 127.0.0.1:8080). Truoc day no chi chay khi co nguoi
# go tay `tools/llamafile_setup.py --start`; may khoi dong lai / server chet => hoi dong
# CAM ma khong ai bao (cung lop loi da lam mat 48h phieu).
MODELS = ROOT / "models"
LLAMAFILE_AUTOSTART = os.getenv("LLAMAFILE_AUTOSTART", "true").strip().lower() not in (
    "0", "false", "no", "off")
LLAMAFILE_PROBE_SEC = float(os.getenv("LLAMAFILE_PROBE_SEC", "3"))
LLAMAFILE_LOG = ROOT / "logs" / "llamafile_autostart.log"
_AUTO = object()          # sentinel: "tu tim binary trong models/"


def local_base_url(env: dict) -> str:
    """URL server local ma hoi dong dung ('' = khong dung model local / khong phai local)."""
    if not str((env or {}).get("AGENT_COUNCIL_LOCAL") or "").strip():
        return ""
    base = str((env or {}).get("AGENT_LOCAL_BASE_URL") or "").strip()
    if not base:
        return ""
    if not any(h in base for h in ("127.0.0.1", "localhost", "::1")):
        return ""            # server o may khac -> khong phai llamafile cua ta
    return base


def llamafile_binary(models_dir=None) -> Path | None:
    """Binary llamafile trong `models/` (uu tien thin + GGUF, giong tools/llamafile_setup)."""
    d = MODELS if models_dir is None else Path(models_dir)
    try:
        exes = sorted(d.glob("*.exe"))
        gguf = next(iter(sorted(d.glob("*.gguf"))), None)
    except OSError:
        return None
    thin = next((p for p in exes if "thin" in p.name.lower()), None)
    if thin is not None and gguf is not None:
        return thin
    for p in sorted(list(d.glob("*.llamafile*")) + exes):
        if "llamafile-" not in p.name.lower():
            return p
    return thin


def plan_autostart(env: dict, probe_ok: bool, binary_exists: bool,
                   enabled: bool = True) -> str:
    """Co can chay llamafile khong? THUAN TUY -> test duoc.

    Tra: skip_disabled | skip_no_local | skip_remote | already_up | skip_no_binary | start
    """
    if not enabled:
        return "skip_disabled"
    if not str((env or {}).get("AGENT_COUNCIL_LOCAL") or "").strip():
        return "skip_no_local"
    if not local_base_url(env):
        return "skip_remote"
    if probe_ok:
        return "already_up"
    if not binary_exists:
        return "skip_no_binary"
    return "start"


def probe_local(base: str, timeout: float | None = None) -> bool:
    """GET <base>/models -> server local con song? Khong bao gio nem loi."""
    import urllib.request
    t = LLAMAFILE_PROBE_SEC if timeout is None else float(timeout)
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/models", timeout=t) as r:
            return 200 <= int(getattr(r, "status", 200)) < 300
    except Exception:  # noqa: BLE001
        return False


def ensure_llamafile(env: dict, *, enabled=None, probe=probe_local, binary=_AUTO,
                     mark=None) -> str:
    """Chay llamafile neu can (goi moi lan restart). Tra hanh dong da lam.

    `binary=_AUTO` -> tu tim trong `models/`; truyen `None` = "khong co binary" (test).
    `probe`/`mark` tiem duoc -> test khong goi mang, khong ghi log that.
    """
    mk = _mark if mark is None else mark
    en = LLAMAFILE_AUTOSTART if enabled is None else bool(enabled)
    base = local_base_url(env)
    up = probe(base) if (en and base) else False
    b = llamafile_binary() if binary is _AUTO else binary
    action = plan_autostart(env, up, b is not None, en)
    mk("[llamafile] %s (base=%s, binary=%s)"
       % (action, base or "-", Path(b).name if b else "-"))
    if action != "start":
        return action
    try:
        with open(LLAMAFILE_LOG, "a", encoding="utf-8") as lf:
            subprocess.Popen([PY, str(ROOT / "tools" / "llamafile_setup.py"), "--start"],
                             cwd=str(ROOT), stdout=lf, stderr=subprocess.STDOUT, **_hide())
        mk("[llamafile] da spawn --start (log: %s)" % LLAMAFILE_LOG.name)
    except Exception as e:  # noqa: BLE001
        mk("[llamafile] spawn LOI: %s" % str(e)[:120])
        return "spawn_error"
    return action


def _hide() -> dict:
    """kwargs an cua so console cho tien trinh con (12/10: het pop-up taskkill/tasklist)."""
    try:
        import winproc
        return winproc.hide_kwargs()
    except Exception:  # noqa: BLE001
        return {}


def _kill_tree(pid: int) -> bool:
    """Kill ca cay tien trinh (turbo + moi thread/con) tren Windows."""
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, text=True, timeout=30, **_hide())
        return True
    except Exception:  # noqa: BLE001
        return False


def _pid_alive(pid: int) -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}"],
            capture_output=True, text=True, timeout=10, **_hide(),
        ).stdout
        return str(pid) in out
    except Exception:  # noqa: BLE001
        return False


def _acquire_lock() -> bool:
    if LOCK.exists():
        try:
            old = int(LOCK.read_text().strip())
        except (OSError, ValueError):
            old = 0
        if old and _pid_alive(old) and old != os.getpid():
            return False
    try:
        atomic.write_text_atomic(LOCK, str(os.getpid()))
    except OSError:
        LOCK.write_text(str(os.getpid()))     # fallback: van hon khong co lock
    return True


def _mark(msg: str) -> None:
    ERR.parent.mkdir(exist_ok=True)
    with open(ERR, "a", encoding="utf-8") as f:
        f.write(f"[supervisor] {msg} {time.strftime('%Y-%m-%d %H:%M:%S')}\n")


def child_env() -> dict:
    """Env cho tiến trình con — **ĐỌC LẠI `.env` mỗi lần spawn** (giá trị trong .env thắng).

    Vì sao (bug thật 09/10 16:35): `load_dotenv()` chỉ nạp lúc supervisor khởi động và
    `subprocess.Popen` **kế thừa env của supervisor**; `state_sync.restart_bot()` chỉ kill
    tiến trình CON ⇒ con mới vẫn nhận config CŨ (demo key, `BINANCE_TESTNET=true`, danh sách
    symbol cũ) ⇒ **`.env` đã ghi LIVE nhưng bot vẫn giao dịch demo** (đo được: heartbeat
    `equity=4348` là số dư demo trong khi `.env` = LIVE 22 USDT). Đọc lại .env + override
    mỗi lần spawn để lệnh tự-sang-LIVE có hiệu lực thật mà không cần restart supervisor.
    """
    try:
        from dotenv import dotenv_values  # type: ignore
        vals = {k: v for k, v in (dotenv_values(ROOT / ".env") or {}).items()
                if v is not None}
    except Exception:  # noqa: BLE001
        vals = {}
    return {**os.environ, **vals}


def spawn_sync_if_due(next_sync: float, sync_proc):
    """Chạy `state_sync.py` nếu đã đến kỳ. Trả `(next_sync, sync_proc)`.

    Vì sao (bug thật 10/10): trước đây chỉ kiểm tra việc này **trong vòng lặp con ĐANG SỐNG**
    ⇒ khi bot thoát liên tục (kill-switch / LIVE interlock chặn, con thoát sau ~5s) thì
    `state_sync` **NGỪNG chạy**: đo được tick cuối 10/10 08:47 rồi **15 giờ** không cập nhật
    `STATE.md`, không push git, không kiểm auto-live. Nay gọi cả khi con đã thoát.
    """
    if not next_sync or time.time() < next_sync:
        return next_sync, sync_proc
    if sync_proc is not None and sync_proc.poll() is None:
        return next_sync, sync_proc          # lan truoc con dang chay -> doi
    nxt = time.time() + STATE_SYNC_SEC
    try:
        with open(SYNC_OUT, "a", encoding="utf-8") as so:
            sync_proc = subprocess.Popen(
                [PY, str(ROOT / "state_sync.py"), "--git", "--auto-live"],
                # (23/12, B-088) `.env` cua CHINH instance nay phai thang env ke thua: supervisor
                # LIVE duoc bat tu repo TESTNET ⇒ STATE.md cua LIVE ghi "TESTNET (demo)" va
                # `live_guard` trong bao cao bo qua moi chot chan.
                cwd=str(ROOT), stdout=so, stderr=so, env=child_env())
    except Exception as e:  # noqa: BLE001
        _mark(f"state_sync khong chay duoc: {e}")
    return nxt, sync_proc


def main() -> int:
    if not _acquire_lock():
        _mark("already running — exit")
        return 0
    # Xoay vong log TRUOC khi mo handle append (1.9 MB/ngay -> doc log cham,
    # dong ERROR that bi chon trong bien).
    for _p in (ERR, OUT):
        if rotate_log(_p):
            _mark(f"rotate log: {_p.name} -> .1")
    _mark(f"=== supervisor start pid={os.getpid()} ===")
    global BOOT_FINGERPRINT
    BOOT_FINGERPRINT = HG.compute_code_fingerprint(ROOT)
    skew_warned: set[str] = set()
    n = 0
    delay = RESTART_DELAY_SEC
    # (08/10) Dong bo STATE.md + auto-live: chay lan dau sau 30s, sau do moi STATE_SYNC_SEC.
    sync_proc = None
    next_sync = time.time() + 30.0 if STATE_SYNC_SEC > 0 else 0.0
    try:
        while True:
            n += 1
            cur_fp = HG.compute_code_fingerprint(ROOT)
            skew = [f for f in HG.detect_code_skew(BOOT_FINGERPRINT, cur_fp) if f not in skew_warned]
            if skew:
                skew_warned.update(skew)
                _mark("code_skew detected (code tren dia doi sau boot): " + ", ".join(skew))
            env = child_env()
            ensure_llamafile(env)      # (15/10) hoi dong khong duoc cam vi server local chet
            _mark("turbo start #%d (BINANCE_TESTNET=%s, SYMBOLS=%s, MAX_POSITIONS=%s)"
                  % (n, env.get("BINANCE_TESTNET"), env.get("SYMBOLS"),
                     env.get("MAX_POSITIONS")))
            t0 = time.time()
            with open(OUT, "a", encoding="utf-8") as out, \
                    open(ERR, "a", encoding="utf-8") as err:
                touch_heartbeat()
                p = subprocess.Popen(
                    [PY, str(ROOT / "turbo_demo.py")],
                    cwd=str(ROOT), stdout=out, stderr=err, env=env,
                )
                # Poll thay vi p.wait(): phat hien bot TREO du tien trinh con song
                while True:
                    rc = p.poll()
                    if rc is not None:
                        break
                    age = heartbeat_age()
                    if should_restart(age, True, WATCHDOG_SEC):
                        HG.dump_watchdog_stacks(
                            ROOT / "logs" / "watchdog_dump.log",
                            reason=f"pid={p.pid} hb_age={age:.1f}s",
                        )
                        _mark(f"watchdog: nhip tim cu {age:.0f}s > {WATCHDOG_SEC}s "
                              f"nhung pid={p.pid} van song -> KILL + restart")
                        _kill_tree(p.pid)
                        try:
                            rc = p.wait(timeout=30)
                        except Exception:  # noqa: BLE001
                            rc = -9
                        break
                    # (08/10) Dong bo bo nho du an + auto-live (khong chan vong lap).
                    next_sync, sync_proc = spawn_sync_if_due(next_sync, sync_proc)
                    time.sleep(POLL_SEC)
            run_sec = time.time() - t0
            # (11/10) Van phai dong bo khi con DA THOAT (neu khong, bot bi chan lien tuc
            # -> state_sync/auto-live/git NGUNG han).
            next_sync, sync_proc = spawn_sync_if_due(next_sync, sync_proc)
            kill_blocked = tail_has(ERR, KILL_BLOCKED)
            rc_stats = HG.update_restart_counter(
                ROOT / "logs" / "restart_counts.json",
                fast_exit=(run_sec < FAST_EXIT_SEC and not kill_blocked),
            )
            delay = plan_delay(run_sec, delay, kill_blocked)
            if int(rc_stats.get("streak") or 0) >= 5 and not kill_blocked:
                _mark(f"crash-loop streak={rc_stats['streak']} (1h={rc_stats['window_fast_exits']})")
            if kill_blocked:
                _mark(f"turbo exit rc={rc} sau {run_sec:.0f}s — KILL-SWITCH dang chan: "
                      "bot KHONG the trade cho toi khi co nguoi xu ly "
                      "(`python risk.py --reset`). Restart sau "
                      f"{delay}s ({delay // 60} phut), KHONG phai crash.")
            elif run_sec < FAST_EXIT_SEC:
                # Khong the chay -> KHONG spin 20s/lan (3500 lan/dem nhu ban cu):
                # backoff dan va chi ro dong ERROR ngay tren la nguyen nhan.
                _mark(f"turbo exit rc={rc} sau {run_sec:.0f}s — THOAT NHANH: bot khong "
                      "the chay (loi cau hinh / thieu key / ...). "
                      f"Xem dong ERROR ngay tren {n}; restart sau {delay}s")
            else:
                _mark(f"turbo exit rc={rc} sau {run_sec:.0f}s — restart sau {delay}s")
            time.sleep(delay)
    except KeyboardInterrupt:
        _mark("supervisor stopped by user")
        return 130
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
