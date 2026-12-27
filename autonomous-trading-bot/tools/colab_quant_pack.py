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
import code
import contextlib
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    "entry_model.py",
    "journal.py",
    "monitor_report.py",
    "tools/atr_quality_probe.py",
    "tools/learner_refit.py",
    "tools/scorecard_train.py",
    "tools/stress_harness.py",
    "tools/colab_quant_pack.py",
)

BUNDLE_DATA_FILES = (
    "scorecard/entry_scorecard.json",
)

VISION_BASE_URL = "https://data.binance.vision/data/futures/um"
VISION_MAX_ENTRY_BYTES = 15_000_000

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
    for rel in BUNDLE_MODULES + BUNDLE_DATA_FILES:
        src = base / rel
        if not src.is_file():
            continue
        raw = src.read_bytes()
        _assert_no_secrets(rel, raw.decode("utf-8", errors="replace"))
        entries.append((rel, raw))
        h = _sha256_bytes(raw)
        file_hashes[rel] = h
        if rel in BUNDLE_MODULES:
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


EMBEDDED_BUNDLE_TAG = "atb-embedded-bundle"
_EMBEDDED_SHA16_RE = re.compile(r"EMBEDDED_BUNDLE_SHA16\s*=\s*['\"]([0-9a-fA-F]+)['\"]")


def compute_bundle_code_sha256(root_dir: Path = ROOT) -> str:
    """Compute truncated 16-char SHA256 over BUNDLE_MODULES in exact export_bundle order."""
    base = Path(root_dir)
    code_h = hashlib.sha256()
    for rel in BUNDLE_MODULES:
        src = base / rel
        if not src.is_file():
            continue
        code_h.update(rel.encode("utf-8"))
        code_h.update(src.read_bytes())
    return code_h.hexdigest()[:16]


def check_bundle_freshness(
    bundle_zip: str | Path = ROOT / "logs" / "colab_bundle.zip",
    notebook_path: str | Path = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb",
    root_dir: Path = ROOT,
) -> dict:
    """Verify bundle zip code_sha256 and notebook EMBEDDED_BUNDLE_SHA16 match current repo modules."""
    expected_code_sha256 = compute_bundle_code_sha256(root_dir)
    bpath = Path(bundle_zip)
    npath = Path(notebook_path)
    bundle_exists = bpath.is_file()
    bundle_code_sha256: str | None = None
    bundle_sha16: str | None = None
    if bundle_exists:
        try:
            raw_zip = bpath.read_bytes()
            bundle_sha16 = _sha256_bytes(raw_zip)[:16]
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                if isinstance(manifest, dict) and manifest.get("code_sha256") is not None:
                    bundle_code_sha256 = str(manifest.get("code_sha256"))
        except Exception:  # noqa: BLE001
            bundle_code_sha256 = None

    embedded_sha16: str | None = None
    if npath.is_file():
        try:
            nb = json.loads(npath.read_text(encoding="utf-8"))
            for cell in nb.get("cells") or []:
                if cell.get("id") == EMBEDDED_BUNDLE_TAG or EMBEDDED_BUNDLE_TAG in (
                    (cell.get("metadata") or {}).get("tags") or []
                ):
                    src = "".join(cell.get("source") or [])
                    m = _EMBEDDED_SHA16_RE.search(src)
                    if m:
                        embedded_sha16 = m.group(1)
                    break
        except Exception:  # noqa: BLE001
            embedded_sha16 = None

    bundle_fresh = bool(bundle_exists and bundle_code_sha256 == expected_code_sha256)
    notebook_bundle_fresh = bool(
        bundle_fresh and bundle_sha16 is not None and embedded_sha16 == bundle_sha16
    )
    return {
        "expected_code_sha256": expected_code_sha256,
        "bundle_exists": bundle_exists,
        "bundle_code_sha256": bundle_code_sha256,
        "bundle_sha16": bundle_sha16,
        "embedded_sha16": embedded_sha16,
        "bundle_fresh": bundle_fresh,
        "notebook_bundle_fresh": notebook_bundle_fresh,
    }


