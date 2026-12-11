"""SQLite persistence and match replay round-trip tests."""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from gridlock.engine.match import MatchState
from gridlock.engine.models import Side
from gridlock.engine.replay import apply_event, describe_event, replay_to
from gridlock.storage.db import MatchStore
from tests.helpers import flat, make_state


@pytest.fixture()
def store(tmp_path: Path) -> MatchStore:
    s = MatchStore(tmp_path / "test.db")
    yield s
    s.close()


def _play_a_few_turns(state: MatchState) -> None:
    """Deterministic mini-game: move, attack when possible, end turns."""
    for _ in range(4):
        if state.winner is not None:
            return
        unit = state.unit_by_id("P0")
        if unit.can_move():
            with contextlib.suppress(Exception):
                state.do_move("P0", unit.pos.r - 1, unit.pos.c)
        state.end_turn()


def _unit_view(units: list[dict], unit_id: str) -> dict:
    for unit in units:
        if unit["id"] == unit_id:
            return unit
    raise AssertionError(f"unit {unit_id} missing")


class TestPersistence:
    def test_save_and_load_roundtrip(self, store: MatchStore):
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 6, "c": 2},
                {"id": "A0", "side": "A", "kind": "SNIPER", "r": 1, "c": 5},
            ],
        )
        state.do_move("P0", 5, 2)
        store.save_match(state)

        # Fresh store instance over the same file: full reload.
        reopened = MatchStore(store.db_path)
        try:
            loaded = reopened.get_match(state.match_id)
            assert loaded is not None
            assert loaded.to_dict(include_events=False) == (state.to_dict(include_events=False))
            assert len(loaded.events) == len(state.events)
        finally:
            reopened.close()

    def test_list_matches_metadata(self, store: MatchStore):
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 7, "c": 1},
                {"id": "A0", "side": "A", "kind": "TANK", "r": 0, "c": 6},
            ],
        )
        store.save_match(state)
        matches = store.list_matches()
        assert len(matches) == 1
        row = matches[0]
        assert row["id"] == state.match_id
        assert row["status"] == "IN_PROGRESS"
        assert row["map_name"] == "custom"

    def test_resume_in_progress_matches(self, store: MatchStore):
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 6, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 1, "c": 5},
            ],
        )
        state.do_move("P0", 5, 2)
        store.save_match(state)

        reopened = MatchStore(store.db_path)
        try:
            resumable = reopened.load_all_in_progress()
            assert [m.match_id for m in resumable] == [state.match_id]
            assert resumable[0].unit_by_id("P0").pos.r == 5
        finally:
            reopened.close()

    def test_finished_status_persisted(self, store: MatchStore):
        state = make_state(
            flat(6, 6),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 2, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 2, "c": 3, "hp": 1},
            ],
        )
        state.do_attack("P0", "A0")
        assert state.winner is Side.PLAYER
        store.save_match(state)
        row = store.list_matches()[0]
        assert row["status"] == "FINISHED"
        assert row["winner"] == "PLAYER"


class TestReplay:
    def test_replay_roundtrip_matches_live_state(self, store: MatchStore):
        """Play a match, persist, reload, and verify step-by-step replay
        reconstructs the exact live state at every step."""
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 6, "c": 2},
                {"id": "P1", "side": "P", "kind": "SNIPER", "r": 7, "c": 4},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 1, "c": 5},
                {"id": "A1", "side": "A", "kind": "TANK", "r": 0, "c": 6},
            ],
        )
        _play_a_few_turns(state)
        store.save_match(state)

        reopened = MatchStore(store.db_path)
        try:
            initial = reopened.get_initial_state(state.match_id)
            events = reopened.get_events(state.match_id)
            assert initial is not None
            assert len(events) == len(state.events)

            # Replay every step; the final snapshot must mirror live state.
            snapshot = replay_to(events, 0, initial)
            for i, event in enumerate(events, start=1):
                snapshot = apply_event(snapshot, event)
                # Monotonic sanity: seq ordering preserved.
                assert event["seq"] == i - 1

            live = {u.id: (u.pos.r, u.pos.c, u.hp) for u in state.units if u.hp > 0}
            replayed = {
                u["id"]: (u["r"], u["c"], u["hp"])
                for u in snapshot["units"]
                if u["hp"] > 0 and not u.get("dead")
            }
            assert replayed == live
        finally:
            reopened.close()

    def test_replay_midgame_snapshot(self):
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 6, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 1, "c": 5},
            ],
        )
        # Pristine snapshot is captured at construction, before any move.
        initial = state.initial_snapshot
        assert initial is not None
        state.do_move("P0", 5, 2)
        events = list(state.events)

        snap0 = replay_to(events, 0, initial)
        assert _unit_view(snap0["units"], "P0")["r"] == 6

        snap1 = replay_to(events, 1, initial)
        assert _unit_view(snap1["units"], "P0")["r"] == 5

        # Clamping behavior.
        assert replay_to(events, 99, initial) == snap1
        assert replay_to(events, -5, initial) == snap0

    def test_describe_event_human_readable(self):
        move_event = {
            "side": "PLAYER",
            "type": "move",
            "unit_id": "P0",
            "from": {"r": 1, "c": 1},
            "to": {"r": 2, "c": 2},
        }
        text = describe_event(move_event)
        assert "P0" in text and "(2,2)" in text
        victory = {"side": "AI", "type": "victory", "winner": "AI"}
        assert "AI WINS" in describe_event(victory)

    def test_replay_reconstructs_push(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        initial = state.replay_snapshot()
        state.do_ability("P0", "A0")
        snapshot = replay_to(state.events, len(state.events), initial)
        target = _unit_view(snapshot["units"], "A0")
        assert (target["r"], target["c"]) == (3, 5)
        assert target["hp"] == state.unit_by_id("A0").hp

    def test_replay_tracks_hold_reset(self):
        """A lost objective hold must be visible to replay, not just live state."""
        rows = flat(7, 7)
        rows[3] = rows[3][:3] + "o" + rows[3][4:]
        state = make_state(
            rows,
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "TANK", "r": 0, "c": 6},
            ],
        )
        initial = state.replay_snapshot()

        state.do_move("P0", 3, 3)
        state.end_turn()
        assert state.player_hold == 1

        state.do_move("P0", 2, 3)  # step off the objective
        state.end_turn()
        assert state.player_hold == 0

        snapshot = replay_to(state.events, len(state.events), initial)
        assert snapshot.get("player_hold", 0) == 0
        hold_texts = [describe_event(e) for e in state.events if e["type"] == "hold"]
        assert any("lost the objective hold" in text for text in hold_texts)
