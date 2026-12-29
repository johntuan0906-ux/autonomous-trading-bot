"""Dung lai learner bang FIT OFFLINE + KIEM DINH holdout — co LUOI AN TOAN "trung tinh".

    python tools/learner_refit.py --target both            # fit + bao cao (khong ghi)
    python tools/learner_refit.py --target both --write     # ghi logs/learner.json
    #   (B-081) backup = learner.json.bak-refit-<timestamp>, giu 5 ban (doi bang --keep-backups N,
    #   0 = giu het); `.bak-refit` chi tao neu chua ton tai, KHONG bi ghi de lan sau
    python tools/learner_refit.py --target testnet --json

Vi sao co (28/10 — hoi dong quyet, xem REPO_IDEAS §23.7):
- Learner online (SGD trong `learner.OnlineLearner.update`) **dung cong thuc** nhung chay tren
  chuoi KHONG DUNG (thi truong doi, tham so bot doi) ⇒ trong so cuoi bi chi phoi boi ~100 lenh gan
  nhat. Do that 28/10 (200 lenh ghep cap gan nhat): **TESTNET WIN thuc te 58% nhung learner du doan
  p = 23%** (edge -0.53, `b` = -0.479) ⇒ chan 64% setup ⇒ `BLOCKED_LEARN` ⇒ bot dung yen;
  LIVE 60% vs 48% (chan 13%). Learner MOI (chua hoc) cho edge +0.33 tren cung bo feats ⇒ loi nam o
  TRONG SO da hoc, khong phai o features.
- Nguyen tac: model dung de CHAN tien that thi phai **kiem dinh duoc**. File nay:
  1. fit **logistic chinh quy (L2)** bang gradient batch tren **train** (80% cu nhat);
  2. **kiem dinh tren holdout** (20% moi nhat): base-rate, log-loss model vs log-loss cua
     "luon doan base-rate", % setup bi chan o nguong `LEARN_MIN_EDGE`;
  3. **LUOI AN TOAN**: neu model KHONG thang duoc base-rate tren holdout ⇒ ghi learner **TRUNG TINH**
     (`w = 0`, `b = logit(base_rate)`) ⇒ `edge ~ 0` ⇒ **khong bao gio chan oan**; co du lieu moi thi
     fit lai moi danh gia duoc edge.

Chi dung stdlib (hoi dong da quyet "khong them phu thuoc ngoai").
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import learner as L          # noqa: E402

FEATURES = tuple(L.FEATURES)
#: Nguong chan cua turbo_demo (phai khop `turbo_demo.LEARN_MIN_EDGE`).
LEARN_MIN_EDGE = -0.30
#: (B-079) Exit do kill-switch/quan ep buoc dong — KHONG phai ket qua cua setup.
#: Do that 07/12/2026 tren journal TESTNET: `FLATTEN` = 2352/3597 ban ghi CLOSE
#: (WR 45%, tong pnl -1077 USDT) ⇒ de chung vao fit la day learner hoc "cach bot chet".
#: (28/12, B-120) `NO_SL` = vua mo da dong vi san khong nhan lenh cat lo: cung khong phai loi cua setup.
EXCLUDE_EXIT_REASONS = frozenset({"FLATTEN", "NO_SL"})
DEFAULT_HOLDOUT = 0.2
DEFAULT_L2 = 0.01
DEFAULT_ITERS = 600
DEFAULT_LR = 0.5
DEFAULT_L2_GRID = (0.01, 0.05, 0.2, 0.5, 1.0, 2.0)
DEFAULT_K_GRID = (1, 3, 5, 10, len(FEATURES))
DEFAULT_WORKERS = max(1, min(8, os.cpu_count() or 4))
#: Duoi so lenh nay thi KHONG fit (khong du du lieu ⇒ giu trung tinh).
MIN_TRAIN = 80
#: (B-081) So ban `learner.json.bak-refit-<timestamp>` duoc giu lai moi lan `--write`.
BACKUP_KEEP_DEFAULT = 5
#: Gioi han an toan khi scale trong so theo `|r_mult|`.
R_WEIGHT_MIN = 0.25
R_WEIGHT_MAX = 3.0
R_SANITY_BAND = (-2.0, 6.0)


def _safe_float(val, default=None):
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def _resolve_r_mult(open_row: dict, close_row: dict, pnl: float) -> float:
    """Tinh R-multiple hop ly cho 1 lenh ghep cap (tranh B-031 `r` rac)."""
    cr = _safe_float(close_row.get("r"))
    rv = close_row.get("r_valid")
    entry = _safe_float(open_row.get("entry")) or _safe_float(close_row.get("entry"))
    sl = _safe_float(open_row.get("sl"))
    exit_p = _safe_float(close_row.get("exit_price"))
    d = 1.0 if str(open_row.get("direction") or close_row.get("direction") or "LONG").upper() == "LONG" else -1.0
    rpx = None
    if entry is not None and sl is not None and exit_p is not None and entry > 0 and sl > 0 and exit_p > 0 and entry != sl:
        cand = d * (exit_p - entry) / abs(entry - sl)
        if math.isfinite(cand):
            rpx = cand
    if cr is not None and rv is not False:
        if rpx is None or (R_SANITY_BAND[0] <= cr <= R_SANITY_BAND[1]):
            return cr
        if R_SANITY_BAND[0] <= rpx <= R_SANITY_BAND[1]:
            return rpx
        return cr
    if rpx is not None:
        return rpx
    if cr is not None:
        return cr
    return 1.0 if pnl > 0 else (-1.0 if pnl < 0 else 0.0)


def logit(p: float) -> float:
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))


def pair_trades_rich(
    journal: Path,
    *,
    exclude_reasons=EXCLUDE_EXIT_REASONS,
    stats: dict | None = None,
    respect_split: bool = True,
    skip_adopted: bool = True,
    deduct_legacy_fee: bool = True,
) -> list[dict]:
    """Ghep OPEN→CLOSE theo (pair, direction); tra list dict giau thong tin theo thoi gian.

    Moi phan tu gom: `feats`, `direction`, `pnl`, `exit_ts` (epoch giay), `entry_ts`,
    `r_mult`, `pair`, `reason`. Van ap dung bo loc `exclude_reasons` (B-079), bo `void`,
    bo pre-`.split_ts` (B-087), bo `ADOPT` va tru phi uoc luong B-085 cho ban ghi cu.
    """
    try:
        text = Path(journal).read_text(encoding="utf-8", errors="replace")
    except OSError:
        if stats is not None:
            stats["excluded"] = 0
            stats["void_skipped"] = 0
            stats["pre_split_skipped"] = 0
            stats["adopted_skipped"] = 0
            stats["fee_adjusted"] = 0
        return []

    split_ts = 0.0
    if respect_split:
        try:
            split_path = Path(journal).resolve().parent / ".split_ts"
            if split_path.is_file():
                split_ts = max(0.0, float(split_path.read_text(encoding="utf-8", errors="replace").strip()))
        except (OSError, ValueError):
            split_ts = 0.0

    drop = {str(r or "").upper() for r in (exclude_reasons or ())} - {""}
    n_drop = 0
    n_void_skipped = 0
    n_pre_split_skipped = 0
    n_adopted_skipped = 0
    n_fee_adjusted = 0

    opens = []
    closes = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            r = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(r, dict):
            continue
        if bool(r.get("void")):
            n_void_skipped += 1
            continue
        ev = r.get("event")
        if ev not in ("OPEN", "CLOSE"):
            continue
        ts_val = _safe_float(r.get("ts"))
        if split_ts > 0.0 and ts_val is not None and 0.0 < ts_val < split_ts:
            n_pre_split_skipped += 1
            continue
        if ev == "OPEN":
            if skip_adopted and (bool(r.get("adopted")) or str(r.get("reason") or "").upper() == "ADOPT"):
                n_adopted_skipped += 1
                continue
            opens.append(r)
        else:
            closes.append(r)

    by: dict = {}
    for o in sorted(opens, key=lambda r: float(_safe_float(r.get("ts"), 0.0) or 0.0)):
        by.setdefault((str(o.get("pair")), str(o.get("direction"))), []).append(o)
    used: set = set()
    out: list[dict] = []
    for c in sorted(closes, key=lambda r: float(_safe_float(r.get("ts"), 0.0) or 0.0)):
        k = (str(c.get("pair")), str(c.get("direction")))
        try:
            ts = float(c.get("ts"))
        except (TypeError, ValueError):
            continue
        cand = by.get(k) or []
        for i in range(len(cand) - 1, -1, -1):
            if float(_safe_float(cand[i].get("ts"), 0.0) or 0.0) <= ts and (k, i) not in used:
                used.add((k, i))
                o = cand[i]
                feats = o.get("feats")
                if str(c.get("reason") or "").upper() in drop:
                    n_drop += 1
                elif isinstance(feats, dict) and feats:
                    pnl = float(_safe_float(c.get("pnl"), 0.0) or 0.0)
                    c_adj = c
                    if deduct_legacy_fee and c.get("fee") is None and pnl != 0.0:
                        entry_px = _safe_float(c.get("entry")) or _safe_float(o.get("entry"))
                        qty_v = _safe_float(c.get("qty")) or _safe_float(o.get("qty"))
                        if entry_px is not None and qty_v is not None and entry_px > 0.0 and qty_v > 0.0:
                            fee_est = 0.001 * abs(entry_px * qty_v)
                            net_pnl = round(pnl - fee_est, 6)
                            c_adj = dict(c)
                            cr_val = _safe_float(c.get("r"))
                            if cr_val is not None:
                                c_adj["r"] = cr_val * (net_pnl / pnl)
                            pnl = net_pnl
                            n_fee_adjusted += 1
                    ets = _safe_float(o.get("ts"), ts)
                    out.append({
                        "feats": feats,
                        "direction": str(o.get("direction") or "LONG"),
                        "pnl": pnl,
                        "exit_ts": ts,
                        "entry_ts": float(ets if ets is not None else ts),
                        "r_mult": _resolve_r_mult(o, c_adj, pnl),
                        "pair": str(o.get("pair") or c.get("pair") or ""),
                        "reason": str(c.get("reason") or ""),
                    })
                break
    if stats is not None:
        stats["excluded"] = n_drop
        stats["void_skipped"] = n_void_skipped
        stats["pre_split_skipped"] = n_pre_split_skipped
        stats["adopted_skipped"] = n_adopted_skipped
        stats["fee_adjusted"] = n_fee_adjusted
    return out


def load_pairs(journal: Path, *, exclude_reasons=EXCLUDE_EXIT_REASONS,
               stats: dict | None = None) -> list:
    """Ghep OPEN→CLOSE theo (pair, direction); tra [(feats, direction, pnl)] theo thoi gian.

    (B-079) `exclude_reasons`: bo Cac lenh bi **ep buoc dong** (kill-switch `FLATTEN`) —
    chung khong phai ket qua cua setup va chiem phan lon journal (2352/3597 TESTNET), nen
    giu lai la day learner hoc theo cach bot dung. Truyen `()` de tai lap ket qua cu.
    `stats` (neu truyen dict) nhan dem `{"excluded": n}` de bao cao minh bach.
    """
    return [(it["feats"], it["direction"], it["pnl"])
            for it in pair_trades_rich(journal, exclude_reasons=exclude_reasons, stats=stats)]


def pair_trades(journal: Path, *, exclude_reasons=EXCLUDE_EXIT_REASONS,
                stats: dict | None = None) -> list:
    """Alias tuong thich nguoc cho `load_pairs`."""
    return load_pairs(journal, exclude_reasons=exclude_reasons, stats=stats)


def _extract_ts_r(sample) -> tuple[float | None, float | None]:
    if isinstance(sample, dict):
        ts = _safe_float(sample.get("exit_ts"))
        if ts is None:
            ts = _safe_float(sample.get("ts"))
        rm = _safe_float(sample.get("r_mult"))
        if rm is None:
            rm = _safe_float(sample.get("r"))
        return ts, rm
    if isinstance(sample, (tuple, list)):
        if len(sample) >= 4:
            return _safe_float(sample[2]), _safe_float(sample[3])
        if len(sample) == 3 and isinstance(sample[2], dict):
            return _extract_ts_r(sample[2])
    return None, None


def sample_weights(samples, *, half_life_days: float = 0.0,
                   r_weight: bool = False,
                   ref_ts: float | None = None) -> list[float]:
    """Tinh trong so nhan qua theo time-decay va (tuy chon) quy mo `|r_mult|`.

    - `half_life_days > 0`: `0.5 ** (max(0.0, ref_ts - exit_ts) / (half_life_days * 86400.0))`
      Neu `ref_ts is None`, dung `max(exit_ts)` trong `samples` (khong nhin tuong lai).
    - `r_weight=True`: nhan them he so duong an toan `clamp(|r_mult|, R_WEIGHT_MIN, R_WEIGHT_MAX)`.
    """
    items = list(samples or ())
    if not items:
        return []
    extracted = [_extract_ts_r(s) for s in items]
    hl = float(half_life_days or 0.0)
    if ref_ts is None:
        ts_vals = [t for t, _r in extracted if t is not None]
        ref = max(ts_vals) if ts_vals else 0.0
    else:
        ref = float(ref_ts)
    out: list[float] = []
    for ets, r_val in extracted:
        if hl > 0.0 and ets is not None:
            age = max(0.0, ref - ets)
            wt = 0.5 ** (age / (hl * 86400.0))
        else:
            wt = 1.0
        if r_weight and r_val is not None:
            wr = min(R_WEIGHT_MAX, max(R_WEIGHT_MIN, abs(r_val)))
        else:
            wr = 1.0
        out.append(float(wt * wr))
    return out


def _normalize_weights(rows: list, weights) -> tuple[list[float], float]:
    if weights is None:
        n = len(rows)
        return ([1.0] * n, float(max(n, 1)))
    ws_in = list(weights)
    if len(ws_in) != len(rows):
        raise ValueError("weights length (%d) != rows length (%d)" % (len(ws_in), len(rows)))
    ws = []
    for wi in ws_in:
        v = _safe_float(wi, 0.0)
        ws.append(max(0.0, float(v if v is not None else 0.0)))
    return ws, float(sum(ws))


def vector(feats: dict, direction: str) -> dict:
    """Doi dau features theo HUONG LENH (cung quy uoc voi `learner.update`/`edge`)."""
    if str(direction).upper() == "LONG":
        return {k: float(feats.get(k, 0.0) or 0.0) for k in FEATURES}
    return {k: -float(feats.get(k, 0.0) or 0.0) for k in FEATURES}



def fit(rows: list, *, l2: float = DEFAULT_L2, iters: int = DEFAULT_ITERS,
        lr: float = DEFAULT_LR, active_features=None, weights=None) -> dict:
    """Logistic regression (L2) bang gradient batch. Tra {w, b, loss}.

    Dung `.get(k, 0.0)` khi doc feature ⇒ chiu duoc vector THIEU khoa (test/du lieu cu).
    """
    active = tuple(active_features) if active_features is not None else FEATURES
    w = {k: 0.0 for k in FEATURES}
    b = 0.0
    ws, w_tot = _normalize_weights(rows, weights)
    if not rows or w_tot <= 0.0:
        return {"w": w, "b": b, "loss": 0.0}
    step = float(lr) / max(1.0, 1.0 + float(lr) * max(0.0, float(l2)))
    for _ in range(int(iters)):
        gw = {k: 0.0 for k in active}
        gb = 0.0
        for (f, y), wi in zip(rows, ws):
            if wi <= 0.0:
                continue
            p = sigmoid(b + sum(w[k] * f.get(k, 0.0) for k in active))
            err = wi * (y - p)
            for k in active:
                gw[k] += err * f.get(k, 0.0)
            gb += err
        for k in active:
            w[k] += step * (gw[k] / w_tot - l2 * w[k])
        b += step * (gb / w_tot)
    return {"w": w, "b": b, "loss": logloss(rows, w, b, weights=weights)}


def rank_features(rows: list, *, weights=None) -> list:
    """Xep hang FEATURES theo do tuong quan don bien tren tap `rows` (khong nhin holdout)."""
    if not rows:
        return list(FEATURES)
    ws, w_tot = _normalize_weights(rows, weights)
    if w_tot <= 0.0:
        return list(FEATURES)
    y_bar = sum(wi * y for (_f, y), wi in zip(rows, ws)) / w_tot
    scores = {}
    for k in FEATURES:
        cov = sum(wi * float(f.get(k, 0.0) or 0.0) * (y - y_bar)
                  for (f, y), wi in zip(rows, ws)) / w_tot
        scores[k] = abs(cov)
    return [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]


def tune_walk_forward(train: list, *, l2_grid=DEFAULT_L2_GRID, k_grid=DEFAULT_K_GRID,
                      iters: int = 250, lr: float = DEFAULT_LR,
                      workers: int = DEFAULT_WORKERS,
                      samples: list | None = None,
                      weights: list | None = None,
                      half_life_days: float = 0.0,
                      r_weight: bool = False) -> dict:
    """Quet da luong CPU (walk-forward 2 fold tren `train`) chon `(l2, top_k_features)` tot nhat."""
    n = len(train)
    if samples is not None and len(samples) != n:
        raise ValueError("samples length (%d) != train length (%d)" % (len(samples), n))
    if weights is not None and len(weights) != n:
        raise ValueError("weights length (%d) != train length (%d)" % (len(weights), n))

    hl = float(half_life_days or 0.0)

    def _fold_weights(end_idx: int):
        if samples is not None and (hl > 0.0 or r_weight):
            sub = samples[:end_idx]
            ts_vals = [t for t, _r in (_extract_ts_r(s) for s in sub) if t is not None]
            ref_fold = max(ts_vals) if ts_vals else 0.0
            return sample_weights(sub, half_life_days=hl, r_weight=r_weight, ref_ts=ref_fold)
        if weights is not None:
            return weights[:end_idx]
        return None

    if n < 30:
        fw = _fold_weights(n)
        m = fit(train, l2=DEFAULT_L2, iters=iters, lr=lr, weights=fw)
        return {**m, "best_l2": DEFAULT_L2, "best_k": len(FEATURES), "wf_logloss": m["loss"]}
    c1, c2 = int(n * 0.5), int(n * 0.75)
    fold_specs = [(train[:c1], train[c1:c2], _fold_weights(c1)),
                  (train[:c2], train[c2:], _fold_weights(c2))]
    folds = [(tr, va, fw) for tr, va, fw in fold_specs if tr and va]
    cands = [(float(l2), min(len(FEATURES), max(1, int(k))))
             for l2 in l2_grid for k in k_grid]

    def _eval_cand(cand: tuple) -> tuple:
        l2_v, k_v = cand
        tot, w_sum = 0.0, 0
        for tr_f, va_f, tr_w in folds:
            ranked_f = rank_features(tr_f, weights=tr_w)[:k_v]
            m_f = fit(tr_f, l2=l2_v, iters=iters, lr=lr, active_features=ranked_f, weights=tr_w)
            tot += logloss(va_f, m_f["w"], m_f["b"]) * len(va_f)
            w_sum += len(va_f)
        return (tot / max(1, w_sum), l2_v, k_v)

    max_w = max(1, min(int(workers or 1), len(cands)))
    if max_w > 1:
        with ThreadPoolExecutor(max_workers=max_w) as ex:
            scored = list(ex.map(_eval_cand, cands))
    else:
        scored = [_eval_cand(c) for c in cands]
    wf_loss, best_l2, best_k = min(scored, key=lambda x: (round(x[0], 6), -x[1], x[2]))
    final_w = _fold_weights(n)
    active = rank_features(train, weights=final_w)[:best_k]
    m_final = fit(train, l2=best_l2, iters=iters, lr=lr, active_features=active, weights=final_w)
    return {**m_final, "best_l2": best_l2, "best_k": best_k,
            "active_features": active, "wf_logloss": round(wf_loss, 4)}



def logloss(rows: list, w: dict, b: float, *, weights=None) -> float:
    """Log-loss trung binh (thap hon = doan tot hon)."""
    if not rows:
        return 0.0
    ws, w_tot = _normalize_weights(rows, weights)
    if w_tot <= 0.0:
        return 0.0
    tot = 0.0
    for (f, y), wi in zip(rows, ws):
        if wi <= 0.0:
            continue
        p = sigmoid(b + sum(w.get(k, 0.0) * f.get(k, 0.0) for k in FEATURES))
        tot -= wi * (y * math.log(max(p, 1e-9)) + (1 - y) * math.log(max(1 - p, 1e-9)))
    return tot / w_tot


def edge_of(f: dict, w: dict, b: float) -> float:
    """Giong `learner.OnlineLearner.edge`: (p - 0.5) * 2, khoang (-1, +1)."""
    return (sigmoid(b + sum(w.get(k, 0.0) * f.get(k, 0.0) for k in FEATURES)) - 0.5) * 2.0



def w_norm(w: dict) -> float:
    """Chuan L2 cua trong so — "độ lớn" cua model. (B-080) dung lam moc do drift."""
    return round(math.sqrt(sum(float(v) ** 2 for v in (w or {}).values())), 6)


def backup_learner(lp: Path, *, keep: int = BACKUP_KEEP_DEFAULT) -> dict:
    """(B-081) Backup **co timestamp** — chay `--write` nhieu lan khong duoc xoa duong lui.

    Do that 07/12/2026: hai lan `--write` trong cung buoi, `learner.json.bak-refit` bi ghi
    de ⇒ ban dau (b=0.4182/n=799 = trong so drift da sinh 1897 `BLOCKED_LEARN`) mat han ⇒
    khong con cach nao do phan chung "lenh bi gate chan co phai lenh lo khong". LIVE cung bi
    vay tu 28/10 (file `.bak-refit` cua LIVE mang dau 28/10 13:29 = sau lan refit thu nhat,
    khong phai truoc refit).
    """
    stem = str(lp) + ".bak-refit-" + time.strftime("%y%m%d-%H%M%S")
    timed = Path(stem)
    i = 1
    while timed.exists():          # hai lan trong cung giay thi KHONG duoc de-trung nhau
        timed = Path("%s+%d" % (stem, i))
        i += 1
    shutil.copy2(lp, timed)
    out: dict = {"timed": str(timed), "legacy_created": None, "pruned": [],
                 "keep": int(keep or 0)}
    legacy = Path(str(lp) + ".bak-refit")
    if not legacy.exists():
        # tuong thich voi tai lieu cu (OPERATIONS.md ghi "backup .bak-refit"); neu da co thi
        # DE YEN — no la duong lui cua lan dau tien, khong phai noi ghi de lap lai.
        shutil.copy2(lp, legacy)
        out["legacy_created"] = str(legacy)
    if keep and int(keep) > 0:
        olds = sorted(Path(lp).parent.glob(Path(lp).name + ".bak-refit-[0-9]*"),
                      key=lambda p: p.name, reverse=True)[int(keep):]
        for p in olds:
            try:
                p.unlink()
                out["pruned"].append(str(p))
            except OSError:
                pass
    return out


def refit_one(name: str, base: Path, *, holdout: float = DEFAULT_HOLDOUT,
              l2: float = DEFAULT_L2, iters: int = DEFAULT_ITERS, lr: float = DEFAULT_LR,
              min_train: int = MIN_TRAIN, write: bool = False,
              tune: bool = False, workers: int = DEFAULT_WORKERS,
              exclude_reasons=EXCLUDE_EXIT_REASONS,
              keep_backups: int = BACKUP_KEEP_DEFAULT,
              half_life_days: float = 0.0,
              r_weight: bool = False) -> dict:
    """Fit + kiem dinh 1 instance. Tra bao cao (chi ghi khi `write=True`)."""
    st: dict = {}
    prs_rich = pair_trades_rich(Path(base) / "logs" / "journal.jsonl",
                                exclude_reasons=exclude_reasons, stats=st)
    rows = [(vector(it["feats"], it["direction"]), 1.0 if it["pnl"] > 0 else 0.0)
            for it in prs_rich]
    n = len(rows)
    cut = int(n * (1.0 - float(holdout)))
    train, test = rows[:cut], rows[cut:]
    train_rich, test_rich = prs_rich[:cut], prs_rich[cut:]
    hl = float(half_life_days or 0.0)
    rw = bool(r_weight)
    rep = {"name": name, "n": n, "n_train": len(train), "n_test": len(test),
           "n_excluded": int(st.get("excluded") or 0),
           "excluded_reasons": sorted(str(r).upper() for r in (exclude_reasons or ())),
           "base_rate_train": 0.0, "base_rate_test": 0.0, "neutral": False, "written": "",
           "backup": None, "half_life_days": hl, "r_weight": rw,
           "blocked_avg_r": None, "allowed_avg_r": None,
           "n_blocked_test": 0, "n_allowed_test": 0}
    if n < int(min_train) or not test:
        rep["reason"] = "chi co %d lenh (< %d) ⇒ KHONG fit, giu trung tinh" % (n, min_train)
        w, b = {k: 0.0 for k in FEATURES}, 0.0
        rep["neutral"] = True
    else:
        base_tr = sum(y for _f, y in train) / len(train)
        base_te = sum(y for _f, y in test) / len(test)
        rep["base_rate_train"], rep["base_rate_test"] = round(base_tr, 4), round(base_te, 4)
        if tune:
            m = tune_walk_forward(train, iters=min(int(iters), 250), lr=lr, workers=workers,
                                  samples=train_rich, half_life_days=hl, r_weight=rw)
            rep["best_l2"] = m.get("best_l2", l2)
            rep["best_k"] = m.get("best_k", len(FEATURES))
            min_gain = 0.002
        else:
            train_w = None
            if hl > 0.0 or rw:
                ref_train = max((it["exit_ts"] for it in train_rich), default=0.0)
                train_w = sample_weights(train_rich, half_life_days=hl, r_weight=rw, ref_ts=ref_train)
            m = fit(train, l2=l2, iters=iters, lr=lr, weights=train_w)
            rep["best_l2"] = l2
            rep["best_k"] = len(FEATURES)
            min_gain = 0.0
        w, b = m["w"], m["b"]
        ll_model, ll_base = logloss(test, w, b), logloss(test, {}, logit(base_tr))
        if ll_model >= ll_base - min_gain:
            # LUOI AN TOAN: khong thang duoc "luon doan base-rate" ⇒ TRUNG TINH, khong chan ai.
            w, b = {k: 0.0 for k in FEATURES}, logit(base_tr)
            rep["neutral"] = True
            rep["reason"] = ("model KHONG thang base-rate tren holdout (%.4f >= %.4f) ⇒ "
                             "learner TRUNG TINH (khong chan)" % (ll_model, ll_base))
        # (28/10) Bao cao PHAI mo ta model SE DUOC GHI (sau khi da ap luoi an toan) — neu khong
        # thi bao "chan 4%" trong khi thuc te ghi learner trung tinh (khong chan gi) ⇒ sai lech.
        edges_raw = [edge_of(f, w, b) for f, _y in test]
        edges = sorted(edges_raw)
        blocked_rs = [it["r_mult"] for e, it in zip(edges_raw, test_rich) if e < LEARN_MIN_EDGE]
        allowed_rs = [it["r_mult"] for e, it in zip(edges_raw, test_rich) if e >= LEARN_MIN_EDGE]
        rep.update({
            "logloss_model": round(ll_model, 4),
            "logloss_base": round(ll_base, 4),
            "edge_median_test": round(edges[len(edges) // 2], 3),
            "blocked_pct_test": round(100.0 * len(blocked_rs) / len(edges_raw), 1),
            "blocked_avg_r": round(sum(blocked_rs) / len(blocked_rs), 4) if blocked_rs else None,
            "allowed_avg_r": round(sum(allowed_rs) / len(allowed_rs), 4) if allowed_rs else None,
            "n_blocked_test": len(blocked_rs),
            "n_allowed_test": len(allowed_rs),
        })
    if write:
        lp = Path(base) / "logs" / "learner.json"
        if lp.exists():
            rep["backup"] = backup_learner(lp, keep=keep_backups)
        data = {"w": {k: round(float(v), 6) for k, v in w.items()},
                "b": round(float(b), 6), "n": int(rep.get("n_train") or 0),
                "ts": time.time(),
                # (B-080) `w_norm` + `n_at_refit` = MOC de `learner.OnlineLearner.refit_drift()`
                # biet trong so HIEN TAI co con la model da kiem dinh holdout nua khong.
                # Ban cu chi luu `neutral` ⇒ LIVE 07/12 mang `refit.neutral=true` nhung
                # 16/20 trong so ≠ 0 (SGD da dung lại model khác sau refit) ⇒ bang chung gia.
                "refit": {"neutral": bool(rep["neutral"]), "holdout": float(holdout),
                          "min_edge": round(float(rep.get("min_edge", LEARN_MIN_EDGE)), 4),
                          "edge_calibrated": bool(rep.get("edge_calibrated", False)),
                          "logloss_model": rep.get("logloss_model"),
                          "logloss_base": rep.get("logloss_base"),
                          "best_l2": rep.get("best_l2"),
                          "best_k": rep.get("best_k"),
                          "half_life_days": hl,
                          "r_weight": rw,
                          "w_norm": w_norm(w),
                          "n_at_refit": int(rep.get("n_train") or 0),
                          "excluded_reasons": rep.get("excluded_reasons") or [],
                          "ts": time.time()}}
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
        rep["written"] = str(lp)
    return rep


def live_dir() -> Path:
    """Thu muc instance LIVE (giong cac tool khac trong repo)."""
    try:
        import backup as BK
        return Path(BK.LIVE_DIR)
    except Exception:  # noqa: BLE001
        return ROOT.parent / "atb-live"


def print_report(reps: list) -> None:
    print("=== DUNG LAI LEARNER (fit offline + kiem dinh holdout) | %s ==="
          % time.strftime("%Y-%m-%d %H:%M:%S"))
    for r in reps:
        print("  %s: %d lenh (train %d / test %d)"
              % (r["name"], r["n"], r["n_train"], r["n_test"]))
        if r.get("n_excluded"):
            print("     (B-079) loai %d lenh bi ep dong: %s"
                  % (r["n_excluded"], ",".join(r.get("excluded_reasons") or [])))
        if r.get("base_rate_train"):
            print("     WIN thuc te: train %.0f%% | holdout %.0f%%"
                  % (100 * r["base_rate_train"], 100 * r["base_rate_test"]))
        if r.get("logloss_model") is not None:
            print("     log-loss holdout: model %.4f vs base-rate %.4f ⇒ %s"
                  % (r["logloss_model"], r["logloss_base"],
                     "model THANG" if not r["neutral"] else "KHONG thang ⇒ TRUNG TINH"))
            print("     edge trung vi holdout %.3f | %s%% setup bi chan o nguong %.2f"
                  % (r["edge_median_test"], r["blocked_pct_test"], LEARN_MIN_EDGE))
            if r.get("blocked_avg_r") is not None or r.get("allowed_avg_r") is not None:
                b_txt = "%.3fR" % r["blocked_avg_r"] if r.get("blocked_avg_r") is not None else "n/a"
                a_txt = "%.3fR" % r["allowed_avg_r"] if r.get("allowed_avg_r") is not None else "n/a"
                print("     holdout avgR: blocked %s (%d) | allowed %s (%d)"
                      % (b_txt, r.get("n_blocked_test") or 0, a_txt, r.get("n_allowed_test") or 0))
        if r.get("reason"):
            print("     => %s" % r["reason"])
        if r["written"]:
            bk = (r.get("backup") or {}).get("timed") or ".bak-refit"
            print("     da ghi: %s (backup: %s)" % (r["written"], bk))
            pruned = (r.get("backup") or {}).get("pruned") or []
            if pruned:
                print("        (B-081) don %d ban backup cu hon (giu %d ban moi nhat)"
                      % (len(pruned), (r.get("backup") or {}).get("keep") or 0))
    if not any(r["written"] for r in reps):
        print("  (chua ghi gi — them `--write` de ap dung)")


def main(argv=None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="Dung lai learner: fit offline + kiem dinh holdout")
    ap.add_argument("--target", choices=("both", "testnet", "live"), default="both")
    ap.add_argument("--holdout", type=float, default=DEFAULT_HOLDOUT)
    ap.add_argument("--l2", type=float, default=DEFAULT_L2)
    ap.add_argument("--iters", type=int, default=DEFAULT_ITERS)
    ap.add_argument("--lr", type=float, default=DEFAULT_LR)
    ap.add_argument("--min-train", type=int, default=MIN_TRAIN)
    ap.add_argument("--tune", action="store_true",
                    help="quet da luong CPU (walk-forward L2 + top-K feature) tren tap train")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                    help="so luong CPU cho --tune (mac dinh %d)" % DEFAULT_WORKERS)
    ap.add_argument("--write", action="store_true", help="ghi logs/learner.json (co backup)")
    ap.add_argument("--keep-backups", type=int, default=BACKUP_KEEP_DEFAULT,
                    help="so ban backup co timestamp duoc giu lai (B-081, 0 = giu het)")
    ap.add_argument("--exclude-reasons", default=",".join(sorted(EXCLUDE_EXIT_REASONS)),
                    help="exit reason bi loai khoi tap train (B-079, mac dinh: FLATTEN; "
                         "rong = giu lai tat ca)")
    ap.add_argument("--half-life-days", type=float, default=0.0,
                    help="nua chu ky suy giam theo thoi gian (ngay; <=0 = tat)")
    ap.add_argument("--r-weight", action="store_true",
                    help="nhan trong so mau theo quy mo |r_mult| (da chan tren/duoi an toan)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    drop = tuple(r.strip().upper() for r in str(args.exclude_reasons or "").split(",")
                 if r.strip())
    dirs = {"TESTNET": ROOT, "LIVE": live_dir()}
    if args.target == "testnet":
        dirs = {"TESTNET": ROOT}
    elif args.target == "live":
        dirs = {"LIVE": live_dir()}
    reps = [refit_one(n, b, holdout=args.holdout, l2=args.l2, iters=args.iters, lr=args.lr,
                      min_train=args.min_train, write=args.write,
                      tune=args.tune, workers=args.workers,
                      exclude_reasons=drop, keep_backups=args.keep_backups,
                      half_life_days=args.half_life_days, r_weight=args.r_weight) for n, b in dirs.items()]
    if args.json:
        print(json.dumps(reps, ensure_ascii=False, indent=1, allow_nan=False))
    else:
        print_report(reps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
