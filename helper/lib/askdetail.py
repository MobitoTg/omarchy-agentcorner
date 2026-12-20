"""The words shown under a permission request: everything that will run, never shortened here.
The service refuses what is too long to show."""
import json

MAIN = ("command", "url", "filePath", "file_path", "notebook_path", "path", "pattern", "query")
# Written text is counted, not printed: the card says how much will be written, and it says so in words.
NEW_TEXT = ("content", "newString", "new_string", "newText", "file_text", "fileText", "new_content")
OLD_TEXT = ("oldString", "old_string", "oldText", "old_text")


def _lines(s):
    return len(s.splitlines()) if s else 0


def cut(s, n):
    """One line of at most n characters, and it says so when something was left out."""
    s = str(s or "")
    first = s.strip().splitlines()[0] if s.strip() else ""
    first = " ".join(first.split())
    if len(first) > n or len(s.strip().splitlines()) > 1:
        return first[:max(n - 1, 0)].rstrip() + "… (cut)"
    return first


def _value(v):
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(v)


def detail_of(raw, fallback=""):
    if not isinstance(raw, dict):
        return str(fallback or "")
    parts = [str(raw[k]) for k in MAIN if raw.get(k) not in (None, "")]
    counted = set()
    for keys, word in ((NEW_TEXT, "Writes"), (OLD_TEXT, "Replaces")):
        for k in keys:
            if isinstance(raw.get(k), str) and (raw[k] or word == "Writes"):
                parts.append(f"{word} {_lines(raw[k])} lines, {len(raw[k])} characters")
                counted.add(k)
    if isinstance(raw.get("edits"), list):
        n = len(raw["edits"])
        parts.append(f"{n} edit{'' if n == 1 else 's'}")
        counted.add("edits")
    # Every other field the agent sent, with its name, so a flag like a disabled sandbox or a
    # background run can't be left out of what the person approves.
    for k in raw:
        if k in MAIN or k in counted or raw[k] in (None, "", [], {}):
            continue
        parts.append(f"{k}: {_value(raw[k])}")
    if not parts:
        try:
            return json.dumps(raw, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            return str(fallback or "")
    return "\n".join(parts)