def embed_bundle_in_notebook(
    bundle_zip: str | Path = ROOT / "logs" / "colab_bundle.zip",
    notebook_path: str | Path = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb",
) -> dict:
    """Nhung bundle zip sach (hex [0-9a-f], 0 secret) truc tiep vao notebook de 1-click Run All tren Colab."""
    bpath = Path(bundle_zip)
    npath = Path(notebook_path)
    if not bpath.is_file():
        raise FileNotFoundError(f"bundle zip not found: {bpath}")
    if not npath.is_file():
        raise FileNotFoundError(f"notebook not found: {npath}")

    zip_bytes = bpath.read_bytes()
    with zipfile.ZipFile(bpath, "r") as zf:
        names = zf.namelist()
        if any(".env" in n.lower() for n in names):
            raise ValueError("refused: .env entry found inside bundle zip")
        for n in names:
            _assert_no_secrets(f"bundle:{n}", zf.read(n).decode("utf-8", errors="replace"))

    hex_str = zip_bytes.hex()
    sha_hex = _sha256_bytes(zip_bytes)[:16]
    wrapped = [hex_str[i : i + 100] + "\n" for i in range(0, len(hex_str), 100)]

    cell_lines = [
        "# Auto-embedded sanitized bundle (hex [0-9a-f], 0 secrets, no upload needed on Colab).\n",
        "from pathlib import Path as _ATBPath\n",
        "import hashlib as _atb_hashlib\n",
        f"EMBEDDED_BUNDLE_SHA16 = {sha_hex!r}\n",
        'EMBEDDED_BUNDLE_HEX = (\n',
    ]
    for line in wrapped:
        cell_lines.append(f"    {line.strip()!r}\n")
    cell_lines.extend([
        ")\n",
        "_atb_target = _ATBPath('/content/colab_bundle.zip') if _ATBPath('/content').exists() else (\n",
        "    _ATBPath.cwd() / 'colab_work' / 'colab_bundle.zip'\n",
        ")\n",
        "_atb_standalone = _ATBPath('/content').exists() or not (\n",
        "    _ATBPath('logs/colab_bundle.zip').is_file() or _ATBPath('../logs/colab_bundle.zip').is_file()\n",
        ")\n",
        "_atb_cur_sha16 = (\n",
        "    _atb_hashlib.sha256(_atb_target.read_bytes()).hexdigest()[:16]\n",
        "    if _atb_target.is_file() else ''\n",
        ")\n",
        "if _atb_standalone and _atb_cur_sha16 != EMBEDDED_BUNDLE_SHA16:\n",
        "    _atb_raw = bytes.fromhex(EMBEDDED_BUNDLE_HEX)\n",
        "    assert _atb_hashlib.sha256(_atb_raw).hexdigest()[:16] == EMBEDDED_BUNDLE_SHA16, 'embedded bundle sha mismatch'\n",
        "    _atb_target.parent.mkdir(parents=True, exist_ok=True)\n",
        "    _atb_target.write_bytes(_atb_raw)\n",
        "    _verb = 'Updated' if _atb_cur_sha16 else 'Materialized'\n",
        "    print(f'[OK] {_verb} embedded bundle -> {_atb_target} ({len(_atb_raw)} bytes, sha16={EMBEDDED_BUNDLE_SHA16})')\n",
        "elif _atb_standalone:\n",
        "    print(f'[OK] Bundle already up to date at {_atb_target} (sha16={_atb_cur_sha16})')\n",
        "else:\n",
        "    print('[OK] Using local workspace bundle/repo directly')\n",
    ])
    embedded_cell = {
        "cell_type": "code",
        "execution_count": None,
        "id": EMBEDDED_BUNDLE_TAG,
        "metadata": {
            "jupyter": {"source_hidden": True},
            "tags": [EMBEDDED_BUNDLE_TAG],
        },
        "outputs": [],
        "source": cell_lines,
    }

    nb = json.loads(npath.read_text(encoding="utf-8"))
    cells = list(nb.get("cells") or [])
    existing_idx = next(
        (
            i for i, c in enumerate(cells)
            if c.get("id") == EMBEDDED_BUNDLE_TAG
            or EMBEDDED_BUNDLE_TAG in ((c.get("metadata") or {}).get("tags") or [])
        ),
        None,
    )
    if existing_idx is not None:
        cells[existing_idx] = embedded_cell
    else:
        insert_idx = next(
            (
                i for i, c in enumerate(cells)
                if c.get("cell_type") == "code"
                and "BUNDLE_CANDIDATES" in "".join(c.get("source") or [])
            ),
            1,
        )
        cells.insert(insert_idx, embedded_cell)
    nb["cells"] = cells

    raw_nb = json.dumps(_sanitize_json_obj(nb), ensure_ascii=False, indent=1, allow_nan=False)
    _assert_no_secrets(str(npath), raw_nb)
    tmp_p = npath.with_suffix(npath.suffix + ".tmp")
    try:
        tmp_p.write_text(raw_nb, encoding="utf-8")
        os.replace(tmp_p, npath)
    finally:
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except OSError:
                pass

    return {
        "notebook_path": str(npath),
        "bundle_bytes": len(zip_bytes),
        "bundle_sha16": sha_hex,
        "notebook_bytes": npath.stat().st_size,
        "n_cells": len(cells),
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


def _init_pool_paths(root_str: str, tools_str: str) -> None:
    """Ensure spawned worker interpreters can import bundled modules outside cwd."""
    for p in (tools_str, root_str):
        if p and p not in sys.path:
            sys.path.insert(0, p)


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
        import multiprocessing
        try:
            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(
                max_workers=n_workers,
                mp_context=ctx,
                initializer=_init_pool_paths,
                initargs=(str(ROOT), str(ROOT / "tools")),
            ) as ex:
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

    replay_configs_count = 0
    if "testnet_live_ready_replay" in data:
        rep = data.get("testnet_live_ready_replay")
        if not isinstance(rep, dict):
            errors.append("testnet_live_ready_replay must be object")
        else:
            cfgs = rep.get("configs")
            if not isinstance(cfgs, list):
                errors.append("testnet_live_ready_replay.configs must be list")
            else:
                req_keys = {
                    "n", "trades_per_7d", "wr", "pf_r", "pf_pnl", "exp_r",
                    "max_dd_pct", "rolling_days_evaluated", "live_ready_pass_days",
                    "live_ready_pass_rate", "bottlenecks",
                }
                for idx, cfg in enumerate(cfgs):
                    if not isinstance(cfg, dict) or not req_keys.issubset(cfg.keys()):
                        errors.append(f"testnet_live_ready_replay.configs[{idx}] missing required keys")
                        break
                replay_configs_count = len(cfgs)

    return {
        "ok": not errors,
        "errors": errors,
        "valid_learners": valid_learners,
        "passing_sweeps": passing_sweeps,
        "replay_configs_count": replay_configs_count,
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


def _vision_symbol(symbol: str) -> str:
    return str(symbol).split(":")[0].replace("/", "").upper()


def _interval_ms(interval: str) -> int:
    s = str(interval or "15m").strip().lower()
    m = re.match(r"^(\d+)([mhdw])$", s)
    if not m:
        raise ValueError(f"unsupported interval: {interval}")
    mult = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}[m.group(2)]
    return int(m.group(1)) * mult


def _vision_months(first_ym: str, last_ym: str) -> list[str]:
    y, m = map(int, first_ym.split("-"))
    out: list[str] = []
    while f"{y}-{m:02d}" <= last_ym:
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _download_vision_zip(url: str, *, timeout: float = 30.0, opener=None):
    """Download and parse 1 Binance Vision kline zip (8 cols). 404 -> None, retries 5xx/OSError up to 3x."""
    import numpy as np

    for attempt in range(4):
        try:
            if opener is not None:
                with opener(url, timeout=timeout) as resp:
                    raw = resp.read()
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if 500 <= exc.code < 600 and attempt < 3:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise
        except OSError:
            if attempt < 3:
                time.sleep(0.3 * (attempt + 1))
                continue
            raise
    else:  # pragma: no cover
        raise RuntimeError(f"failed to fetch {url}")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        if not names:
            return np.zeros((0, 8), dtype=np.float64)
        for nm in names:
            info = zf.getinfo(nm)
            if info.file_size > VISION_MAX_ENTRY_BYTES:
                raise ValueError(f"zip entry exceeds {VISION_MAX_ENTRY_BYTES} bytes ({info.file_size}): {url}")
        target = names[0]
        with zf.open(target) as fh:
            reader = csv.reader(io.TextIOWrapper(fh, encoding="ascii", errors="replace"))
            rows = [
                [float(r[i]) for i in (0, 1, 2, 3, 4, 5, 7, 9)]
                for r in reader
                if r and len(r) >= 10 and r[0].strip().isdigit()
            ]
    if not rows:
        return np.zeros((0, 8), dtype=np.float64)
    return np.asarray(rows, dtype=np.float64).reshape(-1, 8)


def fetch_vision_klines_8col(
    symbol: str,
    interval: str = "15m",
    days: int = 180,
    *,
    cache_dir: str | Path | None = None,
    now_ms: int | None = None,
    timeout: float = 30.0,
    opener=None,
) -> dict:
    """Fetch 8-column closed Binance Futures klines from data.binance.vision (no API keys, 0 HTTP 451)."""
    import numpy as np
    import entry_model as EM

    sym = _vision_symbol(symbol)
    step_ms = _interval_ms(interval)
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    since_ms = cur_ms - max(0, int(days)) * 86_400_000

    start_dt = dt.datetime.fromtimestamp(since_ms / 1000.0, tz=dt.timezone.utc).date()
    end_dt = dt.datetime.fromtimestamp(cur_ms / 1000.0, tz=dt.timezone.utc).date()
    first_month = start_dt.strftime("%Y-%m")
    cur_month = end_dt.strftime("%Y-%m")
    last_day_dt = end_dt - dt.timedelta(days=1)
    last_day = last_day_dt.strftime("%Y-%m-%d")

    def _empty() -> dict:
        return {
            c: np.zeros(0, dtype=(np.int64 if c == "ts" else np.float64))
            for c in EM.KLINE_COLS
        }

    def _finalize(arr: np.ndarray) -> dict:
        if arr is None or len(arr) == 0:
            return _empty()
        ts = arr[:, 0].astype(np.int64)
        mask = (ts >= since_ms) & (ts + step_ms <= cur_ms)
        arr = arr[mask]
        if len(arr) == 0:
            return _empty()
        ts = arr[:, 0].astype(np.int64)
        order = np.argsort(ts, kind="stable")
        arr = arr[order]
        ts = arr[:, 0].astype(np.int64)
        # Keep last occurrence per unique timestamp
        rev_ts = ts[::-1]
        _, rev_idx = np.unique(rev_ts, return_index=True)
        keep_idx = np.sort(len(ts) - 1 - rev_idx)
        arr = arr[keep_idx]
        out = {c: np.asarray(arr[:, i], dtype=np.float64) for i, c in enumerate(EM.KLINE_COLS)}
        out["ts"] = arr[:, 0].astype(np.int64)
        return out

    cache_path: Path | None = None
    if cache_dir is not None:
        cdir = Path(cache_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        cache_path = cdir / f"{sym}_{interval}_{first_month}_{last_day}.npz"
        if cache_path.is_file():
            with np.load(cache_path) as zf:
                cols = [np.asarray(zf[c], dtype=np.float64) for c in EM.KLINE_COLS]
            if len(cols[0]) > 0:
                return _finalize(np.column_stack(cols))
            return _empty()

    targets: list[tuple[str, str]] = [
        ("monthly", m) for m in _vision_months(first_month, cur_month) if m < cur_month
    ]
    month_start = dt.date(end_dt.year, end_dt.month, 1)
    d_cur = max(month_start, start_dt)
    while d_cur <= last_day_dt:
        targets.append(("daily", d_cur.strftime("%Y-%m-%d")))
        d_cur += dt.timedelta(days=1)

    parts = []
    for kind, tag in targets:
        url = f"{VISION_BASE_URL}/{kind}/klines/{sym}/{interval}/{sym}-{interval}-{tag}.zip"
        arr = _download_vision_zip(url, timeout=timeout, opener=opener)
        if arr is not None and len(arr) > 0:
            parts.append(arr)

    res = _finalize(np.concatenate(parts, axis=0) if parts else np.zeros((0, 8), dtype=np.float64))

    if cache_path is not None and len(res["ts"]) > 0:
        tmp_p = cache_path.with_suffix(".tmp.npz")
        try:
            with open(tmp_p, "wb") as fh:
                np.savez(fh, **{c: res[c] for c in EM.KLINE_COLS})
            os.replace(tmp_p, cache_path)
        finally:
            if tmp_p.exists():
                try:
                    tmp_p.unlink()
                except OSError:
                    pass

    return res


def fetch_vision_universe(
    symbols,
    interval: str = "15m",
    days: int = 180,
    *,
    max_workers: int = 12,
    cache_dir: str | Path | None = None,
    now_ms: int | None = None,
) -> dict:
    """Fetch 8-column Vision klines for a symbol universe in parallel (ensures BTC/USDT:USDT)."""
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    sym_list = list(symbols)
    if not any(_vision_symbol(s) == "BTCUSDT" for s in sym_list):
        sym_list.append("BTC/USDT:USDT")

    out: dict = {}
    workers = max(1, min(int(max_workers), len(sym_list)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(
                fetch_vision_klines_8col,
                sym,
                interval=interval,
                days=days,
                cache_dir=cache_dir,
                now_ms=cur_ms,
            ): sym
            for sym in sym_list
        }
        for fut in as_completed(futs):
            sym = futs[fut]
            k = fut.result()
            if len(k["ts"]) > 0:
                out[sym] = k
    return {sym: out[sym] for sym in sym_list if sym in out}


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
    allow_vision_fallback: bool | None = None,
):
    """Fetch closed Binance USDT-M public klines (0 API keys, respects B-044 api_ban)."""
    import pandas as pd

    ok_ban, why_ban = check_api_ban_clear(root_dir=root_dir,
                                          now=(now_ms / 1000.0 if now_ms is not None else None))
    if not ok_ban:
        raise RuntimeError(f"api_ban active: {why_ban}")
    sym = _vision_symbol(symbol)
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    since_ms = cur_ms - int(days) * 86400 * 1000
    rows: list = []
    open_fn = opener or urllib.request.urlopen
    use_vision = (opener is None) if allow_vision_fallback is None else bool(allow_vision_fallback)

    try:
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
    except (urllib.error.HTTPError, urllib.error.URLError) as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code not in (403, 418, 451):
            raise
        if not use_vision:
            raise
        k = fetch_vision_klines_8col(
            symbol, interval=interval, days=days, now_ms=cur_ms, timeout=max(float(timeout), 30.0)
        )
        if len(k["ts"]) == 0:
            return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
        df = pd.DataFrame({c: k[c] for c in ("ts", "open", "high", "low", "close", "volume")})
        return df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)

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


def _find_btc_key(klines_by_sym: dict) -> str:
    if "BTC/USDT:USDT" in klines_by_sym:
        return "BTC/USDT:USDT"
    for k in klines_by_sym:
        if _vision_symbol(k) == "BTCUSDT":
            return k
    raise KeyError("BTC/USDT:USDT required in klines_by_sym")


def _build_causal_market_panel(klines_by_sym: dict, step_ms: int) -> dict:
    """Strictly causal cross-sectional m24/m168/m336 & mkt_ok[t] across active symbols at each t."""
    import numpy as np
    import entry_model as EM

    syms = list(klines_by_sym.keys())
    all_ts = [np.asarray(klines_by_sym[s]["ts"], dtype=np.int64) for s in syms if len(klines_by_sym[s]["ts"]) > 0]
    if not all_ts:
        empty_b = np.zeros(0, dtype=bool)
        empty_f = np.zeros(0, dtype=np.float64)
        return {"grid_ts": np.zeros(0, dtype=np.int64), "mkt_ok": empty_b, "m24": empty_f, "m168": empty_f, "m336": empty_f}

    grid_ts = np.unique(np.concatenate(all_ts))
    t_len = len(grid_ts)
    m_len = len(syms)
    close_mat = np.full((t_len, m_len), np.nan, dtype=np.float64)
    first_ts = np.full(m_len, np.iinfo(np.int64).max, dtype=np.int64)

    for j, sym in enumerate(syms):
        ts_s = np.asarray(klines_by_sym[sym]["ts"], dtype=np.int64)
        c_s = np.asarray(klines_by_sym[sym]["close"], dtype=np.float64)
        if len(ts_s) == 0:
            continue
        first_ts[j] = int(ts_s[0])
        idx = np.searchsorted(grid_ts, ts_s)
        close_mat[idx, j] = c_s

    alive_counts = (grid_ts[:, None] >= first_ts[None, :]).sum(axis=1)
    need_counts = np.maximum(1, np.ceil(0.60 * alive_counts).astype(np.int64))

    mkt_ok = alive_counts >= 1
    med_series: dict[str, np.ndarray] = {}
    for name, back in zip(EM.MARKET, (96, 672, 1344)):
        targets = grid_ts - int(back) * int(step_ms)
        lag_idx = np.searchsorted(grid_ts, targets)
        lag_valid = (lag_idx < t_len) & (grid_ts[np.minimum(lag_idx, t_len - 1)] == targets)
        safe_lag = np.minimum(lag_idx, t_len - 1)
        prev_c = np.where(lag_valid[:, None], close_mat[safe_lag, :], np.nan)
        cur_c = close_mat
        with np.errstate(divide="ignore", invalid="ignore"):
            ok_pair = np.isfinite(cur_c) & np.isfinite(prev_c) & (prev_c > 0.0) & (cur_c > 0.0)
            rets = np.where(ok_pair, cur_c / prev_c - 1.0, np.nan)
        valid_n = ok_pair.sum(axis=1)
        mkt_ok &= valid_n >= need_counts
        med = np.zeros(t_len, dtype=np.float64)
        has_any = valid_n > 0
        if has_any.any():
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                med[has_any] = np.nan_to_num(np.nanmedian(rets[has_any], axis=1), nan=0.0)
        med_series[name] = med

    for name in EM.MARKET:
        med_series[name] = np.where(mkt_ok, med_series[name], 0.0)

    return {
        "grid_ts": grid_ts,
        "mkt_ok": mkt_ok,
        "m24": med_series["m24"],
        "m168": med_series["m168"],
        "m336": med_series["m336"],
    }


def _scorecard_series(card: dict, f_dict: dict, *, use_cuda: bool | None = None):
    """Vectorized LONG & SHORT scorecard expected-R series (CUDA PyTorch if available, else NumPy)."""
    import numpy as np
    import entry_model as EM

    if use_cuda is None:
        use_cuda = detect_compute_backend()["backend"] == "torch_cuda"
    n = len(next(iter(f_dict.values())))
    if n == 0:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)

    if use_cuda:  # pragma: no cover - GPU path
        import torch  # type: ignore

        dev = torch.device("cuda")
        outs = []
        for d in (1.0, -1.0):
            tot = torch.full((n,), float(card["intercept"]), dtype=torch.float64, device=dev)
            for feat in card["features"]:
                x_np = np.asarray(EM.oriented(f_dict, feat["name"], d), dtype=np.float32)
                x_t = torch.from_numpy(x_np).to(device=dev, dtype=torch.float64)
                edges_t = torch.tensor(feat["edges"], dtype=torch.float64, device=dev)
                pts_t = torch.tensor(feat["points"], dtype=torch.float64, device=dev)
                idx = torch.bucketize(x_t, edges_t, right=True)
                tot = tot + pts_t[idx]
            outs.append(tot.cpu().numpy())
        return outs[0], outs[1]

    outs = []
    for d in (1.0, -1.0):
        tot = np.full(n, float(card["intercept"]), dtype=np.float64)
        for feat in card["features"]:
            idx = EM.bin_codes(EM.oriented(f_dict, feat["name"], d), feat["edges"])
            pts = np.asarray(feat["points"], dtype=np.float64)
            tot += pts[idx]
        outs.append(tot)
    return outs[0], outs[1]


