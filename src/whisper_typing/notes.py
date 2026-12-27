"""Voice notes parsing and newest-first display formatting helpers."""

import re

_ENTRY_HEADER_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\s*\n", re.MULTILINE)


def split_note_entries(notes_text: str) -> list[tuple[str, str]]:
    """Parse timestamped [YYYY-MM-DD HH:MM:SS] blocks from Voice_Notes.txt (oldest -> newest)."""
    entries: list[tuple[str, str]] = []
    if not notes_text or not notes_text.strip():
        return entries
    matches = list(_ENTRY_HEADER_RE.finditer(notes_text))
    if not matches:
        return [("", notes_text.strip())]
    preamble = notes_text[: matches[0].start()].strip()
    if preamble:
        entries.append(("", preamble))
    for i, match in enumerate(matches):
        ts_full = match.group(1)
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(notes_text)
        body = notes_text[start:end].strip()
        if body:
            entries.append((ts_full, body))
    return entries


def parse_recent_history(notes_text: str, max_items: int = 15) -> list[dict]:
    """Return recent timestamped entries newest-first for the dashboard history card."""
    items: list[dict] = []
    for ts_full, body in reversed(split_note_entries(notes_text)):
        if not ts_full:
            continue
        short_time = ts_full.split(" ")[-1]
        items.append({"time": short_time, "text": body, "polished": False})
        if len(items) >= max_items:
            break
    return items


def format_notes_newest_first(notes_text: str) -> str:
    """Format Voice_Notes.txt entries with the newest dictation at the top."""
    entries = split_note_entries(notes_text)
    if not entries:
        return ""
    blocks = [f"[{ts_full}]\n{body}" if ts_full else body for ts_full, body in reversed(entries)]
    return "\n\n".join(blocks) + "\n"
