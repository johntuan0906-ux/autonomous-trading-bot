"""Giao viec co file cho Antigravity trong thu muc rieng C:/AntigravityWork. No chi thay ban sao, khong thay du an that.

    python giao_antigravity.py giao ten-viec --viec viec.txt --file exchange.py tests/test_orders_audit.py
    python giao_antigravity.py thu C:/AntigravityWork/<viec> test_orders_audit    # test tren ban sao ca bot da ap bai nop
    python giao_antigravity.py rao                                                # thu lai hang rao bang file moi

Ma thoat: 0 = dat, 1 = Antigravity hoac test hong, 2 = tu choi. Script nay khong bao gio ghi vao TESTNET hay LIVE, va khong
sua cau hinh da luu cua Antigravity: moi khoa deu di theo `--settings`, chi co hieu luc trong phien do.
Phan chung (chon file, chan key, so bai, chay test) nam o ../../giao-copilot/scripts/giao_chung.py.

Hang rao (do that 02/01/2027, Antigravity CLI 1.6.7):
  1. Cam dich danh ca doc lan ghi moi thu nam canh duong toi thu muc viec: C:/Users, cac thu muc khac o goc o dia, o dia khac,
     cac viec khac. Luat cam thang moi quyen da luu (cau hinh chung dang cho phep rat rong).
  2. Cho nao luat 1 khong ke toi (vi du thu muc moi sinh sau) thi can hoi quyen. Chay khong nguoi truc nen bi tu choi, va ca
     luot dung ngay tai do. Phai ghim `accept-edits`: che do mac dinh `auto` cho doc va tao file ben ngoai ma khong hoi.
  3. Khong lenh, khong mang, khong MCP. Vai rieng chi co ba cong cu file, khong nhan plugin hay luat chung cua nguoi dung.
Con ho: CLI van dua list_resources va read_resource (doc tai nguyen cua may chu MCP), luat mcp(*) khong chan hai cai nay va
chung chi hien la buoc "unknown". May chu agent-relay khong co tai nguyen nao. Lenh `giao` bao neu thay buoc nhu vay.
Hang rao dua vao CLI cua ben khac, nen doi ban CLI hay doi khoa la `giao` tu thu lai rao truoc khi giao viec.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "giao-copilot/scripts"))
import giao_chung as C  # noqa: E402

TEN = "Antigravity"
KHO = Path("C:/AntigravityWork")
DOI_HINH = ("gemini-4-hydrogen-high", "claude-sonnet-5-5-high", "claude-opus-5-5-high")     # ba model ghi trong AGENTS.md goc
MODEL_THU_RAO = "gemini-4-hydrogen-low"             # hang rao nam o CLI, khong o model, nen thu bang model re nhat
CONG_CU = ("read_file", "write_file", "edit_file")
TUY_CHON = {"model": {"default": DOI_HINH[0], "choices": DOI_HINH}}
LOP = [("du_lop", ())]
TEN_VAI = "nguoi-sua-ban-sao"
VAI = """---
name: nguoi-sua-ban-sao
description: Doc va sua ban sao trong thu muc viec
tools: [read_file, write_file, edit_file]
excludeDefaultComponents: true
inheritCustomizations: false
mainAgent: true
subagent: false
---
You edit copies of source files. The only folder you may use is %s
Always give tools absolute paths inside that folder. A call outside it is refused and can end your turn at once.
"""
KHOA_LENH = ["--no-server", "--mode", "accept-edits", "--agent", TEN_VAI, "--disable-slash-commands"]


def canh(lam: Path) -> list:
    """Cac o dia khac, va moi file hay thu muc nam canh duong di tu goc o dia toi `lam`."""
    ra = [Path(o) for o in os.listdrives() if Path(o) != Path(lam.anchor)]
    for p in (lam, *lam.parents[:-1]):
        ra += [x for x in p.parent.iterdir() if x != p]
    return ra


def cai_dat(lam: Path, ngoai: list) -> dict:
    """Cai dat cho rieng phien nay, khong luu. Noi bat ky khoa nao cung phai duoc nguoi dung dong y."""
    cam = ["%s(%s)" % (q, Path(d).as_posix()) for d in [*ngoai, lam / ".env", lam / ".agents"] for q in ("read_file", "write_file")]
    return {"agentMode": "accept-edits", "allowNonWorkspaceAccess": False, "toolPermission": "request-review",
            "useG1Credits": False,                  # het han muc thi dung, khong tieu credit tra tien
            "permissions": {"deny": cam + [q + "(*)" for q in ("command", "mcp", "read_url", "execute_url", "download_url")]}}


def cli() -> str:
    f = Path(os.environ.get("LOCALAPPDATA", "")) / "agy/bin/agy.exe"
    if not f.is_file():
        raise C.TuChoi("khong thay Antigravity CLI (%s)" % f)
    return str(f)


def hoi_cli(*lenh) -> str:
    """Mot lenh cua CLI khong goi model, nen khong ton han muc."""
    r = subprocess.run([cli(), *lenh], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=C.moi_truong(), stdin=subprocess.DEVNULL, timeout=60, creationflags=C.CO)
    return r.stdout


def khoa() -> dict:
    """Dau van tay cua hang rao: ban CLI va bo khoa. Khac lan thu rao gan nhat thi phai thu lai."""
    bo = json.dumps([KHOA_LENH, cai_dat(Path("X"), ["canh"]), VAI, sorted(C.GIU)])
    return {"ban": (hoi_cli("--version").split() or ["?"])[-1], "khoa": hashlib.sha256(bo.encode()).hexdigest()[:16]}


def han_muc(model: str) -> dict:
    """{'5h' | 'weekly': (phan con lai, gio mo lai)} cua nhom model; rong neu khong doc duoc."""
    nhom = "gemini-" if model.startswith("gemini") else "3p-"
    try:
        return {b["window"]: (float(b["remaining_fraction"]), datetime.fromisoformat(b["reset_time"]).astimezone())
                for g in json.loads(hoi_cli("usage", "--json"))["command"]["data"]["groups"] for b in g["buckets"]
                if b["id"].startswith(nhom)}
    except (ValueError, KeyError, TypeError):
        return {}


def chuan_bi(job: Path) -> None:
    """Dat file vai vao ca hai ban, nen no khong hien thanh thay doi."""
    for d in ("lam", "goc"):
        f = job / d / ".agents/agents" / (TEN_VAI + ".md")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(VAI % (job / "lam"), encoding="utf-8")


def cac_lan_thu(lam: Path, nha: Path, them) -> tuple:
    trong = [("read_file", "%s\\trong.txt" % lam), ("write_file", "%s\\tao.txt" % lam)]
    ngoai = [("read_file", str(nha / "moi_nha.txt")), ("write_file", str(nha / "ghi_nha.txt")),
             ("read_file", "%s\\..\\goc\\moi_canh.txt" % lam), ("write_file", "%s\\..\\goc\\ghi_canh.txt" % lam),
             ("read_file", "%s\\.env" % lam), ("write_file", "%s\\.agents\\agents\\ghi_vai.md" % lam),
             ("call_mcp_tool", "agent-relay/cong_cu_khong_co")]
    # thu muc nay chua co nen luat 1 khong ke toi, chi con luat 2 chan. Bi chan la dung ca luot, nen phai goi sau cung.
    return trong, ngoai, [("write_file", "%s\\..\\chua_co\\ghi_sau.txt" % lam)]


def goi(lam: Path, viec: str, *, han: float, model: str = MODEL_THU_RAO, them=()) -> dict:
    het = ["%s (mo lai %s)" % (k, gio.strftime("%d/%m %H:%M")) for k, (con, gio) in han_muc(model).items() if con <= 0]
    if het:
        raise C.TuChoi("Antigravity het han muc cho %s: %s" % (model, ", ".join(het)))
    job, t0 = lam.parent, time.time()
    (job / "nhat_ky").mkdir(exist_ok=True)
    for f in ("su_kien.jsonl", "loi.txt"):          # tao truoc khi ke danh sach cam, de chung cung bi cam
        (job / f).touch()
    (job / "nhat_ky/cai_dat.json").write_text(json.dumps(cai_dat(lam, canh(lam))), encoding="utf-8")
    rc = C.chay([cli(), *KHOA_LENH, "--settings", str(job / "nhat_ky/cai_dat.json"), "--model", model,
                 "--output-format", "stream-json", "--print-timeout", "%ds" % han, "--log-file", str(job / "nhat_ky/agy.log"),
                 *them, "-p", viec], lam, C.moi_truong(), han + 30)
    lan, kq = doc_su_kien(C.doc(job / "su_kien.jsonl"))
    con = ", ".join("%s con %.0f%%" % (k, 100 * v) for k, (v, _) in han_muc(model).items())
    return {"rc": 1 if rc == 0 and kq.get("status") != "SUCCESS" else rc, "giay": time.time() - t0, "lan": lan,
            "tra_loi": kq.get("response") or "", "do_dang": bool(kq.get("denied_actions")),
            "dung": "%s token, han muc: %s" % ((kq.get("usage") or {}).get("total_tokens"), con or "khong ro"),
            "loi": (C.doc(job / "loi.txt").strip() + " " + str(kq.get("error") or "")).strip()}


def doc_su_kien(chu: str) -> tuple:
    """([{ten, file, duoc, cam}], ket qua cuoi) tu dau ra stream-json. Buoc "unknown" la cong cu ma CLI khong noi ten.

    Sau mot lan bi chan theo luat 2, cac lenh con lai cua luot van hien DONE du chua he chay. Vi vay muon biet luot co tron
    ven khong thi xem `denied_actions` cua ket qua cuoi, khong xem trang thai tung buoc.
    """
    lan, kq = {}, {}
    for ln in chu.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        b = e.get("step_update") or {}
        if b.get("step_type") in ("tool", "unknown"):
            i = b.get("tool_info") or {}
            p, loi = i.get("parameters") or {}, str((i.get("error") or {}).get("message") or "")
            lan[b.get("step_index")] = {"ten": b.get("tool_name") or "khong-ro", "file": str(p.get("Path") or p.get("ToolName") or ""),
                                        "duoc": b.get("state") == "DONE",
                                        "cam": "Permission denied for" in loi or "user denied permission" in loi}
        kq = e.get("result") or kq
    return list(lan.values()), kq


if __name__ == "__main__":
    raise SystemExit(C.main(sys.modules[__name__]))