def _simulate_trade_outcome(
    open_arr,
    high_arr,
    low_arr,
    close_arr,
    ts_arr,
    sig_idx: int,
    direction: str,
    atr_i: float,
    *,
    sl_mult: float,
    tp_mult: float,
    fee_rate: float,
    slip_rate: float,
    be_offset: float,
    max_hold_bars: int,
    partial_pct: float = 0.3,
    min_tp_pct: float = 0.004,
) -> dict | None:
    """Simulate 1 trade causally from open[sig_idx+1]: SL before +1R partial & TP, B-085 net."""
    n = len(ts_arr)
    if sig_idx + 1 >= n or atr_i <= 0.0:
        return None
    entry = float(open_arr[sig_idx + 1])
    dist = float(sl_mult) * float(atr_i)
    if not (math.isfinite(entry) and entry > 0.0 and math.isfinite(dist) and dist > 0.0):
        return None
    d = 1.0 if direction == "LONG" else -1.0
    sl0 = entry - d * dist
    tp_dist = max(float(tp_mult) * float(atr_i), entry * float(min_tp_pct))
    tp_px = entry + d * tp_dist
    if sl0 <= 0.0 or tp_px <= 0.0:
        return None
    r1_px = entry + d * dist
    be_sl = entry * (1.0 + d * float(be_offset))

    cur_sl = sl0
    partial_done = False
    end_j = min(n, sig_idx + 1 + int(max_hold_bars))
    exit_j = -1
    exit_px = 0.0
    exit_reason = ""

    for j in range(sig_idx + 1, end_j):
        hj = float(high_arr[j])
        lj = float(low_arr[j])
        if d > 0.0:
            if lj <= cur_sl:
                exit_j, exit_px = j, cur_sl
                exit_reason = "BE" if partial_done else "SL"
                break
            if not partial_done:
                if hj >= r1_px:
                    partial_done = True
                    cur_sl = be_sl
                    if hj >= tp_px:
                        exit_j, exit_px, exit_reason = j, tp_px, "TP"
                        break
            else:
                if hj >= tp_px:
                    exit_j, exit_px, exit_reason = j, tp_px, "TP"
                    break
        else:
            if hj >= cur_sl:
                exit_j, exit_px = j, cur_sl
                exit_reason = "BE" if partial_done else "SL"
                break
            if not partial_done:
                if lj <= r1_px:
                    partial_done = True
                    cur_sl = be_sl
                    if lj <= tp_px:
                        exit_j, exit_px, exit_reason = j, tp_px, "TP"
                        break
            else:
                if lj <= tp_px:
                    exit_j, exit_px, exit_reason = j, tp_px, "TP"
                    break

    if exit_j < 0:
        if sig_idx + int(max_hold_bars) < n:
            exit_j = sig_idx + int(max_hold_bars)
            exit_px = float(close_arr[exit_j])
            exit_reason = "TIME"
        else:
            return None

    # Per 1.0 unit of risk (qty = risk_usdt / dist)
    inv_dist = 1.0 / dist
    if partial_done:
        p_pct = min(max(float(partial_pct), 0.0), 1.0)
        rem = 1.0 - p_pct
        gross_r = p_pct * 1.0 + rem * (d * (exit_px - entry) * inv_dist)
        notional_rt_per_risk = (entry + p_pct * r1_px + rem * exit_px) * inv_dist
    else:
        gross_r = d * (exit_px - entry) * inv_dist
        notional_rt_per_risk = (entry + exit_px) * inv_dist

    fee_per_risk = float(fee_rate) * notional_rt_per_risk
    slip_per_risk = float(slip_rate) * notional_rt_per_risk
    net_r = gross_r - fee_per_risk - slip_per_risk
    return {
        "exit_ts": int(ts_arr[exit_j]),
        "exit_reason": exit_reason,
        "net_r": net_r,
        "fee_per_risk": fee_per_risk,
        "notional_rt_per_risk": notional_rt_per_risk,
    }


