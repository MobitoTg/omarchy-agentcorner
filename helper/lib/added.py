"""Added agents: commands the user typed, kept in ~/.config/agentcorner/added.json.

The file is only trusted when it is ours alone: owned by this user, not a link, not writable by others."""
import asyncio
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import tempfile
import time

import files
import paths
from log import log
from sanitize import clean
from texts import t

PREFIX = "acp-"
ID_OK = re.compile(r"acp-[0-9a-f]{8}")


def file_path():
    return paths.config_dir() / "added.json"


def load():
    """(rows, problem). A row is {id, name, argv, program}. Anything wrong with the file means no rows
    and a problem; tested agents don't depend on it."""
    p = file_path()
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return [], None
    except OSError:
        return [], "unreadable"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return [], "link"
    if st.st_uid != os.getuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return [], "writable"
    try:
        dst = os.stat(p.parent)
    except OSError:
        return [], "unreadable"
    if dst.st_uid != os.getuid() or dst.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return [], "writable"
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], "damaged"
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("agents"), list):
        return [], "damaged"
    rows = []
    for a in doc["agents"]:
        if (isinstance(a, dict) and isinstance(a.get("id"), str) and ID_OK.fullmatch(a["id"])
                and isinstance(a.get("name"), str) and isinstance(a.get("program"), str)
                and isinstance(a.get("argv"), list) and a["argv"] and all(isinstance(x, str) for x in a["argv"])):
            row = {k: a[k] for k in ("id", "name", "argv", "program")}
            ck = _valid_check(a.get("check"))
            if ck:
                row["check"] = ck
            rows.append(row)
    return rows, None


# ---- the ask check: what was seen when the agent was asked to write a file ------------------------

RESULTS = ("asks", "acts", "unknown")
_running = set()            # ids being checked right now; memory only, so a restart never shows "checking"


def _valid_check(c):
    if (isinstance(c, dict) and c.get("result") in RESULTS and isinstance(c.get("fp"), str)
            and isinstance(c.get("at"), (int, float)) and not isinstance(c.get("at"), bool)):
        return {"result": c["result"], "at": c["at"], "fp": c["fp"], "reason": clean(c.get("reason"), 200)}
    return None


def check_of(row):
    """The saved check, only while the command is the one it was run against. Else None: unchecked."""
    ck = row.get("check")
    return ck if ck and ck["fp"] == fingerprint(row) else None


def level_of(row):
    """What the panel shows for an added agent: checking, asked, acts, unknown, or added (never checked)."""
    if row["id"] in _running:
        return "checking"
    ck = check_of(row)
    return {"asks": "asked", "acts": "acts", "unknown": "unknown"}[ck["result"]] if ck else "added"


def check_reason(row):
    ck = check_of(row)
    return ck["reason"] if ck and ck["result"] == "unknown" else ""


def running(kind):
    return kind in _running


def mark_running(kind, on):
    (_running.add if on else _running.discard)(kind)


def record(kind, fp, result, reason):
    """Saves a result for the row, unless the row is gone or its command changed while the check ran."""
    rows, why = load()
    row = next((r for r in rows if r["id"] == kind), None)
    if why or not row or fingerprint(row) != fp:
        return False
    row["check"] = {"result": result, "at": int(time.time()), "fp": fp, "reason": clean(reason, 200)}
    save(rows)
    return True


_told = set()


def rows():
    r, why = load()
    if why and why not in _told:
        _told.add(why)
        log("added_ignored", why=why)
    return r


def get(kind):
    return next((a for a in rows() if a["id"] == kind), None)


def command(row):
    """What is run: the saved program path, then the rest as typed."""
    return [row["program"]] + row["argv"][1:]


