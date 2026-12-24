"""Dong goi du lieu sach, sweep Walk-Forward GPU Colab / CPU va kiem dinh ket qua.

Dung chung cho ca:
  1. VS Code Google Colab extension (`notebooks/colab_gpu_quant_sweep.ipynb` -> GPU T4/L4/A100)
  2. Chay offline tren CPU may local (NumPy/stdlib fallback khi khong co CUDA/torch)

Chay:
    python tools/colab_quant_pack.py --check
    python tools/colab_quant_pack.py --export --target both
    python tools/colab_quant_pack.py --run-learner-grid --target both
    python tools/colab_quant_pack.py --import-result logs/colab_result.json
    python tools/colab_quant_pack.py --import-result logs/colab_result.json --apply-learner

Ranh gioi an toan:
  - KHONG BAO GIO dong goi `.env*`, API key, secret hay raw logs chua token vao bundle zip.
  - Quet secret truoc khi ghi zip (`scan_text_for_secrets`).
  - Import ket qua KIEM TRA schema + finite + cong OOS (`live_ready`: n>=20, PF(R)>=1.20,
    PF($)>=1.10, breakeven_fee_bps>=10.0). KHONG BAO GIO tu sua `atb-live/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LIVE_DIR = ROOT.parent / "atb-live"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

# ---- Cau hinh & cong kiem dinh (tap trung mot cho) --------------------------
SCHEMA_BUNDLE = "colab_quant_bundle_v1"
SCHEMA_RESULT = "colab_quant_result_v1"

DEFAULT_MIN_OOS_TRADES = 20
DEFAULT_MIN_PF_R = 1.20
DEFAULT_MIN_PF_PNL = 1.10
DEFAULT_MIN_BREAKEVEN_BPS = 10.0
DEFAULT_MIN_POSITIVE_WINDOWS = 3
DEFAULT_N_WINDOWS = 4
DEFAULT_TRAIN_FRAC = 0.70

DEFAULT_L2_GRID = (0.01, 0.05, 0.2, 0.5, 1.0, 2.0)
DEFAULT_HALF_LIFE_GRID = (0.0, 3.0, 7.0, 14.0)
DEFAULT_R_WEIGHT_GRID = (False, True)
DEFAULT_EDGE_THRESHOLD_GRID = (
    -0.40, -0.35, -0.30, -0.25, -0.20, -0.15, -0.10, -0.05, 0.0, 0.05, 0.10, 0.15
)
DEFAULT_SWEEP_MODES = ("baseline", "st_adx", "fakey", "channel_bounce")
DEFAULT_SWEEP_ALPHAS = (0.05, 0.10, 0.15)
DEFAULT_SWEEP_SCORES = (0.0, 55.0, 65.0)
DEFAULT_SWEEP_SYMBOLS = (
    "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT",
    "ADA/USDT:USDT", "DOGE/USDT:USDT", "AVAX/USDT:USDT", "LINK/USDT:USDT",
)

BUNDLE_MODULES = (
    "indicators.py",
    "learner.py",
    "strategy.py",
    "trade_mgmt.py",
    "backtest.py",
    "tools/learner_refit.py",
    "tools/stress_harness.py",
    "tools/colab_quant_pack.py",
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b")),
    ("google_oauth_token", re.compile(r"\bya29\.[0-9A-Za-z_\-.]{16,}\b")),
    ("sk_api_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b")),
    ("telegram_bot_token", re.compile(r"/bot[0-9]+:[A-Za-z0-9_\-]{10,}")),
    ("env_secret_assign", re.compile(
        r"^\s*(?:BINANCE(?:_LIVE)?_API_(?:KEY|SECRET)|DASHSCOPE_API_KEY|"
        r"GEMINI_API_KEY|GOOGLE_API_KEY|OPENAI_API_KEY|MUSE_API_KEY|"
        r"TELEGRAM_BOT_TOKEN)\s*=\s*\S+",
        re.MULTILINE,
    )),
)


def _finite(val: Any, default: float = 0.0) -> float:
    try:
        x = float(val)
    except (TypeError, ValueError):
        return float(default)
    return x if math.isfinite(x) else float(default)


def _sanitize_json_obj(obj: Any) -> Any:
    if isinstance(obj, bool) or obj is None or isinstance(obj, (str, int)):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"non-finite float rejected: {obj}")
        return obj
    if isinstance(obj, dict):
        return {str(k): _sanitize_json_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_obj(x) for x in obj]
    raise TypeError(f"unsupported JSON type: {type(obj).__name__}")


def scan_text_for_secrets(text: str) -> list[str]:
    """Tra danh sach ten mau secret phat hien trong `text` (rong = sach)."""
    s = str(text or "")
    hits: list[str] = []
    for name, pat in SECRET_PATTERNS:
        if pat.search(s):
            hits.append(name)
    return hits


def _assert_no_secrets(label: str, text: str) -> None:
    hits = scan_text_for_secrets(text)
    if hits:
        raise ValueError(f"secret detected in {label}: {', '.join(hits)}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _target_dir(name: str) -> Path:
    low = str(name or "testnet").lower()
    if low == "testnet":
        return ROOT
    if low == "live":
        return LIVE_DIR
    return Path(name)


def extract_sanitized_trades(journal_path: Path) -> list[dict]:
    """Trich xuat danh sach lenh ghep cap da lam sach (khong token/secret, so huu han)."""
    import learner as L
    import learner_refit as LR

    p = Path(journal_path)
    if not p.is_file():
        return []
    feats_keys = tuple(L.FEATURES)
    rich = LR.pair_trades_rich(p)
    out: list[dict] = []
    for it in rich:
        raw_feats = it.get("feats") or {}
        clean_feats = {k: round(_finite(raw_feats.get(k, 0.0)), 6) for k in feats_keys}
        out.append({
            "pair": str(it.get("pair") or "")[:32],
            "direction": "LONG" if str(it.get("direction") or "LONG").upper() == "LONG" else "SHORT",
            "entry_ts": round(_finite(it.get("entry_ts")), 3),
            "exit_ts": round(_finite(it.get("exit_ts")), 3),
            "pnl": round(_finite(it.get("pnl")), 6),
            "r_mult": round(_finite(it.get("r_mult")), 4),
            "reason": str(it.get("reason") or "")[:32],
            "feats": clean_feats,
        })
    return out


def export_bundle(
    out_zip: str | Path = ROOT / "logs" / "colab_bundle.zip",
    *,
    target: str = "both",
    csv_dir: str | Path | None = None,
    root_dir: Path | None = None,
) -> dict:
    """Dong goi module quant thuan + trade sach + manifest SHA256 thanh zip nguyen tu."""
    base = Path(root_dir) if root_dir else ROOT
    zip_path = Path(out_zip)
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    targets = ["testnet", "live"] if str(target).lower() == "both" else [str(target).lower()]
    file_hashes: dict[str, str] = {}
    trade_counts: dict[str, int] = {}
    entries: list[tuple[str, bytes]] = []

    code_h = hashlib.sha256()
    for rel in BUNDLE_MODULES:
        src = base / rel
        if not src.is_file():
            continue
        raw = src.read_bytes()
        _assert_no_secrets(rel, raw.decode("utf-8", errors="replace"))
        entries.append((rel, raw))
        h = _sha256_bytes(raw)
        file_hashes[rel] = h
        code_h.update(rel.encode("utf-8"))
        code_h.update(raw)

    for tgt in targets:
        tdir = base if (root_dir and tgt == "testnet") else _target_dir(tgt)
        jpath = tdir / "logs" / "journal.jsonl"
        trades = extract_sanitized_trades(jpath)
        trade_counts[tgt] = len(trades)
        arc = f"data/{tgt}_trades.json"
        payload = json.dumps(
            _sanitize_json_obj(trades), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        _assert_no_secrets(arc, payload)
        raw = payload.encode("utf-8")
        entries.append((arc, raw))
        file_hashes[arc] = _sha256_bytes(raw)

    if csv_dir:
        cdir = Path(csv_dir)
        if cdir.is_dir():
            for cf in sorted(cdir.glob("*.csv")):
                if cf.name.lower().startswith(".env"):
                    continue
                raw = cf.read_bytes()
                _assert_no_secrets(f"klines/{cf.name}", raw.decode("utf-8", errors="replace"))
                arc = f"klines/{cf.name}"
                entries.append((arc, raw))
                file_hashes[arc] = _sha256_bytes(raw)

    manifest = {
        "schema_ver": SCHEMA_BUNDLE,
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "code_sha256": code_h.hexdigest()[:16],
        "targets": targets,
        "trade_counts": trade_counts,
        "gates": {
            "min_oos_trades": DEFAULT_MIN_OOS_TRADES,
            "min_pf_r": DEFAULT_MIN_PF_R,
            "min_pf_pnl": DEFAULT_MIN_PF_PNL,
            "min_breakeven_bps": DEFAULT_MIN_BREAKEVEN_BPS,
        },
        "files": file_hashes,
    }
    manifest_raw = json.dumps(
        _sanitize_json_obj(manifest), ensure_ascii=False, indent=2, allow_nan=False
    ).encode("utf-8")
    entries.append(("manifest.json", manifest_raw))

    tmp_path = zip_path.with_suffix(zip_path.suffix + ".tmp")
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arc, data in entries:
                zf.writestr(arc, data)
        os.replace(tmp_path, zip_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return {
        "zip_path": str(zip_path),
        "bytes": zip_path.stat().st_size,
        "n_files": len(entries),
        "code_sha256": manifest["code_sha256"],
        "trade_counts": trade_counts,
    }


def detect_compute_backend() -> dict:
    """Phat hien GPU CUDA (PyTorch) hoac CPU fallback."""
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            idx = torch.cuda.current_device()
            props = torch.cuda.get_device_properties(idx)
            vram_gb = round(float(getattr(props, "total_memory", 0)) / (1024 ** 3), 2)
            return {
                "device": "cuda",
                "backend": "torch_cuda",
                "gpu_name": str(getattr(props, "name", "CUDA")),
                "vram_gb": vram_gb,
            }
        return {"device": "cpu", "backend": "torch_cpu", "gpu_name": "", "vram_gb": 0.0}
    except Exception:  # noqa: BLE001
        return {"device": "cpu", "backend": "stdlib_cpu", "gpu_name": "", "vram_gb": 0.0}


def _quantile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    xs = sorted(vals)
    i = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return round(float(xs[i]), 4)


def gpu_or_cpu_bootstrap_stress(
    rs: list[float],
    *,
    n_paths: int = 20000,
    n_trades: int = 200,
    risk_pct: float = 0.5,
    cap_pct: float = 6.0,
    trades_per_day: int = 6,
    seed: int = 7,
) -> dict:
    """Monte-Carlo bootstrap & permutation drawdown (GPU CUDA neu co, CPU fallback tat dinh)."""
    pool = [_finite(r) for r in (rs or [])]
    if not pool:
        return {
            "backend": "empty", "n_rs": 0, "n_paths": 0,
            "p_final_neg": 1.0, "final_r_med": 0.0, "final_r_p10": 0.0,
            "dd_r_p90": 0.0, "daily_trip_prob": 0.0,
            "sharpe_ci": {"p05": 0.0, "p95": 0.0, "prob_positive": 0.0},
            "dd_perm_pvalue": 1.0,
        }

    n_p = max(1, int(n_paths))
    n_t = max(1, int(n_trades))
    tpd = max(1, int(trades_per_day))
    backend_info = detect_compute_backend()

    if backend_info["backend"] == "torch_cuda":  # pragma: no cover - GPU path
        import torch  # type: ignore

        dev = torch.device("cuda")
        gen = torch.Generator(device=dev)
        gen.manual_seed(int(seed))
        r_t = torch.tensor(pool, dtype=torch.float32, device=dev)
        idx = torch.randint(0, len(pool), (n_p, n_t), generator=gen, device=dev)
        mat = r_t[idx]
        cum = torch.cumsum(mat, dim=1)
        finals = cum[:, -1]
        peaks = torch.cummax(torch.cat([torch.zeros((n_p, 1), device=dev), cum], dim=1), dim=1).values[:, 1:]
        dds = torch.max(peaks - cum, dim=1).values
        means = mat.mean(dim=1)
        stds = mat.std(dim=1, unbiased=False).clamp_min(1e-9)
        sharpes = means / stds * math.sqrt(252.0)

        d_idx = torch.randint(0, len(pool), (n_p, tpd), generator=gen, device=dev)
        day_pnl = r_t[d_idx].sum(dim=1) * float(risk_pct)
        trip_prob = float((day_pnl <= -abs(float(cap_pct))).float().mean().item())

        # Permutation MaxDD p-value
        n_perm = min(2000, n_p)
        obs_cum = torch.cumsum(r_t, dim=0)
        obs_peak = torch.cummax(torch.cat([torch.zeros(1, device=dev), obs_cum], dim=0), dim=0).values[1:]
        obs_dd = float(torch.max(obs_peak - obs_cum).item())
        perm_hits = 0
        for _ in range(n_perm):
            perm = r_t[torch.randperm(len(pool), generator=gen, device=dev)]
            pc = torch.cumsum(perm, dim=0)
            pp = torch.cummax(torch.cat([torch.zeros(1, device=dev), pc], dim=0), dim=0).values[1:]
            if float(torch.max(pp - pc).item()) >= obs_dd:
                perm_hits += 1

        return _sanitize_json_obj({
            "backend": "torch_cuda",
            "n_rs": len(pool),
            "n_paths": n_p,
            "p_final_neg": round(float((finals < 0).float().mean().item()), 4),
            "final_r_med": round(float(torch.quantile(finals, 0.5).item()), 4),
            "final_r_p10": round(float(torch.quantile(finals, 0.1).item()), 4),
            "dd_r_p90": round(float(torch.quantile(dds, 0.9).item()), 4),
            "daily_trip_prob": round(trip_prob, 4),
            "sharpe_ci": {
                "p05": round(float(torch.quantile(sharpes, 0.05).item()), 4),
                "p95": round(float(torch.quantile(sharpes, 0.95).item()), 4),
                "prob_positive": round(float((sharpes > 0).float().mean().item()), 4),
            },
            "dd_perm_pvalue": round(float(perm_hits / max(1, n_perm)), 4),
        })

    # CPU fallback (deterministic via stress_harness)
    import stress_harness as SH

    cpu_paths = min(n_p, 2000)
    rep = SH.stress(
        pool, n_paths=cpu_paths, n_trades=n_t,
        risk_pct=risk_pct, cap_pct=cap_pct, trades_per_day=tpd, seed=seed, shocks=(0.0,)
    )
    sh_ci = SH.bootstrap_sharpe_ci(pool, n_boot=min(cpu_paths, 1000), seed=seed)
    dd_p = SH.dd_permutation_pvalue(pool, 1000.0, n_perm=min(cpu_paths, 500), seed=seed)
    trip_prob = SH.daily_trip_prob(
        pool, risk_pct=risk_pct, cap_pct=cap_pct,
        trades_per_day=tpd, n_paths=cpu_paths, seed=seed,
    )
    return _sanitize_json_obj({
        "backend": "cpu_fallback",
        "n_rs": len(pool),
        "n_paths": cpu_paths,
        "p_final_neg": round(_finite(rep.get("p_final_neg")), 4),
        "final_r_med": round(_finite(rep.get("final_r_med")), 4),
        "final_r_p10": round(_finite(rep.get("final_r_p10")), 4),
        "dd_r_p90": round(_finite(rep.get("dd_r_p90")), 4),
        "daily_trip_prob": round(_finite(trip_prob), 4),
        "sharpe_ci": {
            "p05": round(_finite(sh_ci.get("p05")), 4),
            "p95": round(_finite(sh_ci.get("p95")), 4),
            "prob_positive": round(_finite(sh_ci.get("prob_positive")), 4),
        },
        "dd_perm_pvalue": round(_finite(dd_p.get("p_value_dd"), 1.0), 4),
    })


def _fit_logistic_torch(
    X_tr, y_tr, w_tr, *, l2: float, iters: int, lr: float
):  # pragma: no cover - GPU path
    import torch  # type: ignore

    dev = X_tr.device
    d = X_tr.shape[1]
    w = torch.zeros(d, dtype=torch.float32, device=dev)
    b = torch.zeros(1, dtype=torch.float32, device=dev)
    w_tot = w_tr.sum().clamp_min(1e-9)
    step = float(lr) / max(1.0, 1.0 + float(lr) * max(0.0, float(l2)))
    for _ in range(int(iters)):
        z = (X_tr @ w + b).clamp(-20.0, 20.0)
        p = torch.sigmoid(z)
        err = w_tr * (y_tr - p)
        gw = (X_tr.t() @ err) / w_tot - float(l2) * w
        gb = err.sum() / w_tot
        w = w + step * gw
        b = b + step * gb
    return w, b


def fit_learner_grid_gpu_or_cpu(
    trades: list[dict],
    *,
    holdout_frac: float = 0.20,
    l2_grid: tuple[float, ...] = DEFAULT_L2_GRID,
    half_life_grid: tuple[float, ...] = DEFAULT_HALF_LIFE_GRID,
    r_weight_grid: tuple[bool, ...] = DEFAULT_R_WEIGHT_GRID,
    iters: int = 300,
    lr: float = 0.5,
    min_train: int = 80,
) -> dict:
    """Quet luoi 48 cau hinh (L2 x half_life x r_weight) tren train/holdout theo thoi gian."""
    import learner as L
    import learner_refit as LR

    feats_keys = tuple(L.FEATURES)
    ordered = sorted(list(trades or []), key=lambda t: _finite(t.get("exit_ts")))
    rows = [(LR.vector(t.get("feats") or {}, str(t.get("direction") or "LONG")),
             1.0 if _finite(t.get("pnl")) > 0.0 else 0.0)
            for t in ordered]
    n = len(rows)
    cut = int(n * (1.0 - max(0.05, min(0.45, float(holdout_frac)))))
    train, test = rows[:cut], rows[cut:]
    train_rich, test_rich = ordered[:cut], ordered[cut:]

    if len(train) < int(min_train) or not test:
        return _sanitize_json_obj({
            "backend": "skipped_min_train",
            "n": n, "n_train": len(train), "n_test": len(test),
            "passed_gate": False,
            "neutral": True,
            "w": {k: 0.0 for k in feats_keys},
            "b": 0.0,
            "n_updates": 0,
            "metrics": {"reason": f"insufficient trades ({len(train)} < {min_train})"},
            "top_candidates": [],
        })

    base_tr = sum(y for _f, y in train) / max(1, len(train))
    base_b = LR.logit(base_tr)
    ll_base = LR.logloss(test, {}, base_b)
    ref_train = max((_finite(it.get("exit_ts")) for it in train_rich), default=0.0)
    use_cuda = detect_compute_backend()["backend"] == "torch_cuda"

    candidates: list[dict] = []
    best_model = None

    if use_cuda:  # pragma: no cover - GPU path
        import torch  # type: ignore

        dev = torch.device("cuda")
        X_tr = torch.tensor([[f.get(k, 0.0) for k in feats_keys] for f, _y in train],
                            dtype=torch.float32, device=dev)
        y_tr = torch.tensor([y for _f, y in train], dtype=torch.float32, device=dev)
        X_te = torch.tensor([[f.get(k, 0.0) for k in feats_keys] for f, _y in test],
                            dtype=torch.float32, device=dev)
        y_te = torch.tensor([y for _f, y in test], dtype=torch.float32, device=dev)

        for hl in half_life_grid:
            for rw in r_weight_grid:
                ws = LR.sample_weights(train_rich, half_life_days=float(hl),
                                       r_weight=bool(rw), ref_ts=ref_train)
                w_tr = torch.tensor(ws, dtype=torch.float32, device=dev)
                for l2_v in l2_grid:
                    wt, bt = _fit_logistic_torch(X_tr, y_tr, w_tr, l2=float(l2_v),
                                                 iters=iters, lr=lr)
                    z_te = (X_te @ wt + bt).clamp(-20.0, 20.0)
                    p_te = torch.sigmoid(z_te).clamp(1e-9, 1.0 - 1e-9)
                    ll_m = float((-(y_te * torch.log(p_te) + (1.0 - y_te) * torch.log(1.0 - p_te))).mean().item())
                    w_dict = {k: round(float(v), 6) for k, v in zip(feats_keys, wt.tolist())}
                    b_val = round(float(bt.item()), 6)
                    edges = [LR.edge_of(f, w_dict, b_val) for f, _y in test]
                    blk_r = [_finite(it.get("r_mult")) for e, it in zip(edges, test_rich) if e < LR.LEARN_MIN_EDGE]
                    alw_r = [_finite(it.get("r_mult")) for e, it in zip(edges, test_rich) if e >= LR.LEARN_MIN_EDGE]
                    cand = {
                        "l2": float(l2_v), "half_life_days": float(hl), "r_weight": bool(rw),
                        "logloss_model": round(ll_m, 4), "logloss_base": round(ll_base, 4),
                        "delta_logloss": round(ll_base - ll_m, 4),
                        "n_blocked_test": len(blk_r), "n_allowed_test": len(alw_r),
                        "blocked_avg_r": round(sum(blk_r) / len(blk_r), 4) if blk_r else None,
                        "allowed_avg_r": round(sum(alw_r) / len(alw_r), 4) if alw_r else None,
                    }
                    candidates.append(cand)
                    if best_model is None or ll_m < best_model["ll"]:
                        best_model = {"ll": ll_m, "w": w_dict, "b": b_val, "cand": cand}
        backend_tag = "torch_cuda"
    else:
        for hl in half_life_grid:
            for rw in r_weight_grid:
                ws = None
                if float(hl) > 0.0 or rw:
                    ws = LR.sample_weights(train_rich, half_life_days=float(hl),
                                           r_weight=bool(rw), ref_ts=ref_train)
                for l2_v in l2_grid:
                    m = LR.fit(train, l2=float(l2_v), iters=iters, lr=lr, weights=ws)
                    ll_m = LR.logloss(test, m["w"], m["b"])
                    w_dict = {k: round(float(m["w"][k]), 6) for k in feats_keys}
                    b_val = round(float(m["b"]), 6)
                    edges = [LR.edge_of(f, w_dict, b_val) for f, _y in test]
                    blk_r = [_finite(it.get("r_mult")) for e, it in zip(edges, test_rich) if e < LR.LEARN_MIN_EDGE]
                    alw_r = [_finite(it.get("r_mult")) for e, it in zip(edges, test_rich) if e >= LR.LEARN_MIN_EDGE]
                    cand = {
                        "l2": float(l2_v), "half_life_days": float(hl), "r_weight": bool(rw),
                        "logloss_model": round(ll_m, 4), "logloss_base": round(ll_base, 4),
                        "delta_logloss": round(ll_base - ll_m, 4),
                        "n_blocked_test": len(blk_r), "n_allowed_test": len(alw_r),
                        "blocked_avg_r": round(sum(blk_r) / len(blk_r), 4) if blk_r else None,
                        "allowed_avg_r": round(sum(alw_r) / len(alw_r), 4) if alw_r else None,
                    }
                    candidates.append(cand)
                    if best_model is None or ll_m < best_model["ll"]:
                        best_model = {"ll": ll_m, "w": w_dict, "b": b_val, "cand": cand}
        backend_tag = "cpu_fallback"

    candidates.sort(key=lambda c: (c["logloss_model"], -c["l2"]))
    best = best_model["cand"]
    blk_avg = best["blocked_avg_r"]
    alw_avg = best["allowed_avg_r"]
    beats_base = best["logloss_model"] < best["logloss_base"]
    filter_helps = (blk_avg is None or alw_avg is None or alw_avg >= blk_avg)
    passed = bool(beats_base and filter_helps)

    if passed:
        w_out = best_model["w"]
        b_out = best_model["b"]
        neutral = False
        cal = calibrate_min_edge_causal(
            train_rich,
            test_rich,
            l2=float(best["l2"]),
            half_life_days=float(best["half_life_days"]),
            r_weight=bool(best["r_weight"]),
            iters=iters,
            lr=lr,
            eval_w=w_out,
            eval_b=b_out,
        )
    else:
        w_out = {k: 0.0 for k in feats_keys}
        b_out = round(float(base_b), 6)
        neutral = True
        cal = {
            "min_edge": round(float(LR.LEARN_MIN_EDGE), 4),
            "edge_calibrated": False,
            "candidate_min_edge": None,
            "n_sub_train": 0,
            "n_val": 0,
            "n_test": len(test_rich),
            "val_metrics": None,
            "holdout_metrics": None,
            "reason": "neutral model fallback",
        }

    return _sanitize_json_obj({
        "backend": backend_tag,
        "n": n, "n_train": len(train), "n_test": len(test),
        "n_configs": len(candidates),
        "passed_gate": passed,
        "neutral": neutral,
        "w": w_out,
        "b": b_out,
        "n_updates": len(train),
        "min_edge": cal["min_edge"],
        "edge_calibrated": cal["edge_calibrated"],
        "edge_calibration": cal,
        "metrics": best,
        "top_candidates": candidates[:5],
    })


def calibrate_min_edge_causal(
    trades: list[dict],
    test_trades: list[dict] | None = None,
    *,
    holdout_frac: float = 0.20,
    val_frac: float = 0.25,
    l2: float = 0.5,
    half_life_days: float = 0.0,
    r_weight: bool = False,
    iters: int = 300,
    lr: float = 0.5,
    candidates: tuple[float, ...] = DEFAULT_EDGE_THRESHOLD_GRID,
    eval_w: dict[str, float] | None = None,
    eval_b: float | None = None,
    min_sub_train: int = 40,
    min_val: int = 12,
    min_blocked_val: int = 5,
    min_blocked_test: int = 10,
) -> dict:
    """Hieu chinh nguong `min_edge` nhan qua: 75% sub-train / 25% val, kiem dinh 20% holdout.

    Khong bao gio cham holdout luc fit sub-train hay quet nguong tren val. Neu holdout khong
    dat du (`n_blocked_test >= 10`, `blocked_avg_r < 0.0`, `allowed_avg_r > 0.0`,
    `allowed_avg_r > blocked_avg_r`), quay ve `min_edge = -0.30` (`edge_calibrated = False`).
    """
    import learner_refit as LR

    fallback_edge = round(float(LR.LEARN_MIN_EDGE), 4)
    if test_trades is None:
        ordered = sorted(list(trades or []), key=lambda t: _finite(t.get("exit_ts")))
        cut = int(len(ordered) * (1.0 - max(0.05, min(0.45, float(holdout_frac)))))
        train_rich, holdout_rich = ordered[:cut], ordered[cut:]
    else:
        train_rich = sorted(list(trades or []), key=lambda t: _finite(t.get("exit_ts")))
        holdout_rich = sorted(list(test_trades or []), key=lambda t: _finite(t.get("exit_ts")))

    v_frac = max(0.10, min(0.40, float(val_frac)))
    sub_cut = int(len(train_rich) * (1.0 - v_frac))
    sub_train_rich = train_rich[:sub_cut]
    val_rich = train_rich[sub_cut:]

    def _fallback(reason: str, *, cand_thr: float | None = None,
                  val_metrics: dict | None = None, holdout_metrics: dict | None = None) -> dict:
        return _sanitize_json_obj({
            "min_edge": fallback_edge,
            "edge_calibrated": False,
            "candidate_min_edge": cand_thr,
            "n_sub_train": len(sub_train_rich),
            "n_val": len(val_rich),
            "n_test": len(holdout_rich),
            "val_metrics": val_metrics,
            "holdout_metrics": holdout_metrics,
            "reason": reason,
        })

    if len(sub_train_rich) < int(min_sub_train) or len(val_rich) < int(min_val) or len(holdout_rich) < int(min_blocked_test):
        return _fallback(
            f"insufficient samples (sub_train={len(sub_train_rich)}, val={len(val_rich)}, test={len(holdout_rich)})"
        )

    sub_rows = [
        (LR.vector(it.get("feats") or {}, str(it.get("direction") or "LONG")),
         1.0 if _finite(it.get("pnl")) > 0.0 else 0.0)
        for it in sub_train_rich
    ]
    ws_sub = None
    if float(half_life_days) > 0.0 or bool(r_weight):
        ref_sub = max((_finite(it.get("exit_ts")) for it in sub_train_rich), default=0.0)
        ws_sub = LR.sample_weights(
            sub_train_rich,
            half_life_days=float(half_life_days),
            r_weight=bool(r_weight),
            ref_ts=ref_sub,
        )
    m_sub = LR.fit(sub_rows, l2=float(l2), iters=int(iters), lr=float(lr), weights=ws_sub)
    w_sub, b_sub = m_sub["w"], float(m_sub["b"])

    val_edges = [
        LR.edge_of(LR.vector(it.get("feats") or {}, str(it.get("direction") or "LONG")), w_sub, b_sub)
        for it in val_rich
    ]
    val_rs = [_finite(it.get("r_mult")) for it in val_rich]
    min_blk_v = max(1, min(int(min_blocked_val), max(1, len(val_rich) // 4)))
    min_alw_v = max(5, len(val_rich) // 5)

    best_val = None
    for raw_thr in candidates:
        thr = float(raw_thr)
        blk_v = [r for e, r in zip(val_edges, val_rs) if e < thr]
        alw_v = [r for e, r in zip(val_edges, val_rs) if e >= thr]
        if len(blk_v) < min_blk_v or len(alw_v) < min_alw_v:
            continue
        blk_avg_v = sum(blk_v) / len(blk_v)
        alw_avg_v = sum(alw_v) / len(alw_v)
        if alw_avg_v <= blk_avg_v:
            continue
        both_signs = bool(blk_avg_v < 0.0 and alw_avg_v > 0.0)
        alw_sum_v = sum(alw_v)
        score_key = (
            1 if both_signs else 0,
            round(alw_sum_v, 6),
            round(alw_avg_v - blk_avg_v, 6),
            -abs(thr - fallback_edge),
        )
        if best_val is None or score_key > best_val["score_key"]:
            best_val = {
                "score_key": score_key,
                "thr": round(thr, 4),
                "metrics": {
                    "n_blocked_val": len(blk_v),
                    "n_allowed_val": len(alw_v),
                    "blocked_avg_r": round(blk_avg_v, 4),
                    "allowed_avg_r": round(alw_avg_v, 4),
                    "allowed_sum_r": round(alw_sum_v, 4),
                },
            }

    if best_val is None:
        return _fallback("no separating cutoff found on validation slice")

    cand_thr = float(best_val["thr"])
    w_eval = eval_w if eval_w is not None else w_sub
    b_eval = float(eval_b) if eval_b is not None else b_sub

    test_edges = [
        LR.edge_of(LR.vector(it.get("feats") or {}, str(it.get("direction") or "LONG")), w_eval, b_eval)
        for it in holdout_rich
    ]
    test_rs = [_finite(it.get("r_mult")) for it in holdout_rich]
    blk_t = [r for e, r in zip(test_edges, test_rs) if e < cand_thr]
    alw_t = [r for e, r in zip(test_edges, test_rs) if e >= cand_thr]
    blk_avg_t = round(sum(blk_t) / len(blk_t), 4) if blk_t else None
    alw_avg_t = round(sum(alw_t) / len(alw_t), 4) if alw_t else None
    holdout_metrics = {
        "n_blocked_test": len(blk_t),
        "n_allowed_test": len(alw_t),
        "blocked_avg_r": blk_avg_t,
        "allowed_avg_r": alw_avg_t,
    }

    passed_holdout = bool(
        len(blk_t) >= int(min_blocked_test)
        and len(alw_t) >= 1
        and blk_avg_t is not None and blk_avg_t < 0.0
        and alw_avg_t is not None and alw_avg_t > 0.0
        and alw_avg_t > blk_avg_t
    )
    if not passed_holdout:
        return _fallback(
            "holdout verification failed",
            cand_thr=cand_thr,
            val_metrics=best_val["metrics"],
            holdout_metrics=holdout_metrics,
        )

    return _sanitize_json_obj({
        "min_edge": cand_thr,
        "edge_calibrated": True,
        "candidate_min_edge": cand_thr,
        "n_sub_train": len(sub_train_rich),
        "n_val": len(val_rich),
        "n_test": len(holdout_rich),
        "val_metrics": best_val["metrics"],
        "holdout_metrics": holdout_metrics,
        "reason": "ok",
    })


def _filter_sigs(sigs: list[dict], *, mode: str, min_alpha: float, min_score100: float) -> list[dict]:
    """Filter precomputed causal signals without re-running sliding-window indicators."""
    check_alpha = str(mode or "baseline").lower() not in ("fakey", "channel_bounce")
    a_thr = float(min_alpha)
    sc_thr = float(min_score100)
    out = []
    for s in sigs:
        if check_alpha and abs(float(s.get("alpha") or 0.0)) < a_thr:
            continue
        if sc_thr > 0.0 and float(s.get("score100") or 0.0) < sc_thr:
            continue
        out.append(s)
    return out


def _compute_symbol_signals(task: tuple) -> tuple[str, str, list[dict]]:
    sym, df, mode, base_alpha, warmup = task
    import backtest as BT
    sigs = BT.build_signals(df, min_alpha=float(base_alpha), min_score100=0.0,
                            warmup=int(warmup), mode=str(mode))
    for s in sigs:
        s["symbol"] = sym
    return str(sym), str(mode), sigs


def _resolve_variants(variants: dict | tuple[str, ...] | list[str] | None) -> dict[str, dict]:
    import backtest as BT

    if variants is None:
        return dict(BT.VARIANTS)
    if isinstance(variants, dict):
        return dict(variants)
    names = [str(v).strip() for v in variants if str(v).strip()]
    if not names:
        return dict(BT.VARIANTS)
    unknown = [n for n in names if n not in BT.VARIANTS]
    if unknown:
        raise ValueError(f"unknown variant(s): {', '.join(unknown)}")
    return {n: dict(BT.VARIANTS[n]) for n in names}


def walk_forward_sweep(
    frames: dict,
    *,
    train_frac: float = DEFAULT_TRAIN_FRAC,
    modes: tuple[str, ...] = DEFAULT_SWEEP_MODES,
    alpha_grid: tuple[float, ...] = DEFAULT_SWEEP_ALPHAS,
    score_grid: tuple[float, ...] = DEFAULT_SWEEP_SCORES,
    variants: dict | tuple[str, ...] | list[str] | None = None,
    balance: float = 1000.0,
    risk_pct: float = 0.005,
    top_k: int = 5,
    bootstrap_paths: int = 20000,
    min_oos_trades: int = DEFAULT_MIN_OOS_TRADES,
    min_pf_r: float = DEFAULT_MIN_PF_R,
    min_pf_pnl: float = DEFAULT_MIN_PF_PNL,
    min_breakeven_bps: float = DEFAULT_MIN_BREAKEVEN_BPS,
    min_positive_windows: int = DEFAULT_MIN_POSITIVE_WINDOWS,
    n_windows: int = DEFAULT_N_WINDOWS,
    warmup: int = 210,
    workers: int | None = None,
) -> dict:
    """Walk-forward sweep (train 70% -> OOS 30%, khong nhin tuong lai) tren OHLCV frames.

    Toi uu: tinh `build_signals` nhan qua 1 lan cho moi `(symbol, mode)` voi `min_alpha=min(grid)`,
    `min_score100=0`, sau do tach `i + 1 < cut` (train) vs `i >= cut` (OOS) va loc trong RAM
    (nhanh ~18-70x, khong doi ngu nghia va khong lookahead).
    """
    from concurrent.futures import ProcessPoolExecutor
    import backtest as BT
    import stress_harness as SH

    vars_map = _resolve_variants(variants)
    frac = max(0.4, min(0.85, float(train_frac)))

    valid_frames: dict = {}
    cuts: dict[str, int] = {}
    train_frames: dict = {}
    oos_frames: dict = {}
    for sym, df in (frames or {}).items():
        if df is None or len(df) < warmup + 40:
            continue
        cut = int(len(df) * frac)
        tr_df = df.iloc[:cut].reset_index(drop=True)
        te_df = df.iloc[cut:].reset_index(drop=True)
        if len(tr_df) > warmup + 5 and len(te_df) >= 20:
            valid_frames[sym] = df.reset_index(drop=True)
            cuts[sym] = cut
            train_frames[sym] = tr_df
            oos_frames[sym] = te_df

    if not valid_frames:
        return _sanitize_json_obj({
            "train_frac": frac, "n_symbols": 0, "n_evaluated": 0,
            "top_oos": [], "passing_live_ready": [],
        })

    base_alpha = min(float(a) for a in alpha_grid) if alpha_grid else 0.0
    tasks = [
        (sym, df, str(mode), base_alpha, int(warmup))
        for sym, df in valid_frames.items()
        for mode in modes
    ]
    n_workers = max(1, min(int(workers if workers is not None else min(4, os.cpu_count() or 1)), 4, len(tasks)))
    # Use ProcessPoolExecutor only when workload warrants fork/spawn overhead
    total_bars = sum(len(df) for df in valid_frames.values())
    use_pool = n_workers > 1 and total_bars >= 4000 and len(tasks) >= 4
    sig_raw: dict[tuple[str, str], list[dict]] = {}
    if use_pool:
        try:
            with ProcessPoolExecutor(max_workers=n_workers) as ex:
                for sym, mode, sigs in ex.map(_compute_symbol_signals, tasks):
                    sig_raw[(sym, mode)] = sigs
        except Exception:  # noqa: BLE001  (fallback sequential if spawn fails in embedded host)
            for t in tasks:
                sym, mode, sigs = _compute_symbol_signals(t)
                sig_raw[(sym, mode)] = sigs
    else:
        for t in tasks:
            sym, mode, sigs = _compute_symbol_signals(t)
            sig_raw[(sym, mode)] = sigs

    # Partition strictly causally: train enters only inside [0, cut-1], OOS inside [cut, n-1]
    train_sigs_by_mode: dict[str, dict[str, list[dict]]] = {str(m): {} for m in modes}
    oos_sigs_by_mode: dict[str, dict[str, list[dict]]] = {str(m): {} for m in modes}
    for sym, cut in cuts.items():
        for mode in modes:
            ms = str(mode)
            all_s = sig_raw.get((sym, ms)) or []
            train_sigs_by_mode[ms][sym] = [s for s in all_s if int(s["i"]) + 1 < cut]
            shifted = []
            for s in all_s:
                if int(s["i"]) >= cut:
                    sc = dict(s)
                    sc["i"] = int(s["i"]) - cut
                    shifted.append(sc)
            oos_sigs_by_mode[ms][sym] = shifted

    train_ranked: list[dict] = []
    for mode in modes:
        ms = str(mode)
        for alpha in alpha_grid:
            for score in score_grid:
                smap = {
                    sym: _filter_sigs(train_sigs_by_mode[ms][sym], mode=ms,
                                      min_alpha=float(alpha), min_score100=float(score))
                    for sym in train_frames
                }
                for vname, vcfg in vars_map.items():
                    trades: list[dict] = []
                    eq = [float(balance)]
                    bal = float(balance)
                    for sym, df in train_frames.items():
                        res = BT.simulate(df, smap[sym], vcfg,
                                          balance0=bal, risk_pct=risk_pct)
                        trades.extend(res["trades"])
                        bal = max(0.0, bal + sum(t["pnl"] for t in res["trades"]))
                        eq.extend(res["equity"][1:])
                    st = BT.stats(trades, eq, balance)
                    train_ranked.append({
                        "mode": ms, "min_alpha": float(alpha),
                        "min_score100": float(score), "variant": str(vname),
                        "variant_cfg": dict(vcfg),
                        "train_stats": {
                            "n": int(st.get("n") or 0),
                            "wr": _finite(st.get("wr")),
                            "net_pf": _finite(st.get("net_pf")),
                            "exp_r": _finite(st.get("exp_r")),
                            "max_dd_pct": _finite(st.get("max_dd_pct")),
                            "breakeven_fee_bps": (
                                None if st.get("breakeven_fee_bps") is None
                                else round(_finite(st.get("breakeven_fee_bps")), 3)
                            ),
                        },
                    })

    train_ranked.sort(
        key=lambda r: (
            r["train_stats"]["n"] >= 10,
            r["train_stats"]["net_pf"],
            r["train_stats"]["exp_r"],
        ),
        reverse=True,
    )

    top_oos: list[dict] = []
    passing: list[dict] = []
    for cand in train_ranked[: max(1, int(top_k))]:
        ms = cand["mode"]
        smap = {
            sym: _filter_sigs(oos_sigs_by_mode[ms][sym], mode=ms,
                              min_alpha=cand["min_alpha"], min_score100=cand["min_score100"])
            for sym in oos_frames
        }
        trades_oos: list[dict] = []
        trades_oos_tagged: list[tuple[int, dict]] = []
        eq_oos = [float(balance)]
        bal_oos = float(balance)
        for sym, df in oos_frames.items():
            res = BT.simulate(df, smap[sym], cand["variant_cfg"],
                              balance0=bal_oos, risk_pct=risk_pct)
            for tr in res["trades"]:
                exit_bar = min(len(df) - 1, max(0, int(tr.get("i", 0)) + int(tr.get("bars", 0))))
                exit_ts = int(df["ts"].iloc[exit_bar]) if "ts" in df.columns else exit_bar
                trades_oos_tagged.append((exit_ts, tr))
            trades_oos.extend(res["trades"])
            bal_oos = max(0.0, bal_oos + sum(t["pnl"] for t in res["trades"]))
            eq_oos.extend(res["equity"][1:])
        trades_oos_chrono = [tr for _ts, tr in sorted(trades_oos_tagged, key=lambda x: x[0])]
        st_oos = BT.stats(trades_oos, eq_oos, balance)
        rs_oos = [_finite(t.get("r")) for t in trades_oos]
        gp_r = sum(r for r in rs_oos if r > 0)
        gl_r = abs(sum(r for r in rs_oos if r < 0))
        pf_r_oos = round(gp_r / gl_r, 3) if gl_r > 0 else (99.0 if gp_r > 0 else 0.0)
        be_bps = (None if st_oos.get("breakeven_fee_bps") is None
                  else round(_finite(st_oos.get("breakeven_fee_bps")), 3))
        mc = gpu_or_cpu_bootstrap_stress(rs_oos, n_paths=bootstrap_paths, n_trades=max(20, len(rs_oos)))
        wc = SH.window_consistency(trades_oos_chrono, n_windows=int(n_windows))
        win_ok = (
            int(wc.get("n_windows") or 0) >= int(n_windows)
            and int(wc.get("positive_windows") or 0) >= int(min_positive_windows)
        )
        ok_gate = bool(
            int(st_oos.get("n") or 0) >= int(min_oos_trades)
            and pf_r_oos >= float(min_pf_r)
            and _finite(st_oos.get("net_pf")) >= float(min_pf_pnl)
            and (be_bps is not None and be_bps >= float(min_breakeven_bps))
            and win_ok
        )
        rec = {
            "mode": ms,
            "min_alpha": cand["min_alpha"],
            "min_score100": cand["min_score100"],
            "variant": cand["variant"],
            "train_stats": cand["train_stats"],
            "oos_stats": {
                "n": int(st_oos.get("n") or 0),
                "wr": _finite(st_oos.get("wr")),
                "pf_r": pf_r_oos,
                "pf_pnl": _finite(st_oos.get("net_pf")),
                "exp_r": _finite(st_oos.get("exp_r")),
                "max_dd_pct": _finite(st_oos.get("max_dd_pct")),
                "breakeven_fee_bps": be_bps,
            },
            "window_consistency": wc,
            "stress": mc,
            "passes_live_ready_gate": ok_gate,
        }
        top_oos.append(rec)
        if ok_gate:
            passing.append(rec)

    return _sanitize_json_obj({
        "train_frac": frac,
        "n_symbols": len(valid_frames),
        "n_evaluated": len(train_ranked),
        "top_oos": top_oos,
        "passing_live_ready": passing,
    })


def validate_import_result(result_path: str | Path) -> dict:
    """Doc va kiem tra nghiem ngat file `colab_result.json` (allow_nan=False, schema, OOS gates)."""
    p = Path(result_path)
    if not p.is_file():
        return {"ok": False, "errors": [f"file not found: {p}"], "data": None}
    raw = p.read_text(encoding="utf-8", errors="replace")
    def _reject_nan(val: str) -> Any:
        raise ValueError(f"non-finite JSON constant: {val}")
    try:
        data = json.loads(raw, parse_constant=_reject_nan)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"invalid JSON: {exc}"], "data": None}

    errors: list[str] = []
    if not isinstance(data, dict):
        return {"ok": False, "errors": ["root must be JSON object"], "data": None}
    if data.get("schema_ver") != SCHEMA_RESULT:
        errors.append(f"bad schema_ver: {data.get('schema_ver')} != {SCHEMA_RESULT}")
    secret_hits = scan_text_for_secrets(raw)
    if secret_hits:
        errors.append(f"secret pattern detected in result: {', '.join(secret_hits)}")

    learners = data.get("learners") or {}
    valid_learners: list[str] = []
    if isinstance(learners, dict):
        import learner as L
        feats = set(L.FEATURES)
        for name, lrec in learners.items():
            if not isinstance(lrec, dict):
                errors.append(f"learner.{name} must be object")
                continue
            w = lrec.get("w")
            if not isinstance(w, dict) or not feats.issubset(set(w.keys())):
                errors.append(f"learner.{name}.w missing required features")
                continue
            if lrec.get("passed_gate"):
                valid_learners.append(str(name))

    sweep = data.get("walk_forward_sweep") or {}
    passing_sweeps = list(sweep.get("passing_live_ready") or []) if isinstance(sweep, dict) else []
    return {
        "ok": not errors,
        "errors": errors,
        "valid_learners": valid_learners,
        "passing_sweeps": passing_sweeps,
        "data": data,
    }


def apply_validated_learner(
    result: dict,
    target_dir: str | Path,
    *,
    learner_key: str = "testnet",
    allow_live: bool = False,
) -> dict:
    """Ap trong so learner da vuot gate vao TESTNET (tu choi LIVE neu khong co co rieng)."""
    tdir = Path(target_dir).resolve()
    if tdir.name.lower() == "atb-live" and not allow_live:
        return {"applied": False, "reason": "refused: never auto-write atb-live learner"}
    if not result.get("ok"):
        return {"applied": False, "reason": "result failed validation"}
    lrec = ((result.get("data") or {}).get("learners") or {}).get(learner_key)
    if not isinstance(lrec, dict) or not lrec.get("passed_gate"):
        return {"applied": False, "reason": f"learner '{learner_key}' did not pass OOS gate"}

    import learner as L
    import learner_refit as LR

    lp = tdir / "logs" / "learner.json"
    lp.parent.mkdir(parents=True, exist_ok=True)
    backup = LR.backup_learner(lp) if lp.exists() else None
    w_clean = {k: round(_finite((lrec.get("w") or {}).get(k, 0.0)), 6) for k in L.FEATURES}
    b_clean = round(_finite(lrec.get("b", 0.0)), 6)
    edge_cal = bool(lrec.get("edge_calibrated", False))
    min_edge_val = (
        round(_finite(lrec.get("min_edge"), LR.LEARN_MIN_EDGE), 4)
        if edge_cal else round(float(LR.LEARN_MIN_EDGE), 4)
    )
    payload = {
        "w": w_clean,
        "b": b_clean,
        "n": int(lrec.get("n_updates") or 0),
        "ts": time.time(),
        "refit": {
            "source": "colab_quant_pack",
            "neutral": False,
            "min_edge": min_edge_val,
            "edge_calibrated": edge_cal,
            "w_norm": LR.w_norm(w_clean),
            "n_at_refit": int(lrec.get("n_updates") or 0),
            "metrics": lrec.get("metrics") or {},
            "edge_calibration": lrec.get("edge_calibration"),
            "ts": time.time(),
        },
    }
    tmp = lp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(_sanitize_json_obj(payload), ensure_ascii=False, indent=1, allow_nan=False),
                   encoding="utf-8")
    os.replace(tmp, lp)
    return {"applied": True, "path": str(lp), "backup": backup}


def check_api_ban_clear(root_dir: Path | None = None, *, now: float | None = None) -> tuple[bool, str]:
    """Fail-closed B-044 check: reject public fetches while either instance has an active IP ban."""
    now_t = float(time.time() if now is None else now)
    dirs = [Path(root_dir)] if root_dir is not None else [ROOT, LIVE_DIR]
    for d in dirs:
        bp = d / "logs" / "api_ban.json"
        if not bp.is_file():
            continue
        try:
            js = json.loads(bp.read_text(encoding="utf-8", errors="replace"))
            until = _finite(js.get("until"), 0.0)
            if until > now_t:
                return False, f"active IP ban in {bp} until {js.get('readable') or int(until)}"
        except Exception as exc:  # noqa: BLE001
            return False, f"unreadable api_ban.json ({bp}): {exc}"
    return True, "ok"


def fetch_public_klines(
    symbol: str,
    interval: str = "1h",
    days: int = 120,
    *,
    timeout: float = 20.0,
    sleep_sec: float = 0.15,
    opener=None,
    root_dir: Path | None = None,
    now_ms: int | None = None,
):
    """Fetch closed Binance USDT-M public klines (0 API keys, respects B-044 api_ban)."""
    import urllib.request
    import pandas as pd

    ok_ban, why_ban = check_api_ban_clear(root_dir=root_dir,
                                          now=(now_ms / 1000.0 if now_ms is not None else None))
    if not ok_ban:
        raise RuntimeError(f"api_ban active: {why_ban}")
    sym = str(symbol).replace("/USDT:USDT", "USDT").replace("/", "").upper()
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    since_ms = cur_ms - int(days) * 86400 * 1000
    rows: list = []
    open_fn = opener or urllib.request.urlopen
    while since_ms < cur_ms:
        url = (
            f"https://fapi.binance.com/fapi/v1/klines"
            f"?symbol={sym}&interval={interval}&startTime={since_ms}&limit=1500"
        )
        with open_fn(url, timeout=timeout) as resp:
            batch = json.loads(resp.read().decode("utf-8"))
        if not batch:
            break
        rows.extend(batch)
        next_ms = int(batch[-1][0]) + 1
        if next_ms <= since_ms or len(batch) < 1500:
            break
        since_ms = next_ms
        if sleep_sec > 0:
            time.sleep(float(sleep_sec))
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    # drop_forming=True: exclude incomplete candle whose closeTime >= cur_ms
    closed = [r for r in rows if int(r[6]) < cur_ms]
    df = pd.DataFrame([
        {
            "ts": int(r[0]),
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
        }
        for r in closed
    ])
    if df.empty:
        return df
    return df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)


def run_end_to_end_sweep(
    *,
    symbols: tuple[str, ...] = DEFAULT_SWEEP_SYMBOLS,
    timeframe: str = "1h",
    days: int = 120,
    out_result: str | Path = ROOT / "logs" / "colab_result.json",
    top_k: int = 8,
    bootstrap_paths: int = 20000,
    modes: tuple[str, ...] = DEFAULT_SWEEP_MODES,
    variants: dict | tuple[str, ...] | list[str] | None = None,
    alpha_grid: tuple[float, ...] = DEFAULT_SWEEP_ALPHAS,
    score_grid: tuple[float, ...] = DEFAULT_SWEEP_SCORES,
    workers: int | None = 4,
    frames_override: dict | None = None,
    root_dir: Path | None = None,
    learner_targets: tuple[str, ...] = ("testnet", "live"),
) -> dict:
    """Run public-kline Walk-Forward sweep + learner grid and write atomic colab_result.json."""
    frames: dict = {}
    if frames_override is not None:
        frames = dict(frames_override)
    else:
        for sym in symbols:
            df = fetch_public_klines(sym, interval=timeframe, days=days, root_dir=root_dir)
            if len(df) > 300:
                frames[sym] = df
    if not frames:
        raise RuntimeError("no OHLCV frames available for sweep")

    sweep_res = walk_forward_sweep(
        frames,
        train_frac=DEFAULT_TRAIN_FRAC,
        modes=modes,
        alpha_grid=alpha_grid,
        score_grid=score_grid,
        variants=variants,
        top_k=top_k,
        bootstrap_paths=bootstrap_paths,
        workers=workers,
    )
    learners_out: dict = {}
    for tgt in learner_targets:
        tdir = Path(root_dir) if (root_dir and tgt == "testnet") else _target_dir(tgt)
        trades = extract_sanitized_trades(tdir / "logs" / "journal.jsonl")
        learners_out[tgt] = fit_learner_grid_gpu_or_cpu(trades)

    payload = _sanitize_json_obj({
        "schema_ver": SCHEMA_RESULT,
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "backend": detect_compute_backend(),
        "timeframe": str(timeframe),
        "days": int(days),
        "symbols": list(frames.keys()),
        "candle_counts": {k: int(len(v)) for k, v in frames.items()},
        "walk_forward_sweep": sweep_res,
        "learners": learners_out,
    })
    out_p = Path(out_result)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    _assert_no_secrets(str(out_p), raw)
    tmp_p = out_p.with_suffix(out_p.suffix + ".tmp")
    try:
        tmp_p.write_text(raw, encoding="utf-8")
        os.replace(tmp_p, out_p)
    finally:
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except OSError:
                pass
    return {
        "out_result": str(out_p),
        "bytes": out_p.stat().st_size,
        "timeframe": str(timeframe),
        "days": int(days),
        "n_symbols": len(frames),
        "n_evaluated": sweep_res["n_evaluated"],
        "passing_live_ready": len(sweep_res["passing_live_ready"]),
        "learners_passed": [k for k, v in learners_out.items() if v.get("passed_gate")],
    }


def main(argv: list[str] | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Colab GPU quant bundle & OOS validator")
    ap.add_argument("--check", action="store_true", help="self-check backend + modules + secrets")
    ap.add_argument("--export", action="store_true", help="export logs/colab_bundle.zip")
    ap.add_argument("--run-learner-grid", action="store_true", help="run 48-config learner grid")
    ap.add_argument("--run-sweep", action="store_true", help="run public-kline Walk-Forward sweep + learner grid")
    ap.add_argument("--tf", default="1h", help="timeframe for --run-sweep (default: 1h)")
    ap.add_argument("--days", type=int, default=120, help="history days for --run-sweep (default: 120)")
    ap.add_argument("--symbols", default=",".join(DEFAULT_SWEEP_SYMBOLS), help="comma-separated symbols")
    ap.add_argument("--modes", default=",".join(DEFAULT_SWEEP_MODES), help="comma-separated signal modes")
    ap.add_argument("--variants", default="", help="comma-separated variant names (default: all)")
    ap.add_argument("--alphas", default=",".join(str(x) for x in DEFAULT_SWEEP_ALPHAS), help="comma-separated min_alpha grid")
    ap.add_argument("--scores", default=",".join(str(x) for x in DEFAULT_SWEEP_SCORES), help="comma-separated min_score100 grid")
    ap.add_argument("--workers", type=int, default=4, help="ProcessPoolExecutor worker count (default: 4)")
    ap.add_argument("--result-out", default=str(ROOT / "logs" / "colab_result.json"))
    ap.add_argument("--top-k", type=int, default=8)
    ap.add_argument("--import-result", default="", help="validate colab_result.json")
    ap.add_argument("--apply-learner", action="store_true", help="apply validated testnet learner")
    ap.add_argument("--target", choices=("testnet", "live", "both"), default="both")
    ap.add_argument("--csv-dir", default="", help="optional folder of CSV klines to include")
    ap.add_argument("--out", default=str(ROOT / "logs" / "colab_bundle.zip"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.check:
        be = detect_compute_backend()
        missing = [m for m in BUNDLE_MODULES if not (ROOT / m).is_file()]
        nb = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb"
        rep = {
            "ok": not missing and nb.is_file(),
            "backend": be,
            "missing_modules": missing,
            "notebook_exists": nb.is_file(),
            "notebook_path": str(nb),
        }
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"colab_quant_pack check: ok={rep['ok']} backend={be['backend']} "
              f"missing={missing} notebook={rep['notebook_exists']}")
        return 0 if rep["ok"] else 1

    if args.export:
        rep = export_bundle(args.out, target=args.target,
                            csv_dir=(args.csv_dir or None))
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] exported {rep['zip_path']} ({rep['bytes']} bytes, {rep['n_files']} files, "
              f"code={rep['code_sha256']}, trades={rep['trade_counts']})")
        return 0

    if args.run_learner_grid:
        targets = ["testnet", "live"] if args.target == "both" else [args.target]
        out = {}
        for tgt in targets:
            trades = extract_sanitized_trades(_target_dir(tgt) / "logs" / "journal.jsonl")
            out[tgt] = fit_learner_grid_gpu_or_cpu(trades)
        if args.json:
            print(json.dumps(_sanitize_json_obj(out), ensure_ascii=False, indent=2, allow_nan=False))
        else:
            for tgt, res in out.items():
                m = res.get("metrics") or {}
                print(f"[{tgt.upper()}] backend={res['backend']} n={res['n']} "
                      f"(train={res['n_train']}/test={res['n_test']}) "
                      f"passed_gate={res['passed_gate']} neutral={res['neutral']} "
                      f"min_edge={res.get('min_edge')} cal={res.get('edge_calibrated')} "
                      f"best=(l2={m.get('l2')}, hl={m.get('half_life_days')}, rw={m.get('r_weight')}) "
                      f"logloss={m.get('logloss_model')}/{m.get('logloss_base')}")
        return 0

    if args.run_sweep:
        syms = tuple(s.strip() for s in str(args.symbols).split(",") if s.strip())
        modes = tuple(s.strip() for s in str(args.modes).split(",") if s.strip()) or DEFAULT_SWEEP_MODES
        variants = tuple(s.strip() for s in str(args.variants).split(",") if s.strip()) or None
        alphas = tuple(float(s.strip()) for s in str(args.alphas).split(",") if s.strip()) or DEFAULT_SWEEP_ALPHAS
        scores = tuple(float(s.strip()) for s in str(args.scores).split(",") if s.strip()) or DEFAULT_SWEEP_SCORES
        rep = run_end_to_end_sweep(
            symbols=syms,
            timeframe=str(args.tf),
            days=int(args.days),
            out_result=args.result_out,
            top_k=int(args.top_k),
            modes=modes,
            variants=variants,
            alpha_grid=alphas,
            score_grid=scores,
            workers=int(args.workers),
        )
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] sweep {rep['timeframe']} {rep['days']}d -> {rep['out_result']} "
              f"({rep['n_symbols']} symbols, {rep['n_evaluated']} configs, "
              f"passing={rep['passing_live_ready']}, learners={rep['learners_passed']})")
        return 0

    if args.import_result:
        v = validate_import_result(args.import_result)
        applied = None
        if args.apply_learner and v.get("ok"):
            applied = apply_validated_learner(v, ROOT, learner_key="testnet", allow_live=False)
        out = {
            "ok": v["ok"],
            "errors": v["errors"],
            "valid_learners": v.get("valid_learners", []),
            "passing_sweeps": v.get("passing_sweeps", []),
            "applied": applied,
        }
        print(json.dumps(_sanitize_json_obj(out), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"import_result: ok={out['ok']} learners={out['valid_learners']} "
              f"passing_sweeps={len(out['passing_sweeps'])} errors={out['errors']} "
              f"applied={applied}")
        return 0 if v["ok"] else 1

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