def _pf_pair(trades: list[dict]) -> tuple[float, float]:
    if not trades:
        return 0.0, 0.0
    win_r = sum(t["net_r"] for t in trades if t["net_r"] > 0.0)
    loss_r = abs(sum(t["net_r"] for t in trades if t["net_r"] < 0.0))
    win_p = sum(t["net_pnl"] for t in trades if t["net_pnl"] > 0.0)
    loss_p = abs(sum(t["net_pnl"] for t in trades if t["net_pnl"] < 0.0))
    pf_r = (win_r / loss_r) if loss_r > 1e-12 else (999.0 if win_r > 0.0 else 0.0)
    pf_pnl = (win_p / loss_p) if loss_p > 1e-12 else (999.0 if win_p > 0.0 else 0.0)
    return pf_r, pf_pnl


def _breakeven_bps(trades: list[dict]) -> float | None:
    if not trades:
        return None
    total_notional_rt = sum(t["notional_rt"] for t in trades)
    if total_notional_rt <= 0.0:
        return None
    gross_after_slip = sum(t["net_pnl"] for t in trades) + sum(t["fee"] for t in trades)
    return round((gross_after_slip / total_notional_rt) * 10000.0, 3)


def _eval_rolling_live_ready(trades: list[dict], first_eligible_ts: int | None, last_ts: int | None) -> dict:
    if first_eligible_ts is None or last_ts is None:
        return {
            "rolling_days_evaluated": 0,
            "live_ready_pass_days": 0,
            "live_ready_pass_rate": 0.0,
            "first_pass_day_offset": None,
            "bottlenecks": {
                "n7_lt_20_rate": 0.0,
                "pf7_fail_rate": 0.0,
                "pf14_fail_rate": 0.0,
                "pf30_fail_rate": 0.0,
            },
        }
    day_ms = 86_400_000
    t_eval = int(first_eligible_ts) + 30 * day_ms
    t_end = int(last_ts)
    if t_eval > t_end:
        return {
            "rolling_days_evaluated": 0,
            "live_ready_pass_days": 0,
            "live_ready_pass_rate": 0.0,
            "first_pass_day_offset": None,
            "bottlenecks": {
                "n7_lt_20_rate": 0.0,
                "pf7_fail_rate": 0.0,
                "pf14_fail_rate": 0.0,
                "pf30_fail_rate": 0.0,
            },
        }

    ordered = sorted(trades, key=lambda t: t["exit_ts"])
    eval_days = 0
    pass_days = 0
    first_offset: int | None = None
    n7_lt_20 = 0
    pf_fail = {7: 0, 14: 0, 30: 0}

    idx = 0
    n_tr = len(ordered)
    while t_eval <= t_end:
        while idx < n_tr and ordered[idx]["exit_ts"] <= t_eval:
            idx += 1
        cum = ordered[:idx]
        eval_days += 1

        n_long = sum(1 for t in cum if t["direction"] == "LONG")
        n_short = sum(1 for t in cum if t["direction"] == "SHORT")
        be_bps = _breakeven_bps(cum)
        cum_ok = (n_long >= 5 and n_short >= 5 and be_bps is not None and be_bps >= 10.0)

        all_win_ok = True
        for w in (7, 14, 30):
            cut = t_eval - w * day_ms
            w_tr = [t for t in cum if t["exit_ts"] >= cut]
            pf_r_w, pf_pnl_w = _pf_pair(w_tr)
            if w == 7 and len(w_tr) < 20:
                n7_lt_20 += 1
            if pf_r_w < 1.20 or pf_pnl_w < 1.10:
                pf_fail[w] += 1
            if len(w_tr) < 20 or pf_r_w < 1.20 or pf_pnl_w < 1.10:
                all_win_ok = False

        if cum_ok and all_win_ok:
            pass_days += 1
            if first_offset is None:
                first_offset = int(round((t_eval - int(first_eligible_ts)) / day_ms))

        t_eval += day_ms

    return {
        "rolling_days_evaluated": eval_days,
        "live_ready_pass_days": pass_days,
        "live_ready_pass_rate": round(pass_days / eval_days, 4) if eval_days > 0 else 0.0,
        "first_pass_day_offset": first_offset,
        "bottlenecks": {
            "n7_lt_20_rate": round(n7_lt_20 / eval_days, 4) if eval_days > 0 else 0.0,
            "pf7_fail_rate": round(pf_fail[7] / eval_days, 4) if eval_days > 0 else 0.0,
            "pf14_fail_rate": round(pf_fail[14] / eval_days, 4) if eval_days > 0 else 0.0,
            "pf30_fail_rate": round(pf_fail[30] / eval_days, 4) if eval_days > 0 else 0.0,
        },
    }


