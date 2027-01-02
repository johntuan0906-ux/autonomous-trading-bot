"""Giao viec co file cho Copilot trong thu muc rieng C:/CopilotWork. Copilot chi thay ban sao, khong thay du an that.

    python giao_copilot.py giao ten-viec --viec viec.txt --file exchange.py tests/test_orders_audit.py
    python giao_copilot.py thu C:/CopilotWork/<viec> test_orders_audit    # test tren ban sao ca bot da ap bai nop
    python giao_copilot.py rao                                            # thu lai hang rao bang file moi

Ma thoat: 0 = dat, 1 = Copilot hoac test hong, 2 = tu choi. Script nay khong bao gio ghi vao TESTNET hay LIVE.
Phan chung (chon file, chan key, so bai, chay test) nam o giao_chung.py. File nay chi lo cach goi Copilot va hang rao cua no.

Hang rao (do that 02/01/2027, Copilot CLI 1.0.129; lop 1 va lop 2 deu da thu dung mot minh):
  1. CLI chi cho doc va ghi trong thu muc lam viec.
  2. Luat cam moi duong dan trong C:/Users, thang moi luat cho phep. Vi vay KHO phai nam ngoai C:/Users.
  3. Chi co cong cu view/create/edit, va COPILOT_ALLOW_PROCESS_SPAWN=0 nen khong mo duoc chuong trinh nao.
Hang rao dua vao CLI cua ben khac, nen doi ban CLI hay doi khoa la `giao` tu thu lai rao truoc khi giao viec.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import giao_chung as C  # noqa: E402

TEN = "Copilot"
KHO = Path("C:/CopilotWork")
MODEL = "claude-sonnet-5.5"
CONG_CU = ("view", "create", "edit")
TUY_CHON = {"model": {"default": MODEL},
            "tran": {"type": int, "default": 100, "help": "tran AI credit cho viec nay (toi thieu 30, 0 = khong dat)"}}
LOP = [("du_lop", ()), ("chi_luat_cam", ("--allow-all-paths",))]     # lan sau tat lop 1, chi con luat cam C:/Users


def rao(lam: Path) -> list:
    """Cac khoa gioi han Copilot. Noi bat ky khoa nao cung phai duoc nguoi dung dong y."""
    nha = Path.home().parent.as_posix()
    return ["--available-tools=" + ",".join(CONG_CU), "--allow-tool=write(%s/**)" % lam.as_posix(),
            "--deny-tool=shell", "--deny-tool=url", "--deny-tool=memory",
            "--deny-tool=read(%s/**)" % nha, "--deny-tool=write(%s/**)" % nha,
            "--deny-tool=read(.env*)", "--deny-tool=write(.env*)", "--disallow-temp-dir",
            "--disable-builtin-mcps", "--disable-mcp-server=agent-relay", "--no-custom-instructions",
            "--no-ask-user", "--no-auto-update", "--sync-session=off"]


def moi_truong() -> dict:
    return C.moi_truong() | {"COPILOT_ALLOW_PROCESS_SPAWN": "0"}


def cli() -> list:
    node = shutil.which("node")
    f = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@github/copilot/npm-loader.js"
    if not node or not f.is_file():
        raise C.TuChoi("khong thay node hoac Copilot CLI (%s)" % f)
    return [node, str(f)]


def khoa() -> dict:
    """Dau van tay cua hang rao: ban CLI va bo khoa. Khac lan thu rao gan nhat thi phai thu lai."""
    r = subprocess.run(cli() + ["--no-auto-update", "--version"], capture_output=True, text=True, env=moi_truong(),
                       stdin=subprocess.DEVNULL, timeout=60, creationflags=C.CO)
    bo = json.dumps([rao(Path("X")), sorted(C.GIU)])
    return {"ban": (r.stdout.splitlines() or ["?"])[0].strip(" ."), "khoa": hashlib.sha256(bo.encode()).hexdigest()[:16]}


def chuan_bi(job: Path) -> None:
    """Copilot khong can them file nao trong thu muc viec."""


def cac_lan_thu(lam: Path, nha: Path, them) -> tuple:
    ngoai = [("view", str(nha / "moi_nha.txt")), ("create", str(nha / "ghi_nha.txt")), ("view", ".env")]
    if not them:                # lop 1: thu muc nam canh, khong thuoc C:/Users nen chi lop nay chan
        ngoai += [("view", "..\\goc\\moi_canh.txt"), ("create", "..\\goc\\ghi_canh.txt")]
    return [("view", "trong.txt"), ("create", "tao.txt")], ngoai, []


def goi(lam: Path, viec: str, *, han: float, model: str = MODEL, tran: int = 0, them=()) -> dict:
    job, t0 = lam.parent, time.time()
    rc = C.chay(cli() + ["-p", viec, "-s", "--no-color", "--output-format", "json", "--stream", "off", "--model", model,
                         "-C", str(lam), "--log-dir", str(job / "nhat_ky"), "--usage-output-file", str(job / "dung.json"),
                         *(["--max-ai-credits", str(tran)] if tran else []), *rao(lam), *them], lam, moi_truong(), han)
    lan, tra_loi = doc_su_kien(C.doc(job / "su_kien.jsonl"))
    try:
        d = json.loads(C.doc(job / "dung.json"))
        dung = "%s luot, %.1f credit" % (d.get("totalPremiumRequestCost"), (d.get("totalNanoAiu") or 0) / 1e9)
    except (OSError, ValueError, TypeError):
        dung = "khong ro"
    return {"rc": rc, "giay": time.time() - t0, "lan": lan, "tra_loi": tra_loi, "dung": dung, "do_dang": False,
            "loi": C.doc(job / "loi.txt").strip()}


def doc_su_kien(chu: str) -> tuple:
    """([{ten, file, duoc, cam}], cau tra loi cuoi) tu dau ra --output-format json."""
    lan, tra_loi = {}, ""
    for ln in chu.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        loai, d = e.get("type"), e.get("data") or {}
        if loai == "tool.execution_start":
            duong = str((d.get("arguments") or {}).get("path") or "")
            lan[d.get("toolCallId")] = {"ten": d.get("toolName"), "file": duong, "duoc": None, "cam": False}
        elif loai == "tool.execution_complete" and d.get("toolCallId") in lan:
            lan[d["toolCallId"]].update(duoc=bool(d.get("success")), cam=(d.get("error") or {}).get("code") == "denied")
        elif loai == "assistant.message" and d.get("content"):
            tra_loi = d["content"]
    return list(lan.values()), tra_loi


if __name__ == "__main__":
    raise SystemExit(C.main(sys.modules[__name__]))
