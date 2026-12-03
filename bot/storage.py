from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _encode_locations(locations: list[str] | None) -> str | None:
    if locations is None:
        return None
    return ",".join(sorted({loc.lower() for loc in locations if loc}))


def _decode_locations(raw: str | None) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if not raw.strip():
        return ()
    return tuple(sorted(part.strip().lower() for part in raw.split(",") if part.strip()))


@dataclass(frozen=True)
class Watch:
    id: int
    chat_id: int
    server_type: str
    location: str  # "any" or location code like "fsn1"
    last_available_locations: tuple[str, ...] | None
    created_at: str
    last_checked_at: str | None
    last_notified_at: str | None


class WatchStorage:
    """SQLite persistence for user server watches and notification state."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    server_type TEXT NOT NULL,
                    location TEXT NOT NULL,
                    last_available_locations TEXT,
                    created_at TEXT NOT NULL,
                    last_checked_at TEXT,
                    last_notified_at TEXT,
                    UNIQUE(chat_id, server_type, location)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_watches_chat_id ON watches(chat_id)"
            )

    @staticmethod
    def _row_to_watch(row: sqlite3.Row) -> Watch:
        return Watch(
            id=int(row["id"]),
            chat_id=int(row["chat_id"]),
            server_type=str(row["server_type"]),
            location=str(row["location"]),
            last_available_locations=_decode_locations(row["last_available_locations"]),
            created_at=str(row["created_at"]),
            last_checked_at=row["last_checked_at"],
            last_notified_at=row["last_notified_at"],
        )

    def add_watch(
        self,
        chat_id: int,
        server_type: str,
        location: str = "any",
        initial_available_locations: list[str] | None = None,
    ) -> tuple[Watch, bool]:
        """Add a watch. Returns (watch, created)."""
        st = server_type.strip().lower()
        loc = (location or "any").strip().lower()
        now = _utc_now_iso()
        encoded_initial = _encode_locations(initial_available_locations)
        checked_at = now if initial_available_locations is not None else None

        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM watches
                WHERE chat_id = ? AND server_type = ? AND location = ?
                """,
                (chat_id, st, loc),
            ).fetchone()
            if existing is not None:
                return self._row_to_watch(existing), False

            cursor = conn.execute(
                """
                INSERT INTO watches (
                    chat_id, server_type, location,
                    last_available_locations, created_at, last_checked_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (chat_id, st, loc, encoded_initial, now, checked_at),
            )
            watch_id = cursor.lastrowid
            row = conn.execute(
                "SELECT * FROM watches WHERE id = ?",
                (watch_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_watch(row), True

    def remove_watch(
        self,
        chat_id: int,
        server_type: str,
        location: str = "any",
    ) -> bool:
        st = server_type.strip().lower()
        loc = (location or "any").strip().lower()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                DELETE FROM watches
                WHERE chat_id = ? AND server_type = ? AND location = ?
                """,
                (chat_id, st, loc),
            )
            return cursor.rowcount > 0

    def remove_watch_by_id(self, chat_id: int, watch_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM watches WHERE id = ? AND chat_id = ?",
                (watch_id, chat_id),
            )
            return cursor.rowcount > 0

    def list_watches(self, chat_id: int | None = None) -> list[Watch]:
        with self._connect() as conn:
            if chat_id is None:
                rows = conn.execute(
                    "SELECT * FROM watches ORDER BY id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM watches WHERE chat_id = ? ORDER BY id ASC",
                    (chat_id,),
                ).fetchall()
            return [self._row_to_watch(row) for row in rows]

    def update_check_state(
        self,
        watch_id: int,
        available_locations: list[str],
        notified: bool = False,
    ) -> None:
        now = _utc_now_iso()
        encoded = _encode_locations(available_locations)
        with self._connect() as conn:
            if notified:
                conn.execute(
                    """
                    UPDATE watches
                    SET last_available_locations = ?,
                        last_checked_at = ?,
                        last_notified_at = ?
                    WHERE id = ?
                    """,
                    (encoded, now, now, watch_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE watches
                    SET last_available_locations = ?,
                        last_checked_at = ?
                    WHERE id = ?
                    """,
                    (encoded, now, watch_id),
                )
