# -*- coding: utf-8 -*-
"""Khóa chỉ-đọc cho agent `kiem-chung` (hook PreToolUse, khai báo trong
.claude/agents/kiem-chung.md).

Claude Code gửi JSON của lần gọi công cụ vào stdin. Thoát 0 = cho qua, thoát 2 = chặn.
Nguyên tắc: chỉ cho qua thứ có trong danh sách, không hiểu thì chặn.

- Read/Grep/Glob: chỉ trong workspace và thư mục tạm của Claude Code (nơi các phiên lưu log
  test); cấm atb-live/ (bot LIVE) và file bí mật (.env, khóa, mcp.json).
- Bash: MỘT lệnh đơn (không nối lệnh, chuyển hướng, biến, ký tự đại diện) và chỉ gồm
  git với các lệnh con chỉ đọc (chỉ trong workspace), ls, wc, head, tail, date.
- Mọi công cụ khác: chặn.
"""
import json
import os
import re
import sys

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
LIVE_NAME = "atb-live"

SECRET = re.compile(
    r"^(\.env(?!\.example$).*|.*\.(pem|key|pfx|p12|ppk)|id_(rsa|dsa|ecdsa|ed25519).*"
    r"|\.git-credentials|\.netrc|_netrc|\.npmrc|\.pypirc|credentials(\..*)?"
    r"|mcp(_config)?\.json)$", re.I)

_EXT = r"(?:py|md|json|jsonl|log|txt|csv|ps1|cmd|bat|sh|ipynb|toml|yaml|yml|html|js|ts)"
# Bộ lọc `glob` của Grep GHI ĐÈ .gitignore: glob "*" đọc cả .env. Chỉ nhận đuôi file rõ ràng.
GREP_GLOB = re.compile(r"^[\w\-./*]*\.(?:%s|\{%s(?:,%s)*\})$" % (_EXT, _EXT, _EXT), re.I)

SHELL_CHARS = set(";&|<>()$`*?[]{}!\\")

_LOG = set("""oneline stat shortstat numstat name-only name-status no-color no-merges merges
 first-parent follow all graph decorate no-decorate patch no-patch cached staged summary reverse
 count word-diff ignore-all-space ignore-space-change no-renames find-renames abbrev-commit raw
 date-order topo-order branches remotes tags exit-code quiet regexp-ignore-case extended-regexp
 fixed-strings all-match invert-grep pickaxe-regex text compact-summary no-ext-diff no-textconv
 format pretty date since until after before author committer grep max-count skip unified
 diff-filter abbrev color left-right cherry-pick porcelain line-porcelain""".split())
_LOG_SHORT = r"-(?:\d+|n\d*|p|s|u|U\d+|w|b|i|E|F|M\d*%?|C\d*%?|S.*|G.*|L.*|a|t|r|m|c|q|e|1)"
# lệnh con -> (tùy chọn dài được phép, tùy chọn ngắn được phép)
GIT = {
    "log": (_LOG, _LOG_SHORT), "show": (_LOG, _LOG_SHORT), "diff": (_LOG, _LOG_SHORT),
    "rev-list": (_LOG, _LOG_SHORT), "blame": (_LOG, _LOG_SHORT),
    "status": ({"short", "branch", "porcelain", "untracked-files", "ignored", "ahead-behind"},
               r"-(?:s|b|sb|bs|u\w*)"),
    "rev-parse": ({"short", "verify", "abbrev-ref", "show-toplevel", "quiet"}, r"-q"),
    "merge-base": ({"is-ancestor", "all"}, r"-a"),
    "ls-files": ({"others", "modified", "deleted", "cached", "stage", "exclude-standard",
                  "error-unmatch"}, r"-[cdmos]"),
    "ls-tree": ({"name-only", "long", "full-tree"}, r"-[rltd]"),
    "cat-file": (set(), r"-[tspe]"),
    "check-ignore": ({"verbose", "quiet"}, r"-[vq]"),
    "branch": ({"show-current", "list", "all", "remotes", "verbose", "contains"}, r"-(?:a|r|v|vv|av|avv)"),
    "worktree": ({"porcelain", "verbose"}, r"-v"),
    "stash": (set(), r"-\d+"),
    "reflog": (_LOG, r"-(?:\d+|n\d*)"),
}
GIT_VERB = {"worktree": "list", "stash": "list", "reflog": "show"}


class Blocked(Exception):
    """Lần gọi công cụ này bị khóa."""


def _names_ok(text):
    """Chặn theo TÊN ở bất cứ đâu trong chuỗi, kể cả dạng `HEAD:thu-muc/file` của git."""
    if LIVE_NAME in text.lower():
        raise Blocked("atb-live là bot LIVE, agent này không được đụng vào. "
                      "Ghi câu đó là CHƯA KIỂM CHỨNG ĐƯỢC (LIVE bị khóa).")
    for part in re.split(r"[\\/:]", text):
        if SECRET.match(part.rstrip(". ")):
            raise Blocked("file có thể chứa khóa API hoặc cấu hình riêng, không được đọc.")


