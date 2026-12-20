"""What "Allow for this chat" may cover. One click must never reach further than its button says:
commands, or changes to ordinary files inside the work folder, or one online tool by name.
Everything else asks each time: files outside the folder, files that usually hold secrets, anything under a
dot-name (.git, .vscode: what is written there can run later), files an agent takes its own settings or
instructions from (the list is drivers/places.json), and kinds the panel can't describe."""
import fnmatch
import json
import os

import secretnames

SCOPES = ("commands", "edits", "tool")        # what the service and a peer may pass on to the panel
_PLACES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "drivers", "places.json")


def _agent_files():
    """The names agents load from a folder as settings or instructions, from the list the trust step uses."""
    with open(_PLACES, encoding="utf-8") as f:
        groups = json.load(f).values()
    found = {"agents.md"}
    for g in groups:
        for p in g.get("settings_files", []) + [x[0] for x in g.get("places", [])] + g.get("parents", []):
            found.add(p.split("/")[0].lower())
    return {n for n in found if not n.startswith(".")}      # dot-names always ask anyway


AGENT_FILES = _agent_files()
PATH_KEYS = ("filePath", "file_path", "filepath", "notebook_path", "path")


def ordinary(path, folder):
    """A file inside the folder, by its real place, with no dot-name on the way, no secret-looking name and
    nothing an agent loads as its own settings."""
    if not isinstance(path, str) or not path or "\0" in path:
        return False
    try:
        base = os.path.realpath(folder)
        typed = os.path.normpath(os.path.join(base, path))
        real = os.path.realpath(typed)
    except (OSError, ValueError):
        return False
    if not real.startswith(base.rstrip("/") + "/"):
        return False
    names = os.path.relpath(real, base).split("/") + [os.path.basename(typed)]
    if any(n.lower() in AGENT_FILES for n in names):
        return False
    return not any(n.startswith(".") for n in names) and not any(
        fnmatch.fnmatch(n.lower(), f.lower()) for n in (names[-1], names[-2]) for f in secretnames.FILES)


def _edits(paths, folder):
    return ("edits", "edits") if paths and all(ordinary(p, folder) for p in paths) else None


def _named(x, depth=0):
    """Every path named anywhere in a step's input. Nested too deep to follow counts as a path that never passes."""
    if depth > 20:
        return [None]
    if isinstance(x, list):
        return [p for v in x for p in _named(v, depth + 1)]
    if not isinstance(x, dict):
        return []
    return [x[k] for k in PATH_KEYS if x.get(k)] + [p for v in x.values() for p in _named(v, depth + 1)]


def by_tool(tool, inp, folder):
    """(what is remembered, which words the button uses), or None when this request must always ask."""
    if tool == "Bash":
        return "commands", "commands"
    if tool in ("Edit", "Write", "NotebookEdit"):
        return _edits([inp[k] for k in PATH_KEYS if inp.get(k)], folder)
    if tool in ("WebFetch", "WebSearch") or isinstance(tool, str) and tool.startswith("mcp__"):
        return "tool:" + tool, "tool"
    return None


def acp(tc, folder):
    """The same for an ACP request, from everything the agent said about the step."""
    kind = tc.get("kind")
    if kind == "execute":
        return "commands", "commands"
    if kind == "fetch":
        return "tool:fetch", "tool"
    if kind != "edit":
        return None
    return _edits([p for k in ("rawInput", "locations", "content") for p in _named(tc.get(k))], folder)
