"""The words the service and the drivers say, read from the plugin's own i18n/en.json."""
import json
import os

_FILE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "i18n", "en.json")
_cache = {}


def t(key, *args):
    if not _cache:
        try:
            with open(_FILE, encoding="utf-8") as f:
                _cache.update(json.load(f))
        except (OSError, ValueError):
            _cache["_"] = ""
    s = _cache.get(key, key)
    for i, a in enumerate(args, 1):
        s = s.replace(f"%{i}", str(a))
    return s