def _inside(child, parent):
    c, p = os.path.normcase(child), os.path.normcase(parent).rstrip("\\/")
    return c == p or c.startswith(p + os.sep)


def check_path(path, base, roots, search=False):
    """Trả về đường dẫn thật nếu được phép đọc, ngược lại ném Blocked."""
    if not isinstance(path, str) or not path.strip() or re.search(r"[\x00-\x1f]", path):
        raise Blocked("đường dẫn trống hoặc có ký tự lạ.")
    p = path.replace("\\", "/")
    m = re.match(r"^/([A-Za-z])(?=/|$)", p)          # kiểu Git Bash: /c/Users/...
    if m:
        p = m.group(1) + ":" + (p[2:] or "/")
    if p.startswith(("/", "~")):
        raise Blocked("đường dẫn ngoài phạm vi, hãy dùng dạng C:/Users/... trong workspace.")
    drive = p[:2] if re.match(r"^[A-Za-z]:", p) else ""
    rest = p[len(drive):]
    if drive and not rest.startswith("/"):
        raise Blocked("đường dẫn tương đối theo ổ đĩa không được phép.")
    if ":" in rest or re.search(r"~\d", rest):       # luồng phụ NTFS, tên ngắn 8.3
        raise Blocked("dạng đường dẫn này không được phép.")
    _names_ok(rest)
    real = os.path.realpath(p if drive else os.path.join(base, p))
    _names_ok(os.path.splitdrive(real)[1])
    if not any(_inside(real, r) for r in roots):
        raise Blocked("ngoài phạm vi: chỉ đọc trong workspace và thư mục tạm của Claude Code.")
    if search and _inside(os.path.join(ROOT, LIVE_NAME), real):
        raise Blocked("phạm vi tìm này gồm cả atb-live. Hãy đặt `path` hẹp hơn, "
                      "ví dụ C:/Users/User/.vscode/Projects/autonomous-trading-bot.")
    return real


