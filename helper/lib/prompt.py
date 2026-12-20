"""What the agent is told for one message: the user's words, then which files came with it."""
import json


def prompt_text(m):
    """The inbox can hold files from earlier messages, so the ones for this message are named."""
    text = m.get("text") or ""
    files = [f for f in (m.get("files") or []) if isinstance(f, str)]
    if not files:
        return text
    names = "\n".join("- " + json.dumps(f, ensure_ascii=False) for f in files)      # quoted: a path stays one line
    return (text + "\n\n" if text.strip() else "") + "Files attached to this message:\n" + names
