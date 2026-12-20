"""Everything an agent sends is untrusted text. Clean it before it goes on."""
import re
import unicodedata

from paths import MAX_TEXT

# control characters except newline and tab, plus direction-changing ones
_BAD = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f؜‎‏  "
                  "‪-‮⁦-⁩]")


def clean(s, cap=MAX_TEXT):
    if not isinstance(s, str):
        return ""
    s = _BAD.sub("", s)
    b = s.encode("utf-8")
    if len(b) > cap:
        s = b[:cap].decode("utf-8", "ignore") + "…"
    return s


# What a person must be able to read before they say yes to an action.
ASK_MAX = 4000          # characters; a longer request is refused, never shortened


def visible(s):
    """Like clean() but nothing is dropped or cut: hidden and direction-changing characters are
    spelled out as <U+XXXX> so they can be seen."""
    if not isinstance(s, str):
        return ""
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if ch in "\n\t" or (cat not in ("Cc", "Cf", "Zl", "Zp", "Zs", "Co", "Cn") and ch != "�") or ch == " ":
            out.append(ch)
        else:
            out.append(f"<U+{ord(ch):04X}>")
    return "".join(out)