def simulate_testnet_live_ready(
    klines_by_sym: dict,
    *,
    card_path: str | Path = ROOT / "scorecard" / "entry_scorecard.json",
    top_pct_grid: tuple[float, ...] = (20.0, 15.0, 10.0),
    geom_grid: tuple[tuple[float, float], ...] = ((6.0, 12.0), (14.0, 69.0)),
    adx_grid: tuple[float, ...] = (25.0, 20.0),
    min_alpha: float = 0.05,
    max_positions: int = 4,
    scan_every_bars: int = 4,
    fee_rate: float = 0.0005,
    slip_rate: float = 0.0002,
    be_offset: float = 0.001,
    max_hold_bars: int = 1344,
    balance0: float = 5000.0,
    risk_pct: float = 0.004,
    partial_pct: float | None = None,
    min_tp_pct: float = 0.004,
    include_trades: bool = False,
) -> dict:
    """Causal GPU/CPU Full-Stack TESTNET Replay with cross-sectional market context & daily live_ready gates."""
    import numpy as np
    import entry_model as EM

    card = EM.load_card(card_path)
    partial_pct_val = min(
        max(
            float((card.get("outcome") or {}).get("partial_pct", 0.3) if partial_pct is None else partial_pct),
            0.0,
        ),
        1.0,
    )
    min_tp_pct_val = max(0.0, float(min_tp_pct))
    btc_key = _find_btc_key(klines_by_sym)
    btc_k = klines_by_sym[btc_key]
    btc = EM.btc_context(btc_k)

    panel = _build_causal_market_panel(klines_by_sym, EM.BAR_MS)
    grid_ts = panel["grid_ts"]
    mkt_ok = panel["mkt_ok"]

    backend_info = detect_compute_backend()
    use_cuda = backend_info["backend"] == "torch_cuda"

    # Precompute causal features & vectorized scorecard expectations once per symbol
    sym_data: dict[str, dict] = {}
    for sym, k in klines_by_sym.items():
        ts_s = np.asarray(k["ts"], dtype=np.int64)
        if len(ts_s) == 0:
            continue
        f_dict = EM.features(k, btc=btc, mkt=None)
        g_idx = np.searchsorted(grid_ts, ts_s)
        for mcol in EM.MARKET:
            f_dict[mcol] = panel[mcol][g_idx]
        card_l, card_s = _scorecard_series(card, f_dict, use_cuda=use_cuda)
        sym_data[sym] = {
            "ts": ts_s,
            "open": np.asarray(k["open"], dtype=np.float64),
            "high": np.asarray(k["high"], dtype=np.float64),
            "low": np.asarray(k["low"], dtype=np.float64),
            "close": np.asarray(k["close"], dtype=np.float64),
            "score": np.asarray(f_dict["score"], dtype=np.float64),
            "st": np.asarray(f_dict["st"], dtype=np.float64),
            "adx": np.asarray(f_dict["adx"], dtype=np.float64),
            "atrp": np.asarray(f_dict["atrp"], dtype=np.float64),
            "card_l": card_l,
            "card_s": card_s,
            "ts_to_i": {int(t_v): idx for idx, t_v in enumerate(ts_s)},
        }

    # Align btc["btca"] onto grid_ts causally
    btc_ts = np.asarray(btc["ts"], dtype=np.int64)
    if len(btc_ts) > 0 and len(grid_ts) > 0:
        b_pos = np.searchsorted(btc_ts, grid_ts, side="right") - 1
        near_btc = (b_pos >= 0) & (grid_ts - btc_ts[np.maximum(b_pos, 0)] <= EM.HOUR_MS)
        btca_grid = np.where(near_btc, btc["btca"][np.maximum(b_pos, 0)], 0.0)
    else:
        btca_grid = np.zeros(len(grid_ts), dtype=np.float64)

    scan_step = max(1, int(scan_every_bars))
    scan_indices = list(range(EM.FULL_BARS, max(EM.FULL_BARS, len(grid_ts) - 1), scan_step))

    first_eligible_ts: int | None = None
    for gi in scan_indices:
        t_ms = int(grid_ts[gi])
        if not bool(mkt_ok[gi]):
            continue
        if any(
            (t_ms in sd["ts_to_i"]) and sd["ts_to_i"][t_ms] >= EM.FULL_BARS and sd["ts_to_i"][t_ms] + 1 < len(sd["ts"])
            for sd in sym_data.values()
        ):
            first_eligible_ts = t_ms
            break

    last_ts = int(grid_ts[-1]) if len(grid_ts) > 0 else None
    eligible_days = (
        max(1.0, (last_ts - first_eligible_ts) / 86_400_000.0)
        if (first_eligible_ts is not None and last_ts is not None and last_ts > first_eligible_ts)
        else 1.0
    )

    outcome_cache: dict[tuple, dict | None] = {}

    def _get_outcome(sym: str, sig_idx: int, direction: str, sl_mult: float, tp_mult: float) -> dict | None:
        key = (sym, sig_idx, direction, sl_mult, tp_mult)
        if key not in outcome_cache:
            sd = sym_data[sym]
            atr_i = float(sd["atrp"][sig_idx] * sd["close"][sig_idx])
            outcome_cache[key] = _simulate_trade_outcome(
                sd["open"], sd["high"], sd["low"], sd["close"], sd["ts"],
                sig_idx, direction, atr_i,
                sl_mult=sl_mult, tp_mult=tp_mult,
                fee_rate=fee_rate, slip_rate=slip_rate,
                be_offset=be_offset, max_hold_bars=max_hold_bars,
                partial_pct=partial_pct_val, min_tp_pct=min_tp_pct_val,
            )
        return outcome_cache[key]

    configs: list[dict] = []
    symbols_sorted = sorted(sym_data.keys())

    for top_pct in top_pct_grid:
        pct = min(max(float(top_pct), 1.0), 100.0)
        thr = float(card["quantiles"][int(round(100.0 - pct))])
        for sl_mult, tp_mult in geom_grid:
            sl_f, tp_f = float(sl_mult), float(tp_mult)
            geom_tag = f"{sl_f:g}x{tp_f:g}"
            for adx_min in adx_grid:
                adx_f = float(adx_min)
                balance = float(balance0)
                equity = [balance]
                active: list[dict] = []
                closed: list[dict] = []

                def _retire_up_to(t_limit: int) -> None:
                    nonlocal balance, active
                    still: list[dict] = []
                    exiting: list[dict] = []
                    for pos in active:
                        if pos["exit_ts"] <= t_limit:
                            exiting.append(pos)
                        else:
                            still.append(pos)
                    exiting.sort(key=lambda p: (p["exit_ts"], p["sym"]))
                    for pos in exiting:
                        balance += pos["net_pnl"]
                        equity.append(balance)
                        closed.append(pos)
                    active = still

                for gi in scan_indices:
                    t_ms = int(grid_ts[gi])
                    _retire_up_to(t_ms)
                    if float(btca_grid[gi]) >= 0.02 or not bool(mkt_ok[gi]):
                        continue
                    slots = int(max_positions) - len(active)
                    if slots <= 0 or balance <= 0.0:
                        continue
                    open_syms = {p["sym"] for p in active}
                    cands: list[dict] = []
                    for sym in symbols_sorted:
                        if sym in open_syms:
                            continue
                        sd = sym_data[sym]
                        si = sd["ts_to_i"].get(t_ms)
                        if si is None or si < EM.FULL_BARS or si + 1 >= len(sd["ts"]):
                            continue
                        sc = float(sd["score"][si])
                        if abs(sc) < float(min_alpha):
                            continue
                        direction = "LONG" if sc > 0.0 else "SHORT"
                        d = 1.0 if direction == "LONG" else -1.0
                        if float(sd["st"][si]) * d <= 0.0:
                            continue
                        if float(sd["adx"][si]) < adx_f:
                            continue
                        if direction == "LONG":
                            own_card, opp_card = float(sd["card_l"][si]), float(sd["card_s"][si])
                        else:
                            own_card, opp_card = float(sd["card_s"][si]), float(sd["card_l"][si])
                        if own_card <= opp_card or own_card <= thr:
                            continue
                        cands.append({
                            "sym": sym,
                            "si": si,
                            "direction": direction,
                            "own_card": own_card,
                        })

                    if not cands:
                        continue
                    cands.sort(key=lambda c: (-c["own_card"], c["sym"]))
                    risk_usdt = balance * float(risk_pct)
                    for c in cands[:slots]:
                        out = _get_outcome(c["sym"], c["si"], c["direction"], sl_f, tp_f)
                        if out is None:
                            # Still open past dataset end -> occupies slot without closing
                            active.append({
                                "sym": c["sym"],
                                "direction": c["direction"],
                                "entry_ts": int(sym_data[c["sym"]]["ts"][c["si"] + 1]),
                                "exit_ts": 10 ** 18,
                                "net_pnl": 0.0,
                                "net_r": 0.0,
                                "fee": 0.0,
                                "notional_rt": 0.0,
                            })
                        else:
                            active.append({
                                "sym": c["sym"],
                                "direction": c["direction"],
                                "entry_ts": int(sym_data[c["sym"]]["ts"][c["si"] + 1]),
                                "exit_ts": int(out["exit_ts"]),
                                "exit_reason": out["exit_reason"],
                                "net_pnl": float(out["net_r"]) * risk_usdt,
                                "net_r": float(out["net_r"]),
                                "fee": float(out["fee_per_risk"]) * risk_usdt,
                                "notional_rt": float(out["notional_rt_per_risk"]) * risk_usdt,
                            })

                if last_ts is not None:
                    _retire_up_to(last_ts)

                n_tr = len(closed)
                wins = sum(1 for t in closed if t["net_pnl"] > 0.0)
                pf_r, pf_pnl = _pf_pair(closed)
                exp_r = (sum(t["net_r"] for t in closed) / n_tr) if n_tr > 0 else 0.0
                net_pnl = sum(t["net_pnl"] for t in closed)
                peak = equity[0]
                max_dd_pct = 0.0
                for eq_v in equity:
                    if eq_v > peak:
                        peak = eq_v
                    if peak > 0.0:
                        max_dd_pct = max(max_dd_pct, (peak - eq_v) / peak * 100.0)
                be_bps = _breakeven_bps(closed)
                roll = _eval_rolling_live_ready(closed, first_eligible_ts, last_ts)

                cfg_row = {
                    "top_pct": pct,
                    "sl_mult": sl_f,
                    "tp_mult": tp_f,
                    "geom": geom_tag,
                    "adx_min": adx_f,
                    "n": n_tr,
                    "n_long": sum(1 for t in closed if t["direction"] == "LONG"),
                    "n_short": sum(1 for t in closed if t["direction"] == "SHORT"),
                    "trades_per_7d": round(n_tr / (eligible_days / 7.0), 2),
                    "wr": round(wins / n_tr, 4) if n_tr > 0 else 0.0,
                    "pf_r": round(pf_r, 3),
                    "pf_pnl": round(pf_pnl, 3),
                    "exp_r": round(exp_r, 4),
                    "net_pnl": round(net_pnl, 2),
                    "max_dd_pct": round(max_dd_pct, 2),
                    "breakeven_fee_bps": be_bps,
                    **roll,
                }
                if include_trades:
                    cfg_row["trades"] = [
                        {
                            "sym": t["sym"],
                            "direction": t["direction"],
                            "entry_ts": int(t["entry_ts"]),
                            "exit_ts": int(t["exit_ts"]),
                            "exit_reason": t.get("exit_reason", ""),
                            "net_pnl": round(float(t["net_pnl"]), 6),
                            "net_r": round(float(t["net_r"]), 6),
                        }
                        for t in closed
                    ]
                configs.append(cfg_row)

    configs.sort(
        key=lambda c: (c["live_ready_pass_rate"], c["pf_pnl"], c["exp_r"]),
        reverse=True,
    )

    # Ablation: 6x12 vs 14x69 across matched (top_pct, adx_min)
    by_key = {(c["top_pct"], c["adx_min"], c["geom"]): c for c in configs}
    matched_pairs: list[dict] = []
    for top_pct in top_pct_grid:
        pct = min(max(float(top_pct), 1.0), 100.0)
        for adx_min in adx_grid:
            adx_f = float(adx_min)
            c6 = by_key.get((pct, adx_f, "6x12"))
            c14 = by_key.get((pct, adx_f, "14x69"))
            if c6 is not None and c14 is not None:
                matched_pairs.append({
                    "top_pct": pct,
                    "adx_min": adx_f,
                    "6x12": {
                        "n": c6["n"], "pf_r": c6["pf_r"], "pf_pnl": c6["pf_pnl"],
                        "exp_r": c6["exp_r"], "max_dd_pct": c6["max_dd_pct"],
                        "breakeven_fee_bps": c6["breakeven_fee_bps"],
                        "live_ready_pass_rate": c6["live_ready_pass_rate"],
                    },
                    "14x69": {
                        "n": c14["n"], "pf_r": c14["pf_r"], "pf_pnl": c14["pf_pnl"],
                        "exp_r": c14["exp_r"], "max_dd_pct": c14["max_dd_pct"],
                        "breakeven_fee_bps": c14["breakeven_fee_bps"],
                        "live_ready_pass_rate": c14["live_ready_pass_rate"],
                    },
                    "delta_pf_pnl": round(c6["pf_pnl"] - c14["pf_pnl"], 3),
                    "delta_pf_r": round(c6["pf_r"] - c14["pf_r"], 3),
                    "delta_exp_r": round(c6["exp_r"] - c14["exp_r"], 4),
                    "delta_pass_rate": round(c6["live_ready_pass_rate"] - c14["live_ready_pass_rate"], 4),
                })

    def _agg(sub: list[dict]) -> dict:
        if not sub:
            return {"count": 0, "avg_pf_pnl": 0.0, "avg_pf_r": 0.0, "avg_exp_r": 0.0, "avg_pass_rate": 0.0, "best_pf_pnl": 0.0}
        return {
            "count": len(sub),
            "avg_pf_pnl": round(sum(x["pf_pnl"] for x in sub) / len(sub), 3),
            "avg_pf_r": round(sum(x["pf_r"] for x in sub) / len(sub), 3),
            "avg_exp_r": round(sum(x["exp_r"] for x in sub) / len(sub), 4),
            "avg_pass_rate": round(sum(x["live_ready_pass_rate"] for x in sub) / len(sub), 4),
            "best_pf_pnl": round(max(x["pf_pnl"] for x in sub), 3),
        }

    s6 = _agg([c for c in configs if c["geom"] == "6x12"])
    s14 = _agg([c for c in configs if c["geom"] == "14x69"])
    ablation = {
        "pairs": matched_pairs,
        "summary": {
            "6x12": s6,
            "14x69": s14,
            "winner_by_avg_pf_pnl": (
                "6x12" if s6["avg_pf_pnl"] > s14["avg_pf_pnl"]
                else ("14x69" if s14["avg_pf_pnl"] > s6["avg_pf_pnl"] else "tie")
            ),
            "winner_by_avg_pass_rate": (
                "6x12" if s6["avg_pass_rate"] > s14["avg_pass_rate"]
                else ("14x69" if s14["avg_pass_rate"] > s6["avg_pass_rate"] else "tie")
            ),
        },
    }

    return _sanitize_json_obj({
        "backend": backend_info["backend"],
        "n_symbols": len(sym_data),
        "bars_total": int(len(grid_ts)),
        "first_eligible_ts": first_eligible_ts,
        "last_ts": last_ts,
        "params": {
            "min_alpha": float(min_alpha),
            "max_positions": int(max_positions),
            "scan_every_bars": int(scan_every_bars),
            "fee_rate": float(fee_rate),
            "slip_rate": float(slip_rate),
            "be_offset": float(be_offset),
            "max_hold_bars": int(max_hold_bars),
            "balance0": float(balance0),
            "risk_pct": float(risk_pct),
            "partial_pct": float(partial_pct_val),
            "min_tp_pct": float(min_tp_pct_val),
        },
        "n_configs": len(configs),
        "configs": configs,
        "best_config": configs[0] if configs else None,
        "ablation_6_12_vs_14_69": ablation,
    })


