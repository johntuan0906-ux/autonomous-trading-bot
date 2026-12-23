"""Helper Windows: chay tien trinh con KHONG hien cua so console.

Vi sao can: bot chay duoi `pythonw.exe` (KHONG co console). Moi tien trinh con
ma Windows spawn tu mot tien trinh khong-console se **TU MO mot cua so console
moi** -> nguoi dung thay cua so den nhay len giua man hinh (da gap that 12/10:
`git.exe` pop-up moi 30 phut vi `state_sync.py` chay `git commit/push` tu
supervisor, va `taskkill/tasklist` cua watchdog).

Cach dung:

    import winproc
    subprocess.run(["git", "status"], **winproc.hide_kwargs())

`hide_kwargs()` tra {} tren OS khac Windows nen goi o dau cung an toan.
"""
from __future__ import annotations

import subprocess
import sys

#: Co Windows "khong tao console" (0x08000000). Lay tu subprocess neu co.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def hide_kwargs() -> dict:
    """kwargs bo sung cho `subprocess.run/Popen` de con KHONG hien cua so.

    - `creationflags=CREATE_NO_WINDOW`: khong cap console moi cho tien trinh con.
    - `startupinfo` voi `SW_HIDE`: ep cua so con an (phong khi con tu mo cua so
      rieng, vd `cmd.exe` ben trong).
    """
    if sys.platform != "win32":
        return {}
    kw: dict = {"creationflags": CREATE_NO_WINDOW}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kw["startupinfo"] = si
    except Exception:  # noqa: BLE001  (nen tang khong ho tro)
        pass
    return kw


def run_hidden(cmd: list, **kwargs):
    """`subprocess.run` + an cua so. Moi tham so khac truyen nguyen."""
    return subprocess.run(cmd, **hide_kwargs(), **kwargs)


def popen_hidden(cmd: list, **kwargs):
    """`subprocess.Popen` + an cua so."""
    return subprocess.Popen(cmd, **hide_kwargs(), **kwargs)


def run_tree(
    cmd: list,
    timeout: float,
    cwd=None,
    env=None,
    *,
    popen_fn=None,
    kill_fn=None,
    platform: str | None = None,
) -> tuple[int, str, str]:
    """Chay lenh ngoai; khi timeout -> kill CA CAY tien trinh (PID tu spawn, khong /IM).

    Tranh treo `communicate()` do tien trinh chau giu pipe stdout/stderr tren Windows
    (hoc tu `cline/cline` `subprocess-runner.ts`, `ATB-P0-01`).
    """
    spawn = popen_fn or subprocess.Popen
    proc = spawn(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
        **hide_kwargs(),
    )
    try:
        out, err = proc.communicate(timeout=timeout)
        return int(proc.returncode or 0), out or "", err or ""
    except subprocess.TimeoutExpired:
        plat = platform if platform is not None else sys.platform
        if kill_fn is not None:
            try:
                kill_fn(proc.pid)
            except Exception:  # noqa: BLE001
                pass
        elif plat == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    **hide_kwargs(),
                )
            except Exception:  # noqa: BLE001
                pass
        else:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.communicate(timeout=2.0)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        raise subprocess.TimeoutExpired(cmd, timeout)
