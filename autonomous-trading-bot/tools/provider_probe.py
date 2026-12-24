"""Do model hoi dong qua CLI cua Copilot / Qwen (chay headless, co phan loai loi).

    python tools/provider_probe.py --copilot auto
    python tools/provider_probe.py --qwen
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:                      # doc .env (COPILOT_GITHUB_TOKEN, AGENT_COPILOT_*) nhu runtime
    from dotenv import load_dotenv  # type: ignore
    load_dotenv(ROOT / ".env")
except Exception:  # noqa: BLE001
    pass


def copilot_cmd(model: str, prompt: str, env: dict | None = None) -> list:
    """Ghep lenh Copilot CLI cho 1 model (ham THUAN TUY, test duoc).

    `{prompt}` phai la MOT doi so — tach theo khoang trang se lam CLI hieu sai
    ("Invalid command format. It looks like your prompt was not quoted").
    """
    import os
    env = env if env is not None else os.environ
    bin_ = env.get("AGENT_COPILOT_BIN", "copilot")
    args = env.get("AGENT_COPILOT_ARGS", "-p {prompt}")
    parts = [prompt if a == "{prompt}" else a for a in args.split()]
    if not any(a in ("--model", "-m") for a in parts):
        parts += ["--model", model]
    return bin_.split() + parts


def probe_copilot(model: str, prompt: str = "Tra loi dung mot tu: OK",
                  timeout: float = 150.0) -> tuple:
    """Goi Copilot CLI voi 1 model -> (model, ma_phan_loai, giay, thong_bao)."""
    import subprocess
    t0 = time.time()
    try:
        r = subprocess.run(copilot_cmd(model, prompt), capture_output=True, text=True,
                           timeout=timeout)
        txt = ((r.stdout or "") + " " + (r.stderr or "")).strip().replace("\n", " ")
        from agents import classify_provider_error
        return (model, classify_provider_error(r.returncode, txt),
                "%.0fs" % (time.time() - t0), txt[:100])
    except Exception as e:  # noqa: BLE001
        return (model, "ERR", "%.0fs" % (time.time() - t0), str(e)[:100])


def write_probe_cache(rows: list, path: str | None = None,
                      now: float | None = None) -> str:
    """Ghi ket qua do (rows cua `probe_copilot`) -> `logs/model_probe.json`.

    (12/11, B-052) Day la CACH hoi dong biet "goi Copilot da nang chua": `agents._council_models`
    doc cache nay (`agents.read_probe_cache`) va tu them candidate nao co `code == "OK"`.
    Nho vay nguoi van hanh KHONG phai sua `.env` / restart khi doi goi.
    """
    import json
    import os
    p = path or os.path.join(ROOT, "logs", "model_probe.json")
    results = {}
    for row in rows:
        mid, code = str(row[0]), str(row[1])
        results[mid] = {"code": code, "secs": row[2] if len(row) > 2 else ""}
    data = {"probed_at": float(now if now is not None else time.time()),
            "results": results}
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)          # ghi nguyen tu: hoi dong khong bao gio doc file do dang
    return p


def qwen_cmd(prompt: str, model: str = "", env: dict | None = None) -> list:
    """Lenh Qwen Code CLI headless cho 1 model (ham THUAN TUY, test duoc)."""
    import os
    env = env if env is not None else os.environ
    base = (env.get("AGENT_QWEN_BIN", "qwen") or "qwen").split()
    args = (env.get("AGENT_QWEN_ARGS", "-p {prompt}") or "-p {prompt}").split()
    parts = [prompt if a == "{prompt}" else a for a in args]
    if model and not any(a in ("--model", "-m") for a in parts):
        parts += ["-m", model]
    return base + parts


def probe_qwen(model: str, prompt: str = "Tra loi dung mot tu: OK",
               timeout: float = 150.0) -> tuple:
    """Goi Qwen CLI voi 1 model -> (model, ma_phan_loai, giay, thong_bao)."""
    import subprocess
    t0 = time.time()
    try:
        r = subprocess.run(qwen_cmd(prompt, model), capture_output=True, text=True,
                           timeout=timeout)
        txt = ((r.stdout or "") + " " + (r.stderr or "")).strip().replace("\n", " ")
        from agents import classify_provider_error
        return (model, classify_provider_error(r.returncode, txt),
                "%.0fs" % (time.time() - t0), txt[:100])
    except Exception as e:  # noqa: BLE001
        return (model, "ERR", "%.0fs" % (time.time() - t0), str(e)[:100])


def probe_gemini(model: str, *, timeout: float = 45.0, provider=None,
                 env: dict | None = None) -> tuple:
    """Probe Google Gemini OpenAI-compatible route with a JSON council prompt."""
    import os
    from agents import (
        GEMINI_OPENAI_BASE_URL,
        GeminiApiProvider,
        _redact_secrets,
        classify_provider_error,
        parse_decision,
    )
    e = env if env is not None else os.environ
    t0 = time.time()
    use_adc = str(e.get("GEMINI_USE_ADC", "false")).strip().lower() in ("1", "true", "yes", "on")
    key = str(e.get("GEMINI_API_KEY", "") or e.get("GOOGLE_API_KEY", "") or "").strip()
    base = str(e.get("GEMINI_BASE_URL", GEMINI_OPENAI_BASE_URL) or GEMINI_OPENAI_BASE_URL).strip()
    eff = str(e.get("GEMINI_REASONING_EFFORT", "low") or "low").strip()
    try:
        max_tok = int(e.get("GEMINI_MAX_TOKENS", "1024") or 1024)
    except (TypeError, ValueError):
        max_tok = 1024
    sys_prompt = ("You are a deterministic trading council reviewer. "
                  "Reply ONLY with valid JSON matching the schema.")
    usr_prompt = ('Return exactly: {"action":"ALLOW","confidence":0.5,'
                  '"reasons":["ok"],"risk_flags":[]}')
    try:
        p = provider or GeminiApiProvider(
            model=model, api_key=key, base_url=base,
            max_tokens=max_tok, reasoning_effort=eff, use_adc=use_adc)
        res = p.complete(sys_prompt, usr_prompt, timeout=timeout)
        txt = str((res or {}).get("text") or "").strip()
        dec = parse_decision(txt)
        code = "OK" if dec.get("parse") == "ok" else "ERR"
        info = _redact_secrets(
            "parse=%s action=%s mode=%s | %s"
            % (dec.get("parse"), dec.get("action"),
               getattr(p, "json_mode_used", "?"), txt.replace("\n", " ")[:80]))
        return (model, code, "%.1fs" % (time.time() - t0), info)
    except Exception as ex:  # noqa: BLE001
        msg = _redact_secrets(str(ex)).replace("\n", " ")
        code = classify_provider_error(1, msg)
        return (model, code, "%.1fs" % (time.time() - t0), msg[:120])


def probe_antigravity(model: str, *, timeout: float = 60.0, provider=None,
                      env: dict | None = None) -> tuple:
    """Probe Antigravity CLI (`agy`) route with a deterministic JSON council vote prompt."""
    import os
    from agents import (
        AntigravityCliProvider,
        _redact_secrets,
        classify_provider_error,
        parse_decision,
    )
    e = env if env is not None else os.environ
    t0 = time.time()
    bin_path = str(e.get("AGENT_ANTIGRAVITY_BIN", "agy") or "agy").strip()
    sys_prompt = ("You are a deterministic trading council reviewer. "
                  "Reply ONLY with valid JSON matching the schema.")
    usr_prompt = ('Return exactly: {"action":"ALLOW","confidence":0.6,'
                  '"reasons":["ok"],"risk_flags":[]}')
    try:
        p = provider or AntigravityCliProvider(model=model, bin_path=bin_path)
        res = p.complete(sys_prompt, usr_prompt, timeout=timeout)
        txt = str((res or {}).get("text") or "").strip()
        dec = parse_decision(txt)
        code = "OK" if dec.get("parse") == "ok" else "ERR"
        info = _redact_secrets(
            "parse=%s action=%s conf=%s | %s"
            % (dec.get("parse"), dec.get("action"), dec.get("confidence"),
               txt.replace("\n", " ")[:80]))
        return (model, code, "%.1fs" % (time.time() - t0), info)
    except Exception as ex:  # noqa: BLE001
        msg = _redact_secrets(str(ex)).replace("\n", " ")
        code = classify_provider_error(1, msg)
        return (model, code, "%.1fs" % (time.time() - t0), msg[:120])


def main(argv: list | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv[1:])
    if "--copilot" in argv:
        argv.remove("--copilot")
        write = "--no-cache" not in argv
        if "--no-cache" in argv:
            argv.remove("--no-cache")
        import os
        if "--candidates" in argv:          # do dung danh sach du phong trong `.env`
            argv.remove("--candidates")
            raw = [os.environ.get("AGENT_COUNCIL_MODELS_CANDIDATES", "")]
        else:
            raw = argv or [os.environ.get("AGENT_COUNCIL_MODELS", "")]
        models = [m.strip() for item in raw for m in str(item).split(",") if m.strip()]
        models = models or ["auto"]
        t0 = time.time()
        rows = [probe_copilot(m) for m in models]
        ok = []
        for mid, code, secs, info in rows:
            print("%-24s -> %-12s %-6s %s" % (mid, code, secs, info))
            if code == "OK":
                ok.append(mid)
        print("\nDUNG DUOC (%d/%d) sau %.0fs: %s"
              % (len(ok), len(models), time.time() - t0, ",".join(ok) or "(khong co)"))
        if write:
            p = write_probe_cache(rows)
            print("Da ghi cache: %s (%d model) -> hoi dong tu them model OK o lan do sau."
                  % (p, len(rows)))
        if not ok:
            print("Goi y: dat AGENT_COUNCIL_MODELS=auto (tai khoan nay chi cho 'auto').")
        return 0 if ok else 1
    if "--qwen" in argv:
        argv.remove("--qwen")
        models = [m.strip() for m in argv if m.strip()] or [""]
        t0 = time.time()
        for mid in models:
            m, code, secs, info = probe_qwen(mid)
            print("%-28s -> %-12s %-6s %s" % (mid or "(mac dinh)", code, secs, info))
        print("\nQwen CLI: %.0fs. `PAYMENT` = gateway het credit; `MODEL_GATED` = ten model"
              " sai dinh dang `openai/<id>` (id KHONG duoc chua dau '/')."
              % (time.time() - t0))
        return 0
    if "--gemini" in argv:
        argv.remove("--gemini")
        import os
        raw = argv or [os.environ.get("AGENT_COUNCIL_GEMINI", "") or "gemini-2.5-flash"]
        models = [m.strip() for item in raw for m in str(item).split(",") if m.strip()]
        t0 = time.time()
        ok = 0
        for mid in models:
            m, code, secs, info = probe_gemini(mid)
            print("%-28s -> %-12s %-6s %s" % (m, code, secs, info))
            if code == "OK":
                ok += 1
        print("\nGemini API (%d/%d OK) sau %.1fs. `AUTH` = thieu/sai GEMINI_API_KEY; "
              "`PAYMENT`/`QUOTA` = het credit/han muc." % (ok, len(models), time.time() - t0))
        return 0 if ok else 1
    if "--antigravity" in argv:
        argv.remove("--antigravity")
        import os
        raw = argv or [os.environ.get("AGENT_COUNCIL_ANTIGRAVITY", "") or "gemini-4-hydrogen-low"]
        models = [m.strip() for item in raw for m in str(item).split(",") if m.strip()]
        t0 = time.time()
        ok = 0
        for mid in models:
            m, code, secs, info = probe_antigravity(mid)
            print("%-28s -> %-12s %-6s %s" % (m, code, secs, info))
            if code == "OK":
                ok += 1
        print("\nAntigravity CLI (%d/%d OK) sau %.1fs." % (ok, len(models), time.time() - t0))
        return 0 if ok else 1
    print("Dung: --copilot <model,...> [--no-cache] [--candidates] | --qwen [model ...] | --gemini [model ...] | --antigravity [model ...]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