def run_testnet_replay(
    *,
    symbols: tuple[str, ...] = DEFAULT_SWEEP_SYMBOLS,
    days: int = 180,
    top_pct_grid: tuple[float, ...] = (20.0, 15.0, 10.0),
    geom_grid: tuple[tuple[float, float], ...] = ((6.0, 12.0), (14.0, 69.0)),
    adx_grid: tuple[float, ...] = (25.0, 20.0),
    max_positions: int = 4,
    partial_pct: float | None = None,
    min_tp_pct: float = 0.004,
    out_result: str | Path = ROOT / "logs" / "colab_testnet_replay.json",
    cache_dir: str | Path | None = ROOT / "logs" / "colab_kline_cache",
    klines_override: dict | None = None,
    card_path: str | Path = ROOT / "scorecard" / "entry_scorecard.json",
    now_ms: int | None = None,
) -> dict:
    """Fetch 15m Vision 8-col universe + run simulate_testnet_live_ready and write atomic JSON."""
    if klines_override is not None:
        klines_by_sym = dict(klines_override)
    else:
        klines_by_sym = fetch_vision_universe(
            symbols, interval="15m", days=days, cache_dir=cache_dir, now_ms=now_ms
        )
    if not klines_by_sym:
        raise RuntimeError("no Vision klines available for TESTNET replay")

    replay_res = simulate_testnet_live_ready(
        klines_by_sym,
        card_path=card_path,
        top_pct_grid=top_pct_grid,
        geom_grid=geom_grid,
        adx_grid=adx_grid,
        max_positions=max_positions,
        partial_pct=partial_pct,
        min_tp_pct=min_tp_pct,
    )
    payload = _sanitize_json_obj({
        "schema_ver": SCHEMA_RESULT,
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "backend": detect_compute_backend(),
        "timeframe": "15m",
        "days": int(days),
        "partial_pct": replay_res["params"]["partial_pct"],
        "min_tp_pct": replay_res["params"]["min_tp_pct"],
        "symbols": list(klines_by_sym.keys()),
        "candle_counts": {k: int(len(v["ts"])) for k, v in klines_by_sym.items()},
        "testnet_live_ready_replay": replay_res,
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
    best = replay_res.get("best_config") or {}
    return {
        "out_result": str(out_p),
        "bytes": out_p.stat().st_size,
        "days": int(days),
        "n_symbols": replay_res["n_symbols"],
        "n_configs": replay_res["n_configs"],
        "partial_pct": replay_res["params"]["partial_pct"],
        "min_tp_pct": replay_res["params"]["min_tp_pct"],
        "best_geom": best.get("geom"),
        "best_top_pct": best.get("top_pct"),
        "best_adx_min": best.get("adx_min"),
        "best_pass_rate": best.get("live_ready_pass_rate"),
        "best_pf_pnl": best.get("pf_pnl"),
    }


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


class _NotebookCellRunner(code.InteractiveInterpreter):
    """Run compiled notebook code objects in a shared namespace and re-raise errors."""

    def showtraceback(self) -> None:
        raise


def _sanitize_work_paths(text: str, *paths: Path) -> str:
    variants: set[str] = set()
    for p in paths:
        for cand in (p, p.resolve()):
            s = str(cand)
            if s:
                variants.add(s)
                variants.add(s.replace("\\", "/"))
                variants.add(s.replace("/", "\\"))
            posix = cand.as_posix()
            if posix:
                variants.add(posix)
    out = str(text or "")
    for v in sorted(variants, key=len, reverse=True):
        out = re.sub(re.escape(v), "<WORK>", out, flags=re.IGNORECASE)
    return out


def _atomic_copy_sanitized_file(src: Path, dst: Path) -> str:
    raw = src.read_text(encoding="utf-8")
    _assert_no_secrets(str(dst), raw)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = dst.with_suffix(dst.suffix + ".tmp")
    try:
        tmp_p.write_text(raw, encoding="utf-8")
        os.replace(tmp_p, dst)
    finally:
        if tmp_p.exists():
            try:
                tmp_p.unlink()
            except OSError:
                pass
    return str(dst)


def run_notebook_headless(
    notebook_path: str | Path = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb",
    *,
    work_root: str | Path = ROOT / "logs" / "colab_nb_runner",
    cache_dir: str | Path | None = ROOT / "logs" / "colab_kline_cache",
    write_outputs: bool = False,
    result_out: str | Path | None = ROOT / "logs" / "colab_result.json",
    replay_out: str | Path | None = ROOT / "logs" / "colab_testnet_replay.json",
) -> dict:
    """Execute all code cells of a notebook sequentially in an isolated work_root."""
    nb_path = Path(notebook_path)
    if not nb_path.is_file():
        raise FileNotFoundError(f"notebook not found: {nb_path}")

    wroot = Path(work_root)
    colab_work = wroot / "colab_work"
    kcache = colab_work / "kline_cache"
    kcache.mkdir(parents=True, exist_ok=True)

    for stale_name in ("colab_bundle.zip", "colab_result.json", "colab_testnet_replay.json"):
        stale = colab_work / stale_name
        if stale.is_file():
            stale.unlink()

    cdir = Path(cache_dir) if cache_dir else None
    if cdir is not None and cdir.is_dir():
        for npz in sorted(cdir.glob("*.npz")):
            dst = kcache / npz.name
            if not dst.is_file() or npz.stat().st_size != dst.stat().st_size:
                shutil.copy2(npz, dst)

    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    cells = list(nb.get("cells") or [])

    t_total = time.monotonic()
    ns: dict[str, Any] = {"__name__": "__main__"}
    runner = _NotebookCellRunner(ns)
    cell_previews: list[dict[str, Any]] = []
    exec_count = 0

    orig_cwd = os.getcwd()
    orig_sys_path = list(sys.path)
    orig_pythonpath = os.environ.get("PYTHONPATH")
    orig_modules = dict(sys.modules)

    try:
        os.chdir(wroot)
        for cell in cells:
            if cell.get("cell_type") != "code":
                continue
            exec_count += 1
            raw_src = cell.get("source") or []
            src = "".join(raw_src) if isinstance(raw_src, list) else str(raw_src)
            t_cell = time.monotonic()
            buf = io.StringIO()
            compiled = compile(src, f"nb_cell_{exec_count}", "exec")
            with contextlib.redirect_stdout(buf):
                runner.runcode(compiled)
            clean_out = _sanitize_work_paths(buf.getvalue(), wroot, ROOT)
            _assert_no_secrets(f"notebook_cell_{exec_count}", clean_out)

            cell["execution_count"] = exec_count
            if clean_out:
                lines = clean_out.splitlines(keepends=True)
                cell["outputs"] = [{"output_type": "stream", "name": "stdout", "text": lines}]
            else:
                cell["outputs"] = []

            preview_lines = [ln.strip() for ln in clean_out.splitlines() if ln.strip()]
            cell_previews.append({
                "execution_count": exec_count,
                "cell_id": cell.get("id"),
                "elapsed_sec": round(time.monotonic() - t_cell, 2),
                "n_lines": len(clean_out.splitlines()),
                "preview": " | ".join(preview_lines[:3])[:200],
            })
    finally:
        os.chdir(orig_cwd)
        sys.path[:] = orig_sys_path
        if orig_pythonpath is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = orig_pythonpath
        for mod_name, mod_obj in orig_modules.items():
            sys.modules[mod_name] = mod_obj
        if cdir is not None and kcache.is_dir():
            cdir.mkdir(parents=True, exist_ok=True)
            for npz in sorted(kcache.glob("*.npz")):
                dst = cdir / npz.name
                if not dst.is_file() or npz.stat().st_size != dst.stat().st_size:
                    shutil.copy2(npz, dst)

    copied_result: str | None = None
    gen_result = colab_work / "colab_result.json"
    if gen_result.is_file() and result_out:
        copied_result = _atomic_copy_sanitized_file(gen_result, Path(result_out))

    copied_replay: str | None = None
    gen_replay = colab_work / "colab_testnet_replay.json"
    if gen_replay.is_file() and replay_out:
        copied_replay = _atomic_copy_sanitized_file(gen_replay, Path(replay_out))

    if write_outputs:
        nb["cells"] = cells
        raw_nb = json.dumps(_sanitize_json_obj(nb), ensure_ascii=False, indent=1, allow_nan=False)
        _assert_no_secrets(str(nb_path), raw_nb)
        tmp_nb = nb_path.with_suffix(nb_path.suffix + ".tmp")
        try:
            tmp_nb.write_text(raw_nb, encoding="utf-8")
            os.replace(tmp_nb, nb_path)
        finally:
            if tmp_nb.exists():
                try:
                    tmp_nb.unlink()
                except OSError:
                    pass

    return _sanitize_json_obj({
        "ok": True,
        "notebook_path": str(nb_path),
        "cells_executed": exec_count,
        "elapsed_sec": round(time.monotonic() - t_total, 2),
        "result_out": copied_result,
        "replay_out": copied_replay,
        "outputs_written": bool(write_outputs),
        "cell_previews": cell_previews,
    })


def main(argv: list[str] | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Colab GPU quant bundle & OOS validator")
    ap.add_argument("--check", action="store_true", help="self-check backend + modules + secrets")
    ap.add_argument("--strict-fresh", action="store_true", help="require fresh bundle zip and notebook embedded bundle on --check")
    ap.add_argument("--export", action="store_true", help="export logs/colab_bundle.zip")
    ap.add_argument("--embed-notebook", action="store_true", help="embed clean hex bundle into colab_gpu_quant_sweep.ipynb (zero-upload Run All)")
    ap.add_argument("--run-notebook", action="store_true", help="execute all code cells of colab_gpu_quant_sweep.ipynb headlessly")
    ap.add_argument("--write-outputs", action="store_true", help="write execution_count and outputs back to notebook on --run-notebook")
    ap.add_argument("--run-learner-grid", action="store_true", help="run 48-config learner grid")
    ap.add_argument("--run-sweep", action="store_true", help="run public-kline Walk-Forward sweep + learner grid")
    ap.add_argument("--run-testnet-replay", action="store_true", help="run causal 15m TESTNET live_ready replay via Vision 8-col loader")
    ap.add_argument("--tf", default="1h", help="timeframe for --run-sweep (default: 1h)")
    ap.add_argument("--days", type=int, default=None, help="history days (default: 180 for replay, 120 for sweep)")
    ap.add_argument("--symbols", default=",".join(DEFAULT_SWEEP_SYMBOLS), help="comma-separated symbols")
    ap.add_argument("--modes", default=",".join(DEFAULT_SWEEP_MODES), help="comma-separated signal modes")
    ap.add_argument("--variants", default="", help="comma-separated variant names (default: all)")
    ap.add_argument("--alphas", default=",".join(str(x) for x in DEFAULT_SWEEP_ALPHAS), help="comma-separated min_alpha grid")
    ap.add_argument("--scores", default=",".join(str(x) for x in DEFAULT_SWEEP_SCORES), help="comma-separated min_score100 grid")
    ap.add_argument("--top-pcts", default="20,15,10", help="comma-separated scorecard top_pct grid")
    ap.add_argument("--geoms", default="6x12,14x69", help="comma-separated SLxTP ATR geometry pairs")
    ap.add_argument("--adx-mins", default="25,20", help="comma-separated ADX min grid")
    ap.add_argument("--max-positions", type=int, default=4, help="max concurrent positions for replay (default: 4)")
    ap.add_argument("--partial-pct", type=float, default=None, help="override +1R partial exit fraction for replay (default: scorecard outcome.partial_pct)")
    ap.add_argument("--min-tp-pct", type=float, default=0.004, help="minimum TP distance fraction of entry (default: 0.004)")
    ap.add_argument("--replay-out", default=str(ROOT / "logs" / "colab_testnet_replay.json"))
    ap.add_argument("--cache-dir", default=str(ROOT / "logs" / "colab_kline_cache"))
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
        missing = [m for m in BUNDLE_MODULES + BUNDLE_DATA_FILES if not (ROOT / m).is_file()]
        nb = ROOT / "notebooks" / "colab_gpu_quant_sweep.ipynb"
        fresh = check_bundle_freshness(
            bundle_zip=args.out,
            notebook_path=nb,
            root_dir=ROOT,
        )
        fresh_ok = bool(fresh["bundle_fresh"] and fresh["notebook_bundle_fresh"])
        rep = {
            "ok": not missing and nb.is_file() and (fresh_ok if args.strict_fresh else True),
            "backend": be,
            "missing_modules": missing,
            "notebook_exists": nb.is_file(),
            "notebook_path": str(nb),
            **fresh,
        }
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"colab_quant_pack check: ok={rep['ok']} backend={be['backend']} "
              f"missing={missing} notebook={rep['notebook_exists']} "
              f"bundle_fresh={rep['bundle_fresh']} notebook_bundle_fresh={rep['notebook_bundle_fresh']}")
        return 0 if rep["ok"] else 1

    if args.export:
        rep = export_bundle(args.out, target=args.target,
                            csv_dir=(args.csv_dir or None))
        if args.embed_notebook:
            rep["embedded"] = embed_bundle_in_notebook(args.out)
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] exported {rep['zip_path']} ({rep['bytes']} bytes, {rep['n_files']} files, "
              f"code={rep['code_sha256']}, trades={rep['trade_counts']})"
              + (f" + embedded sha16={rep['embedded']['bundle_sha16']}" if "embedded" in rep else ""))
        return 0

    if args.embed_notebook:
        rep = embed_bundle_in_notebook(args.out)
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] embedded {args.out} into {rep['notebook_path']} "
              f"({rep['bundle_bytes']} bytes, sha16={rep['bundle_sha16']}, nb={rep['notebook_bytes']} bytes)")
        return 0

    if args.run_notebook:
        cache_dir = str(args.cache_dir).strip() or None
        rep = run_notebook_headless(
            cache_dir=cache_dir,
            write_outputs=bool(args.write_outputs),
            result_out=args.result_out,
            replay_out=args.replay_out,
        )
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] run_notebook: cells={rep['cells_executed']} elapsed={rep['elapsed_sec']}s "
              f"outputs_written={rep['outputs_written']} result={rep['result_out']} replay={rep['replay_out']}")
        return 0 if rep.get("ok") else 1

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
        days = int(args.days if args.days is not None else 120)
        syms = tuple(s.strip() for s in str(args.symbols).split(",") if s.strip())
        modes = tuple(s.strip() for s in str(args.modes).split(",") if s.strip()) or DEFAULT_SWEEP_MODES
        variants = tuple(s.strip() for s in str(args.variants).split(",") if s.strip()) or None
        alphas = tuple(float(s.strip()) for s in str(args.alphas).split(",") if s.strip()) or DEFAULT_SWEEP_ALPHAS
        scores = tuple(float(s.strip()) for s in str(args.scores).split(",") if s.strip()) or DEFAULT_SWEEP_SCORES
        rep = run_end_to_end_sweep(
            symbols=syms,
            timeframe=str(args.tf),
            days=days,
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

    if args.run_testnet_replay:
        days = int(args.days if args.days is not None else 180)
        syms = tuple(s.strip() for s in str(args.symbols).split(",") if s.strip())
        top_pcts = tuple(float(x.strip()) for x in str(args.top_pcts).split(",") if x.strip()) or (20.0, 15.0, 10.0)
        geoms = tuple(
            (float(a), float(b))
            for item in str(args.geoms).split(",")
            if item.strip()
            for a, b in [item.strip().lower().split("x", 1)]
        ) or ((6.0, 12.0), (14.0, 69.0))
        adx_mins = tuple(float(x.strip()) for x in str(args.adx_mins).split(",") if x.strip()) or (25.0, 20.0)
        cache_dir = str(args.cache_dir).strip() or None
        rep = run_testnet_replay(
            symbols=syms,
            days=days,
            top_pct_grid=top_pcts,
            geom_grid=geoms,
            adx_grid=adx_mins,
            max_positions=int(args.max_positions),
            partial_pct=args.partial_pct,
            min_tp_pct=float(args.min_tp_pct),
            out_result=args.replay_out,
            cache_dir=cache_dir,
        )
        print(json.dumps(_sanitize_json_obj(rep), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"[OK] testnet_replay {rep['days']}d -> {rep['out_result']} "
              f"({rep['n_symbols']} symbols, {rep['n_configs']} configs, "
              f"best={rep['best_geom']} top={rep['best_top_pct']}% adx>={rep['best_adx_min']} "
              f"pass_rate={rep['best_pass_rate']} pf_pnl={rep['best_pf_pnl']})")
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
            "replay_configs_count": v.get("replay_configs_count", 0),
            "applied": applied,
        }
        print(json.dumps(_sanitize_json_obj(out), ensure_ascii=False, indent=2, allow_nan=False) if args.json else
              f"import_result: ok={out['ok']} learners={out['valid_learners']} "
              f"passing_sweeps={len(out['passing_sweeps'])} replay_configs={out['replay_configs_count']} "
              f"errors={out['errors']} applied={applied}")
        return 0 if v["ok"] else 1

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