def split_one(cmd):
    """Tách MỘT lệnh đơn thành các từ đúng như bash. Gặp cú pháp khác thì chặn."""
    cmd = cmd.strip(" \t\r\n")
    cmd = re.sub(r"(?:[ \t]+2>(?:/dev/null|&1))+$", "", cmd)
    if re.search(r"[\x00-\x08\x0a-\x1f\x7f]", cmd):
        raise Blocked("mỗi lần chỉ được một lệnh trên một dòng.")
    words, cur, has, quote, i = [], "", False, None, 0
    while i < len(cmd):
        c = cmd[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                cur += c
        elif quote == '"':
            if c == '"':
                quote = None
            elif c in "$`":
                raise Blocked("không được dùng biến hay lệnh lồng. Đặt chuỗi trong nháy đơn.")
            elif c == "\\" and cmd[i + 1:i + 2] in ('"', "\\", "$", "`"):
                i += 1
                cur += cmd[i]
            else:
                cur += c
        elif c in "'\"":
            quote, has = c, True
        elif c in " \t":
            if has:
                words.append(cur)
            cur, has = "", False
        elif c in SHELL_CHARS or (c in "#~" and not has) or (c == "~" and cur[-1:] in ("=", ":")):
            raise Blocked("chỉ được một lệnh đơn, không có ký tự %s ngoài dấu nháy: không nối "
                          "lệnh, không chuyển hướng, không ký tự đại diện. Gọi git thẳng, "
                          "không cần cd; dùng công cụ Grep/Read/Glob thay cho grep/cat/find." % c)
        else:
            cur += c
            has = True
        i += 1
    if quote:
        raise Blocked("thiếu dấu nháy đóng.")
    if has:
        words.append(cur)
    if not words:
        raise Blocked("lệnh trống.")
    return words


def _git_operand(arg, base, roots):
    _names_ok(arg)
    if re.match(r"^(?:[A-Za-z]:|[\\/~])", arg) or re.search(r"(?:^|[\\/])\.\.(?:[\\/]|$)", arg):
        check_path(arg, base, roots)


def _git(args, cwd, roots):
    base, i = check_path(cwd, cwd, roots), 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            base = check_path(args[i + 1], base, roots)
            i += 2
        elif args[i] in ("--no-pager", "--no-optional-locks"):
            i += 1
        else:
            raise Blocked("tùy chọn chung `%s` của git không được phép." % args[i])
    if i >= len(args) or args[i] not in GIT:
        raise Blocked("lệnh git này không nằm trong danh sách chỉ đọc (%s)." % ", ".join(sorted(GIT)))
    sub, rest = args[i], args[i + 1:]
    if sub in GIT_VERB:
        if rest[:1] != [GIT_VERB[sub]]:
            raise Blocked("chỉ được `git %s %s`." % (sub, GIT_VERB[sub]))
        rest = rest[1:]
    longs, shorts = GIT[sub]
    only_paths = False
    for a in rest:
        if a == "--" and not only_paths:
            only_paths = True
        elif a.startswith("--") and not only_paths:
            if a[2:].split("=", 1)[0] not in longs:
                raise Blocked("tùy chọn `%s` của git %s không nằm trong danh sách chỉ đọc." % (a, sub))
            _names_ok(a)
        elif a.startswith("-") and len(a) > 1 and not only_paths:
            if not re.fullmatch(shorts, a, re.S):
                raise Blocked("tùy chọn `%s` của git %s không nằm trong danh sách chỉ đọc." % (a, sub))
            _names_ok(a)
        elif sub == "branch":
            raise Blocked("`git branch <tên>` sẽ tạo nhánh mới; chỉ được liệt kê nhánh.")
        else:
            _git_operand(a, base, roots)


# lệnh -> (tùy chọn được phép, tùy chọn có giá trị đứng sau, bắt buộc có file)
FILE_CMDS = {
    "ls": (r"-[lathSrd1AFhGn]+|--full-time|--time-style=.*|--color=never", (), False),
    "wc": (r"-[lcwmL]+", (), True),
    "head": (r"-\d+|-[nc]\d*|-[qv]", ("-n", "-c"), True),
    "tail": (r"-\d+|-[nc]\+?\d*|-[qv]", ("-n", "-c"), True),
}


def _file_cmd(name, args, cwd, roots):
    allowed, valued, need_file = FILE_CMDS[name]
    files, skip = 0, False
    for a in args:
        if skip:
            skip = False
            if not re.fullmatch(r"[+-]?\d+", a):
                raise Blocked("giá trị `%s` của %s phải là số." % (a, name))
        elif a.startswith("-"):
            if not re.fullmatch(allowed, a, re.S):
                raise Blocked("tùy chọn `%s` của %s không được phép." % (a, name))
            skip = a in valued
        else:
            check_path(a, cwd, roots)
            files += 1
    if not files:
        if need_file:
            raise Blocked("%s cần tên file." % name)
        check_path(cwd, cwd, roots)                  # `ls` không tham số xem thư mục hiện tại


def _date(args, cwd, roots):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-d" and i + 1 < len(args):
            i += 1
        elif not (a.startswith("+") or a.startswith("--date=") or re.fullmatch(r"-u|-R|-I\w*", a)):
            raise Blocked("date chỉ được dùng để xem giờ: `date`, `date +FORMAT`, `date -d @<epoch>`.")
        i += 1


def decide(data):
    """Ném Blocked nếu lần gọi không được phép; trả về None nếu cho qua."""
    tool, ti = data.get("tool_name"), data.get("tool_input") or {}
    cwd = data.get("cwd") or ROOT
    roots = [ROOT]
    if os.environ.get("LOCALAPPDATA"):
        roots.append(os.path.realpath(os.path.join(os.environ["LOCALAPPDATA"], "Temp", "claude")))
    if tool == "Read":
        check_path(ti.get("file_path"), cwd, roots)
    elif tool in ("Grep", "Glob"):
        check_path(ti.get("path") or cwd, cwd, roots, search=True)
        if tool == "Glob":
            pat = str(ti.get("pattern") or "")
            _names_ok(pat)
            if re.match(r"^(?:[A-Za-z]:|[\\/~])", pat) or ".." in pat:
                raise Blocked("`pattern` phải tương đối; đặt thư mục vào `path`.")
        elif ti.get("glob") and not GREP_GLOB.match(str(ti["glob"])):
            raise Blocked("`glob` của Grep phải là một mẫu có đuôi file rõ ràng như *.py hoặc "
                          "*.{json,log}, vì mẫu rộng sẽ đọc cả file .env.")
    elif tool == "Bash":
        if ti.get("run_in_background") or ti.get("dangerouslyDisableSandbox"):
            raise Blocked("không được chạy nền hay bỏ sandbox.")
        words = split_one(str(ti.get("command") or ""))
        name, args = words[0], words[1:]
        if name == "git":
            _git(args, cwd, [ROOT])      # .git ở nơi khác có thể cấu hình chạy chương trình
        elif name in FILE_CMDS:
            _file_cmd(name, args, cwd, roots)
        elif name == "date":
            _date(args, cwd, roots)
        else:
            raise Blocked("lệnh `%s` không nằm trong danh sách. Chỉ được git (chỉ đọc), ls, wc, "
                          "head, tail, date; xem nội dung thì dùng Read/Grep/Glob." % name)
    else:
        raise Blocked("agent kiểm chứng chỉ được đọc, không được dùng công cụ %s." % tool)


def main():
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        decide(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except Blocked as e:
        sys.stderr.write("KHÓA: %s\n" % e)
        return 2
    except Exception as e:                            # không hiểu đầu vào thì chặn, không cho qua
        sys.stderr.write("KHÓA: script khóa gặp lỗi %s nên chặn lần gọi này.\n" % type(e).__name__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
