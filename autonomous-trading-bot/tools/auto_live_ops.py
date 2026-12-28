"""Dong bo code da kiem chung TESTNET -> atb-live & tu dong go MONITOR-ONLY khi du 7 chot.

    python tools/auto_live_ops.py --check         # kiem tra ca parity + 7 chot (read-only)
    python tools/auto_live_ops.py --sync-only     # chi dong bo code/docs sang atb-live
    python tools/auto_live_ops.py --run-now       # dong bo + kiem tra 7 chot de resume LIVE
    python tools/auto_live_ops.py --dry-run --run-now

Tat ca deu FAIL-CLOSED: bat ky dieu kien nao thieu/khong doc duoc deu bo qua an toan,
khong bao gio sua .env*, logs/*, LESSONS.md, STATE.md, hoac file chi danh cho LIVE.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
LIVE_DIR_DEFAULT = ROOT.parent / "atb-live"
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import atomic            # noqa: E402
import hermes_guards as HG  # noqa: E402
import risk              # noqa: E402

ONLY_LIVE_FILES = frozenset({
    "tools/agent_workflow.py",
    "tests/test_agent_workflow.py",
})
PRESERVE_ROOT_DOCS = frozenset({"LESSONS.md", "STATE.md"})
SYNC_ASSET_DIRS = ("golden", "scorecard", "security", "notebooks")
DEFAULT_WORKFLOW_BULLET = (
    "- tools/agent_workflow.py: workflow Coder/Challenger/Verifier LIVE "
    "(cai ATB-AgentWorkflow-Live); --status, --task-status, --once (dry-run mac dinh)."
)
LIVE_TASK_NAME = "ATB-Supervisor-Live"
RESUMED_MARKER_REL = Path("logs") / ".auto_live_resumed.json"


def _hide() -> dict:
    try:
        import winproc
        return winproc.hide_kwargs()
    except Exception:  # noqa: BLE001
        return {}


def _is_temp_probe(rel: str) -> bool:
    return Path(rel).name.startswith("_")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _py_files_map(base: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    base = Path(base)
    for sub in (base, base / "tools", base / "tests"):
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.py")):
            if not p.is_file():
                continue
            rel = str(p.relative_to(base)).replace("\\", "/")
            if rel in ONLY_LIVE_FILES or _is_temp_probe(rel):
                continue
            out[rel] = p
    return out


def py_code_parity(testnet_dir: Path, live_dir: Path) -> dict:
    """So sanh 100% file .py giua TESTNET va LIVE (bo qua ONLY_LIVE va temp probe _*.py)."""
    tn_map = _py_files_map(Path(testnet_dir))
    lv_map = _py_files_map(Path(live_dir))
    diffs, missing_in_live, extra_in_live = [], [], []
    for rel, src in sorted(tn_map.items()):
        dst = lv_map.get(rel)
        if dst is None:
            missing_in_live.append(rel)
        elif _sha256_bytes(src.read_bytes()) != _sha256_bytes(dst.read_bytes()):
            diffs.append(rel)
    for rel in sorted(lv_map):
        if rel not in tn_map:
            extra_in_live.append(rel)
    ok = not (diffs or missing_in_live or extra_in_live)
    return {
        "ok": ok,
        "diffs": diffs,
        "missing_in_live": missing_in_live,
        "extra_in_live": extra_in_live,
        "checked": len(tn_map),
    }


def _default_git_clean(testnet_dir: Path) -> dict:
    """Kiem tra cay git theo doi (tru STATE.md) co sach khong."""
    try:
        r = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=str(testnet_dir),
            capture_output=True,
            text=True,
            timeout=20,
            **_hide(),
        )
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"git status loi: {str(e)[:120]}", "dirty": []}
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()[:120]
        return {"ok": False, "reason": f"git status rc={r.returncode}: {err}", "dirty": []}
    dirty = []
    for ln in (r.stdout or "").splitlines():
        if not ln.strip():
            continue
        raw_path = ln[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        raw_path = raw_path.strip('"')
        if raw_path == "STATE.md":
            continue
        dirty.append(raw_path)
    if dirty:
        return {
            "ok": False,
            "reason": "tracked git tree dirty: " + ", ".join(dirty[:5]),
            "dirty": dirty,
        }
    return {"ok": True, "dirty": []}


def _default_receipt_check(testnet_dir: Path) -> dict:
    return HG.check_verify_receipt(Path(testnet_dir))


def _default_live_flat(live_dir: Path) -> dict:
    """Kiem tra LIVE co phang tren san (0 vi the, 0 lenh cho) qua orders_audit."""
    import orders_audit as OA
    base = Path(live_dir)
    ban = OA.ban_until(base)
    if ban > time.time():
        return {"ok": False, "deferred": False, "reason": "LIVE api_ban dang hoat dong"}
    env = OA.read_env(base / ".env")
    if not env or not (env.get("BINANCE_API_KEY") and env.get("BINANCE_API_SECRET")):
        return {"ok": False, "deferred": False, "reason": "thieu BINANCE_API_KEY trong LIVE .env"}
    live_flag = str(env.get("BINANCE_TESTNET", "true")).lower() in ("false", "0", "no")
    try:
        cli = OA.build_client(env, live_flag)
        poss = [p for p in (cli.fetch_positions() or []) if abs(float(p.get("contracts") or 0)) > 0]
        orders, err = OA.all_orders(cli)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "deferred": False, "reason": f"khong doc duoc san LIVE: {str(e)[:120]}"}
    if err:
        return {"ok": False, "deferred": False, "reason": f"doc lenh cho LIVE loi: {err}"}
    n_pos = len(poss)
    n_ord = len(orders)
    if n_pos > 0 or n_ord > 0:
        return {
            "ok": False,
            "deferred": True,
            "flat": False,
            "positions": n_pos,
            "orders": n_ord,
            "reason": f"LIVE chua phang (positions={n_pos}, orders={n_ord})",
        }
    return {"ok": True, "flat": True, "positions": 0, "orders": 0}


def _default_stop_live(live_dir: Path) -> dict:
    import restart_bot as RB
    base = Path(live_dir)
    sup_pid = RB.read_supervisor_pid(base)
    child_pid = 0
    try:
        hb = json.loads((base / "logs" / "heartbeat.json").read_text(encoding="utf-8"))
        if isinstance(hb, dict):
            child_pid = int(hb.get("pid") or 0)
    except Exception:  # noqa: BLE001
        child_pid = 0
    stopped_sup = False
    stopped_child = False
    if sup_pid and RB.pid_alive(sup_pid):
        stopped_sup = RB.kill_tree(sup_pid)
        time.sleep(2.0)
    if child_pid and RB.pid_alive(child_pid):
        stopped_child = RB.kill_tree(child_pid)
        time.sleep(1.0)
    return {
        "ok": True,
        "old_supervisor_pid": sup_pid,
        "old_child_pid": child_pid,
        "stopped_supervisor": stopped_sup,
        "stopped_child": stopped_child,
    }


def _default_run_live_task(task_name: str = LIVE_TASK_NAME) -> dict:
    try:
        r = subprocess.run(
            ["schtasks", "/Run", "/TN", str(task_name)],
            capture_output=True,
            text=True,
            timeout=30,
            **_hide(),
        )
        return {
            "ok": r.returncode == 0,
            "code": r.returncode,
            "task": task_name,
            "out": (r.stdout + r.stderr).strip()[:200],
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": -1, "task": task_name, "out": str(e)[:200]}


def _preserve_operations_md(src_bytes: bytes, dst_path: Path, live_dir: Path) -> bytes:
    """Giu bullet tools/agent_workflow.py cua LIVE de drift_docs.py --check dat LECH 0."""
    src_text = src_bytes.decode("utf-8", errors="replace")
    if not (Path(live_dir) / "tools" / "agent_workflow.py").is_file():
        return src_bytes
    if "agent_workflow.py" in src_text:
        return src_bytes
    bullets = []
    if dst_path.is_file():
        try:
            old_lines = dst_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for ln in old_lines:
                if "agent_workflow.py" in ln:
                    bullets.append(ln)
        except OSError:
            pass
    if not bullets:
        bullets = [DEFAULT_WORKFLOW_BULLET]
    sep = "\n\n" if not src_text.endswith("\n") else ("\n" if not src_text.endswith("\n\n") else "")
    merged = src_text + sep + "\n".join(bullets) + "\n"
    return merged.encode("utf-8")


def _collect_sync_items(testnet_dir: Path) -> list[tuple[Path, str]]:
    """Thu thap danh sach (src_path, rel_posix) can dong bo sang LIVE."""
    tn = Path(testnet_dir)
    items: list[tuple[Path, str]] = []
    for p in sorted(tn.glob("*.py")):
        if p.is_file() and not p.name.startswith("_"):
            items.append((p, p.name))
    for p in sorted(tn.glob("*.md")):
        if p.is_file() and p.name not in PRESERVE_ROOT_DOCS:
            items.append((p, p.name))
    for sub in ("tools", "tests"):
        d = tn / sub
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.py")):
            if not p.is_file():
                continue
            rel = f"{sub}/{p.name}"
            if rel in ONLY_LIVE_FILES or p.name.startswith("_"):
                continue
            items.append((p, rel))
    for sub in SYNC_ASSET_DIRS:
        d = tn / sub
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.is_file():
                items.append((p, f"{sub}/{p.name}"))
    return items


def _write_bytes_atomic(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, dst)


def sync_verified_live_parity(
    testnet_dir,
    live_dir,
    *,
    reload_live: bool = True,
    dry_run: bool = False,
    git_status_fn=None,
    receipt_fn=None,
    live_flat_fn=None,
    stop_live_fn=None,
    run_task_fn=None,
) -> dict:
    """Dong bo code/tests/tools/golden/notebooks/docs tu TESTNET -> LIVE sau 3 cong fail-closed."""
    tn = Path(testnet_dir)
    lv = Path(live_dir)
    if not tn.is_dir() or not lv.is_dir():
        return {"ok": False, "synced": False, "reason": "thieu thu muc testnet hoac live"}

    git_res = (git_status_fn or _default_git_clean)(tn)
    if not git_res.get("ok"):
        return {
            "ok": False,
            "synced": False,
            "deferred": False,
            "gate": "git_clean",
            "reason": git_res.get("reason") or "git dirty",
            "git": git_res,
        }

    rcpt_res = (receipt_fn or _default_receipt_check)(tn)
    if not rcpt_res.get("ok"):
        return {
            "ok": False,
            "synced": False,
            "deferred": False,
            "gate": "verify_receipt",
            "reason": rcpt_res.get("reason") or "verify_receipt khong hop le",
            "receipt": rcpt_res,
        }

    flat_res = (live_flat_fn or _default_live_flat)(lv)
    if not flat_res.get("ok"):
        return {
            "ok": False,
            "synced": False,
            "deferred": bool(flat_res.get("deferred")),
            "gate": "live_flat",
            "reason": flat_res.get("reason") or "LIVE khong phang",
            "live_flat": flat_res,
        }

    changed_files: list[str] = []
    py_changed: list[str] = []
    for src, rel in _collect_sync_items(tn):
        dst = lv / rel
        data = src.read_bytes()
        if rel == "OPERATIONS.md":
            data = _preserve_operations_md(data, dst, lv)
        old = dst.read_bytes() if dst.is_file() else None
        if old == data:
            continue
        changed_files.append(rel)
        if rel.endswith(".py"):
            py_changed.append(rel)
        if not dry_run:
            _write_bytes_atomic(dst, data)

    reloaded = False
    stop_res = None
    task_res = None
    if py_changed and reload_live and not dry_run:
        stop_res = (stop_live_fn or _default_stop_live)(lv)
        task_res = (run_task_fn or _default_run_live_task)(LIVE_TASK_NAME)
        reloaded = bool(task_res.get("ok"))

    return {
        "ok": True,
        "synced": bool(changed_files) and not dry_run,
        "dry_run": dry_run,
        "changed_files": changed_files,
        "py_changed": py_changed,
        "reloaded": reloaded,
        "stop": stop_res,
        "task": task_res,
        "parity": py_code_parity(tn, lv) if not dry_run else None,
    }


def _default_btc_atr_1h(testnet_dir: Path, live_dir: Path, atr_period: int = 14) -> float | None:
    import orders_audit as OA
    now = time.time()
    if OA.ban_until(Path(testnet_dir)) > now or OA.ban_until(Path(live_dir)) > now:
        return None
    try:
        from exchange import BinanceFutures
        from indicators import technical_score
        ex = BinanceFutures(api_key="", api_secret="", testnet=False, dry_run=True)
        df = ex.fetch_ohlcv("BTC/USDT:USDT", "1h", 120)
        sc = technical_score(df, atr_period=atr_period)
        val = sc.get("atr_pct")
        return float(val) if val is not None else None
    except Exception:  # noqa: BLE001
        return None


def _read_json_dict(path: Path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _live_health_cfg(cfg, live_dir: Path):
    import state_sync as SS
    if SS.has_live_keys(cfg):
        return cfg
    import orders_audit as OA
    env = OA.read_env(Path(live_dir) / ".env")
    return SimpleNamespace(
        api_key=env.get("BINANCE_API_KEY", ""),
        api_secret=env.get("BINANCE_API_SECRET", ""),
        live_api_key=env.get("BINANCE_LIVE_API_KEY", ""),
        live_api_secret=env.get("BINANCE_LIVE_API_SECRET", ""),
    )


def auto_resume_live_when_ready(
    cfg,
    testnet_dir,
    live_dir,
    *,
    dry_run: bool = False,
    now: float | None = None,
    live_ready_fn=None,
    live_guard_fn=None,
    btc_atr_fn=None,
    live_flat_fn=None,
    equity_health_fn=None,
    resolve_ops_fn=None,
    tg_fn=None,
) -> dict:
    """7 chot fail-closed truoc khi tu dong go kill-switch MONITOR-ONLY cua atb-live."""
    import state_sync as SS
    tn = Path(testnet_dir)
    lv = Path(live_dir)
    now_t = float(now if now is not None else time.time())
    gates: dict = {}

    # Gate 1: AUTO_RESUME_ATB_LIVE=true, risk_state tripped=true, chua resume cung trip_ts
    armed = bool(getattr(cfg, "auto_resume_atb_live", False))
    rs_path = lv / "logs" / "risk_state.json"
    rs = _read_json_dict(rs_path)
    tripped = bool(rs.get("tripped"))
    trip_ts = rs.get("trip_ts")
    marker_path = lv / RESUMED_MARKER_REL
    prev_marker = _read_json_dict(marker_path)
    already_same_trip = bool(
        prev_marker
        and trip_ts is not None
        and prev_marker.get("trip_ts") == trip_ts
    )
    # (28/12, B-116) Go trong CUNG ngay UTC = moc lo ngay dat lai => MAX_DAILY_LOSS_PCT het tac dung:
    # LIVE lo 6%, bi ngat, 30 phut sau duoc go, lo tiep 6%... Khong ro luc ngat thi cung khong mo.
    try:
        trip_day = risk.utc_day(float(trip_ts)) if float(trip_ts or 0) > 0 else ""
    except (TypeError, ValueError, OverflowError, OSError):
        trip_day = ""
    earlier_day = bool(trip_day) and trip_day < risk.utc_day(now_t)
    gates["gate1_armed_and_tripped"] = bool(armed and tripped and not already_same_trip and earlier_day)
    if not armed:
        return {"ok": False, "resumed": False, "blocked_by": "gate1", "reason": "AUTO_RESUME_ATB_LIVE=false", "gates": gates}
    if not tripped:
        return {"ok": False, "resumed": False, "blocked_by": "gate1", "reason": "atb-live risk_state khong tripped", "gates": gates}
    if already_same_trip:
        return {"ok": False, "resumed": False, "blocked_by": "gate1", "reason": f"da auto-resume cho trip_ts={trip_ts}", "gates": gates}
    if not earlier_day:
        return {"ok": False, "resumed": False, "blocked_by": "gate1", "reason": f"LIVE bi ngat ngay {trip_day or '?'} (UTC) -> doi sang ngay UTC moi", "gates": gates}

    # Gate 2: TESTNET live_ready + strict_live_ready_status + live_guard + kill-switch sach
    if live_ready_fn is None:
        import live_ready
        rep_ready = live_ready.check(cfg, journal_path=str(tn / "logs" / "journal.jsonl"))
    else:
        rep_ready = live_ready_fn(cfg)
    strict_rep = SS.strict_live_ready_status(rep_ready, min_bot_trades=20)
    if live_guard_fn is None:
        import live_guard
        rep_guard = live_guard.check(cfg, journal_path=str(tn / "logs" / "journal.jsonl"))
    else:
        rep_guard = live_guard_fn(cfg)
    tn_rs = _read_json_dict(tn / "logs" / "risk_state.json")
    # (28/12, B-115) TESTNET nay tu go kill-switch => vua tu go trong 24 gio van la CHUA sach.
    tn_auto_age = now_t - float(tn_rs.get("last_auto_reset") or 0.0)
    tn_ks_clean = not bool(tn_rs.get("tripped")) and tn_auto_age >= 86400.0
    g2_ok = bool(rep_ready.get("ok") and strict_rep.get("ok") and rep_guard.get("ok") and tn_ks_clean)
    gates["gate2_testnet_ready"] = g2_ok
    if not g2_ok:
        reasons = list(rep_ready.get("blockers") or []) + list(strict_rep.get("missing_samples") or []) + list(rep_guard.get("blockers") or [])
        if not tn_ks_clean:
            reasons.append("TESTNET kill-switch dang tripped hoac vua tu go trong 24 gio")
        return {
            "ok": False,
            "resumed": False,
            "blocked_by": "gate2",
            "reason": "; ".join(reasons) or "TESTNET chua dat live_ready/strict/live_guard",
            "gates": gates,
        }

    # Gate 3: 100% .py code parity
    par = py_code_parity(tn, lv)
    gates["gate3_code_parity"] = bool(par.get("ok"))
    if not par.get("ok"):
        return {
            "ok": False,
            "resumed": False,
            "blocked_by": "gate3",
            "reason": f"code parity lech: diffs={par.get('diffs')} missing={par.get('missing_in_live')}",
            "parity": par,
            "gates": gates,
        }

    # Gate 4: BTC/USDT 1h closed-candle ATR% < max_atr_pct
    import orders_audit as OA
    live_env = OA.read_env(lv / ".env")
    try:
        max_atr = float(live_env.get("MAX_ATR_PCT") or getattr(cfg, "max_atr_pct", 0.02) or 0.02)
    except ValueError:
        max_atr = 0.02
    atr_pct = (btc_atr_fn or _default_btc_atr_1h)(tn, lv, int(getattr(cfg, "atr_period", 14) or 14))
    g4_ok = atr_pct is not None and float(atr_pct) < max_atr
    gates["gate4_btc_atr"] = g4_ok
    if not g4_ok:
        return {
            "ok": False,
            "resumed": False,
            "blocked_by": "gate4",
            "reason": f"BTC 1h ATR%={atr_pct} >= max_atr_pct={max_atr}",
            "gates": gates,
        }

    # Gate 5: LIVE exchange flat
    flat_res = (live_flat_fn or _default_live_flat)(lv)
    gates["gate5_live_flat"] = bool(flat_res.get("ok"))
    if not flat_res.get("ok"):
        return {
            "ok": False,
            "resumed": False,
            "blocked_by": "gate5",
            "reason": flat_res.get("reason") or "LIVE khong phang",
            "gates": gates,
        }

    # Gate 6: LIVE API key health (>= 4/5 reads, eq >= AUTO_LIVE_MIN_EQUITY)
    min_eq = float(getattr(cfg, "auto_live_min_equity", SS.DEFAULT_EQUITY_MIN) or SS.DEFAULT_EQUITY_MIN)
    if equity_health_fn is None:
        hcfg = _live_health_cfg(cfg, lv)
        health = SS.real_equity_health(hcfg, tries=5, min_ok=4)
    else:
        health = equity_health_fn(cfg)
    eq = health.get("eq")
    g6_ok = bool(health.get("ok_n", 0) >= 4 and health.get("stable") and eq is not None and float(eq) >= min_eq)
    gates["gate6_key_health"] = g6_ok
    if not g6_ok:
        return {
            "ok": False,
            "resumed": False,
            "blocked_by": "gate6",
            "reason": f"LIVE key health fail (ok={health.get('ok_n')}/{health.get('tries')}, eq={eq}, min={min_eq})",
            "health": health,
            "gates": gates,
        }

    # Gate 7: backup risk_state.json, unlink risk_state.json, write marker, resolve ops_questions, Telegram
    gates["gate7_ready_to_resume"] = True
    if dry_run:
        return {
            "ok": True,
            "resumed": False,
            "dry_run": True,
            "trip_ts": trip_ts,
            "equity": eq,
            "btc_atr_pct": atr_pct,
            "gates": gates,
        }

    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now_t))
    backup_path = lv / "logs" / f"risk_state.json.bak-autoresume-{stamp}"
    raw_rs = rs_path.read_text(encoding="utf-8", errors="replace")
    atomic.write_text_atomic(backup_path, raw_rs)
    rs_path.unlink()

    marker_data = {
        "trip_ts": trip_ts,
        "reason": str(rs.get("reason") or ""),
        "resumed_ts": now_t,
        "backup": str(backup_path),
        "equity": float(eq),
        "btc_atr_pct": float(atr_pct),
    }
    atomic.write_json_atomic(marker_path, marker_data, indent=1)

    resolved = []
    try:
        if resolve_ops_fn is not None:
            resolved = resolve_ops_fn(lv)
        else:
            import ops_queue as OQ
            resolved = OQ.auto_resolve(
                "KILL-SWITCH",
                by="auto_live_ops",
                reason="auto_resume_live_when_ready vuot 7/7 chot an toan",
                open_path=lv / "logs" / "ops_questions.json",
                done_path=lv / "logs" / "ops_queue.json",
                now=now_t,
            )
    except Exception:  # noqa: BLE001
        resolved = []

    notice = (
        f"AUTO-RESUME LIVE: da vuot 7/7 chot an toan | eq={float(eq):.2f} USDT | "
        f"BTC_1h_ATR={float(atr_pct):.2%} | da backup & xoa risk_state.json (trip_ts={trip_ts})"
    )
    try:
        if tg_fn is not None:
            tg_fn(cfg, notice)
        else:
            SS.notify_tg(cfg, notice)
    except Exception:  # noqa: BLE001
        pass

    return {
        "ok": True,
        "resumed": True,
        "trip_ts": trip_ts,
        "backup": str(backup_path),
        "marker": str(marker_path),
        "resolved_ops": len(resolved or []),
        "equity": float(eq),
        "btc_atr_pct": float(atr_pct),
        "gates": gates,
    }


def main(argv: list | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="Tu dong dong bo code parity & resume atb-live khi du 7 chot")
    ap.add_argument("--run-now", action="store_true", help="chay sync parity + auto-resume ngay")
    ap.add_argument("--sync-only", action="store_true", help="chi chay sync parity")
    ap.add_argument("--check", action="store_true", help="kiem tra dry-run khong sua file")
    ap.add_argument("--dry-run", action="store_true", help="khong ghi file / khong reload")
    ap.add_argument("--no-reload", action="store_true", help="khong restart supervisor LIVE du .py doi")
    ap.add_argument("--testnet-dir", default=str(ROOT))
    ap.add_argument("--live-dir", default=str(LIVE_DIR_DEFAULT))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    tn = Path(args.testnet_dir)
    lv = Path(args.live_dir)
    dry = bool(args.dry_run or args.check)

    from config import Settings
    cfg = Settings()

    out: dict = {"dry_run": dry, "testnet_dir": str(tn), "live_dir": str(lv)}
    if args.sync_only:
        out["sync"] = sync_verified_live_parity(
            tn, lv, reload_live=not args.no_reload, dry_run=dry)
    elif args.run_now or args.check or True:
        out["sync"] = sync_verified_live_parity(
            tn, lv, reload_live=not args.no_reload, dry_run=dry)
        out["resume"] = auto_resume_live_when_ready(cfg, tn, lv, dry_run=dry)

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        s = out.get("sync") or {}
        print(
            "SYNC: ok=%s synced=%s changed=%d py_changed=%d reloaded=%s | %s"
            % (s.get("ok"), s.get("synced"), len(s.get("changed_files") or []),
               len(s.get("py_changed") or []), s.get("reloaded"),
               s.get("reason") or "OK")
        )
        if "resume" in out:
            r = out["resume"]
            print(
                "RESUME: ok=%s resumed=%s blocked_by=%s | %s"
                % (r.get("ok"), r.get("resumed"), r.get("blocked_by") or "-",
                   r.get("reason") or "READY")
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
