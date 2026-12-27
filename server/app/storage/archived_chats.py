"""Which chats the user put away from the list ("Archive").

One small file beside the sessions, ``archived.json``: chat id -> the
``updated_at`` it had when it was archived. A chat is archived while the two
are equal, so a new message brings it back by itself, whoever writes it.

A mark inside the session would have to be written into files a turn may be
holding (a channel chat's above all) and removed by everyone who adds a
message; and archiving a hundred chats would rewrite a hundred full traces.
"""
from __future__ import annotations

import threading
from pathlib import Path

from app.storage.sessions import read_json, write_json


class ArchivedChats:
    def __init__(self, base_dir: Path):
        self._path = Path(base_dir) / "archived.json"
        self._lock = threading.Lock()

    def mark(self, rows: list[dict]) -> list[dict]:
        """The listing with ``archived`` on every row. Copies: the summaries
        are cached by the session store."""
        marks = read_json(self._path) or {}
        return [{**row, "archived": marks.get(row["id"]) == row["updated_at"]}
                for row in rows]

    def set(self, rows: list[dict], ids: list[str], archived: bool) -> list[str]:
        """Archive or bring back those ``ids``, of the chats listed in
        ``rows``. Returns the ones that changed, which is what an undo needs."""
        wanted = set(ids)
        with self._lock:
            marked = self.mark(rows)
            changed = [row["id"] for row in marked
                       if row["id"] in wanted and row["archived"] != archived]
            # Rebuilt from the listing: the marks of deleted chats, and of
            # those a message brought back, go away here.
            keep = {row["id"]: row["updated_at"] for row in marked
                    if (archived if row["id"] in wanted else row["archived"])}
            if changed:
                write_json(self._path, keep)
        return changed
