"""SQLite persistence for matches and their structured event logs."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gridlock.engine.match import MatchState

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent.parent / "gridlock.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    status        TEXT NOT NULL,
    map_name      TEXT NOT NULL,
    difficulty    TEXT NOT NULL,
    turn          INTEGER NOT NULL,
    winner        TEXT,
    config        TEXT NOT NULL,
    initial_state TEXT NOT NULL,
    current_state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    seq      INTEGER NOT NULL,
    side     TEXT NOT NULL,
    type     TEXT NOT NULL,
    payload  TEXT NOT NULL,
    PRIMARY KEY (match_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_match ON events(match_id, seq);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class MatchStore:
    """Thin, typed wrapper around the SQLite match/event tables."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: the FastAPI TestClient (and uvicorn's
        # threadpool) may call us from worker threads. All access is
        # serialized through self._lock.
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def save_match(self, state: MatchState) -> None:
        """Upsert the match row and rewrite its event log atomically."""
        status = "FINISHED" if state.winner is not None else "IN_PROGRESS"
        config = json.dumps({"map_name": state.map_name, "difficulty": state.difficulty})
        # Prefer the construction-time pristine snapshot. Mid-game
        # reconstructions (resume/undo) yield None, but ON CONFLICT never
        # overwrites an existing initial_state, so the original is preserved.
        pristine = state.initial_snapshot
        initial = json.dumps(pristine if pristine is not None else state.replay_snapshot())
        current = json.dumps(state.to_dict(include_events=False))
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO matches (id, created_at, updated_at, status, map_name,
                                     difficulty, turn, winner, config,
                                     initial_state, current_state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at=excluded.updated_at,
                    status=excluded.status,
                    turn=excluded.turn,
                    winner=excluded.winner,
                    current_state=excluded.current_state
                """,
                (
                    state.match_id,
                    state.created_at,
                    _now(),
                    status,
                    state.map_name,
                    state.difficulty,
                    state.turn,
                    state.winner.value if state.winner else None,
                    config,
                    initial,
                    current,
                ),
            )
            self._conn.execute("DELETE FROM events WHERE match_id = ?", (state.match_id,))
            self._conn.executemany(
                """
                INSERT INTO events (match_id, seq, side, type, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        state.match_id,
                        int(event["seq"]),
                        str(event.get("side", "")),
                        str(event.get("type", "")),
                        json.dumps(event),
                    )
                    for event in state.events
                ],
            )

    # ------------------------------------------------------------------

    def list_matches(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, created_at, updated_at, status, map_name, difficulty,
                       turn, winner
                FROM matches ORDER BY updated_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_match(self, match_id: str) -> MatchState | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT current_state FROM matches WHERE id = ?", (match_id,)
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["current_state"])
        data["events"] = self.get_events(match_id)
        return MatchState.from_dict(data)

    def get_events(self, match_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM events WHERE match_id = ? ORDER BY seq",
                (match_id,),
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def get_initial_state(self, match_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT initial_state FROM matches WHERE id = ?", (match_id,)
            ).fetchone()
        if row is None:
            return None
        parsed: dict[str, Any] = json.loads(row["initial_state"])
        return parsed

    def match_exists(self, match_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM matches WHERE id = ?", (match_id,)).fetchone()
        return row is not None

    def load_all_in_progress(self) -> list[MatchState]:
        """Resume every unfinished match (used at server start)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM matches WHERE status = 'IN_PROGRESS' ORDER BY updated_at"
            ).fetchall()
        states: list[MatchState] = []
        for row in rows:
            state = self.get_match(row["id"])
            if state is not None:
                states.append(state)
        return states


def open_store(db_path: Path | None = None) -> MatchStore:
    return MatchStore(db_path)
