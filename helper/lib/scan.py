"""Look inside a folder for things an agent would load on its own. Reads only: nothing in the
folder is run, imported or followed (symlinks are not entered)."""
import json
import stat as _s
import os

from files import open_plain
from sanitize import clean

# Where each agent keeps config it loads on its own: a table of (relative path, what it is),
# kept next to the drivers because it is agent-specific.
_DATA = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "drivers", "places.json")))


def _read(path, cap=65536):
    """(text, None) or (None, reason). A missing file is (None, None). Never silent about a file
    that is there but can't be read, so the caller can say "couldn't check"."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, "unreadable"
    if _s.S_ISLNK(st.st_mode):
        return None, "a link"
    if not _s.S_ISREG(st.st_mode):
        return None, "not a file"
    if st.st_size > cap:
        return None, "too big"
    try:
        with open_plain(path, follow=False) as f:
            return f.read(cap).decode("utf-8", "replace"), None
    except OSError:
        return None, "unreadable"


def _settings_findings(folder, rel, g, sure):
    out = []
    txt, why = _read(os.path.join(folder, rel))
    if txt is None:
        if why:
            out.append({"what": "unchecked", "where": f"{rel} ({why})", "sure": sure, "runs": False})
        return out
    out.append({"what": "settings", "where": rel, "sure": sure, "runs": False})
    try:
        d = json.loads(txt)
    except ValueError:
        out.append({"what": "unchecked", "where": f"{rel} (not valid JSON)", "sure": sure, "runs": False})
        return out
    if not isinstance(d, dict):
        out.append({"what": "unchecked", "where": f"{rel} (not a settings object)", "sure": sure, "runs": False})
        return out
    for k in g.get("runs_keys", []):
        if d.get(k):
            what, where = {"hooks": ("hooks", rel), "mcpServers": ("tools", rel)}.get(k, ("runs", f"{rel}: {k}"))
            out.append({"what": what, "where": where, "sure": sure, "runs": True})
    for k in g.get("widens_keys", []):
        if d.get(k):
            out.append({"what": "widens", "where": f"{rel}: {k}", "sure": sure, "runs": False})
    return out


def _parents(folder, names, sure):
    """Rules files in the folders above, for agents that read them all the way up (see places.json)."""
    out = []
    d = os.path.dirname(folder)
    while names and d != folder:
        for n in names:
            p = os.path.join(d, n)
            if _present(p):
                out.append({"what": "parent", "where": p, "sure": sure, "runs": False})
        folder, d = d, os.path.dirname(d)
    return out


def broad(folder):
    """The whole home folder, or anything above it."""
    home, folder = os.path.realpath(os.path.expanduser("~")), os.path.realpath(folder)
    return (home + "/").startswith(folder.rstrip("/") + "/")


def scan(folder, kind=None):
    """What `kind` would load from the folder. `sure` is false where we can't tell for certain.
    An unknown kind lists nothing as certain: everything known for any agent is only "may"."""
    folder = os.path.realpath(folder)
    res = {"folder": clean(folder, 500), "broad": broad(folder), "kind": kind, "findings": []}
    mine = _DATA.get(kind) if isinstance(kind, str) else None
    groups = [mine] if mine else list(_DATA.values())
    cand = []
    for g in groups:
        for rel in g["settings_files"]:
            cand += _settings_findings(folder, rel, g, bool(mine))
        cand += [{"what": pl[1], "where": pl[0], "sure": bool(pl[2] and mine), "runs": len(pl) > 3}
                 for pl in g["places"] if _present(os.path.join(folder, pl[0]))]
        cand += _parents(folder, g.get("parents", []), bool(mine))
    seen = set()
    for f in cand:
        key = (f["what"], f["where"])
        if key not in seen:
            seen.add(key)
            res["findings"].append({"what": f["what"], "where": clean(f["where"], 200), "sure": f["sure"],
                                    "runs": f["runs"]})
    res["runs"] = any(f["runs"] and f["sure"] for f in res["findings"])
    res["may_run"] = any(f["runs"] and not f["sure"] for f in res["findings"])
    return res


def _present(p):
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if _s.S_ISDIR(st.st_mode):
        try:
            with os.scandir(p) as it:
                return any(True for _ in it)
        except OSError:
            return False
    return _s.S_ISREG(st.st_mode)