def fingerprint(row):
    """What the user accepted: the command and the program's path. Not the program's contents."""
    blob = json.dumps([row["argv"], row["program"]], separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


# ---- parsing, checking and saving --------------------------------------------------------------

NAME_MAX, PARTS_MAX, COMMAND_MAX = 40, 32, 2000
SHELL_SIGNS = set("|&;<>")
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


class Bad(Exception):
    """Something wrong with a name or command, in words the user can act on."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code, self.text = code, text


def _has_control(s):
    return any(ord(c) < 32 or ord(c) == 127 for c in s)


def _unquoted_shell_sign(s):
    """True if one of | & ; < > appears outside quotes and not after a backslash."""
    quote, i = None, 0
    while i < len(s):
        c = s[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "\\":
            i += 1
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c in SHELL_SIGNS:
            return True
        i += 1
    return False


def _find(token):
    """The program a token names, as a full path. A bare name is looked up once; the path found is kept,
    not its realpath, because tools like mise use one link per program."""
    typed = token
    if token.startswith("~/"):
        token = os.path.expanduser(token)
    if "/" in token:
        if not os.path.isabs(token):
            raise Bad("relative", t("add.relative"))
        path = token
    else:
        path = shutil.which(token)
        if not path or not os.path.isabs(path):
            raise Bad("not_found", t("add.notFound", typed))
    if not os.path.exists(path):
        raise Bad("not_found", t("add.notFound", typed))
    if os.path.isdir(path) or not os.access(path, os.X_OK):
        raise Bad("cant_run", t("any.cantRun", os.path.basename(path)))
    return path


def inner(parts):
    """For `env NAME=value program ...`: the part after the settings. Else None."""
    if os.path.basename(parts[0]) != "env":
        return None
    i = 1
    while i < len(parts) and ASSIGN.match(parts[i]):
        i += 1
    return i if i < len(parts) else None


def parse(command):
    """(parts, program) for what the user typed, or Bad. Runs nothing."""
    if not isinstance(command, str) or not command.strip():
        raise Bad("empty", t("add.empty"))
    if len(command) > COMMAND_MAX:
        raise Bad("too_long", t("add.tooLong"))
    if _has_control(command):
        raise Bad("control", t("add.control"))
    if _unquoted_shell_sign(command):
        raise Bad("shell", t("add.shell"))
    try:
        parts = shlex.split(command)
    except ValueError:
        raise Bad("quote", t("add.quote"))
    if not parts:
        raise Bad("empty", t("add.empty"))
    if len(parts) > PARTS_MAX:
        raise Bad("too_many", t("add.tooMany"))
    program = _find(parts[0])
    i = inner(parts)
    if i is not None:
        _find(parts[i])                     # the command after `env` has to exist as well
    return parts, program


def _programs():
    try:
        with open(paths.builtin_drivers_dir() / "programs.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"agents": [], "runners": []}


def _package(arg):
    """npm and pip style: drop a trailing @version, keep a leading @scope."""
    if arg.startswith("@"):
        head, sep, tail = arg[1:].partition("/")
        return "@" + head + sep + tail.split("@")[0]
    return arg.split("@")[0]


def tested_match(parts, program):
    """The name of the tested agent this command would start, or None. Looks at the program's name and its
    realpath, at the command after `env`, and at package names given to npx, bunx, pnpm and uvx. It catches
    mistakes; it isn't a defence against someone who wraps the command in a script."""
    info = _programs()
    agents, runners = info.get("agents", []), set(info.get("runners", []))
    by_prog = {p: a["name"] for a in agents for p in a.get("programs", [])}
    by_pkg = {p: a["name"] for a in agents for p in a.get("packages", []) + a.get("programs", [])}
    cmd = [program] + list(parts[1:])
    for _ in range(3):                      # `env` in front of `env` is not worth following further
        names = {os.path.basename(cmd[0]), os.path.basename(os.path.realpath(cmd[0]))}
        for n in names:
            if n in by_prog:
                return by_prog[n]
        i = inner(cmd)
        if i is not None:
            try:
                found = _find(cmd[i])
            except Bad:
                found = cmd[i]
            cmd = [found] + cmd[i + 1:]
            continue
        if names & runners:
            for a in cmd[1:]:
                if not a.startswith("-"):
                    p = _package(a)
                    if p in by_pkg or os.path.basename(p) in by_pkg:
                        return by_pkg.get(p) or by_pkg[os.path.basename(p)]
        return None
    return None


def check_name(name, rows, own_id=None):
    n = name.strip() if isinstance(name, str) else ""
    if not n:
        raise Bad("bad_name", t("add.nameEmpty"))
    if _has_control(n):
        raise Bad("bad_name", t("add.nameControl"))
    if len(n) > NAME_MAX:
        raise Bad("bad_name", t("add.nameLong"))
    if any(r["name"].casefold() == n.casefold() and r["id"] != own_id for r in rows):
        raise Bad("duplicate_name", t("add.nameDup"))
    return n


def validate(command):
    """Parse, and refuse a command that would start a tested agent. Returns (parts, program)."""
    parts, program = parse(command)
    tested = tested_match(parts, program)
    if tested:
        raise Bad("tested_agent", t("add.tested", tested))
    return parts, program


def tested_row(row):
    """Used at attach: the tested agent a saved row would start, else None."""
    try:
        return tested_match(row["argv"], row["program"])
    except (OSError, IndexError):
        return None


async def check_start(name, row_command, wait):
    """Start the program once in an empty folder, do the ACP greeting and stop it. Nothing else is sent,
    no session is opened. Raises acpsession.Failed with the words to show."""
    import acpsession
    work = tempfile.mkdtemp(prefix="lp-check-")
    s = acpsession.Session()
    s.label, s.work_dir = clean(name, 60), work
    try:
        return await s.greet(row_command, wait)
    finally:
        await s.close()
        shutil.rmtree(work, ignore_errors=True)


def save(rows):
    d = paths.private_dir(paths.config_dir())
    files.write_private(str(d / "added.json"), json.dumps({"v": 1, "agents": rows}, indent=1))


def new_id(rows):
    while True:
        i = PREFIX + secrets.token_hex(4)
        if all(r["id"] != i for r in rows):
            return i


def problem_text(why):
    return t("add.ignored." + why) if why else ""


def pretty(parts):
    """For showing only; the saved list is what runs."""
    return " ".join(shlex.quote(p) for p in parts)
