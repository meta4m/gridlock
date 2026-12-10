"""Strict state validation: illegal actions must be rejected clearly."""

from __future__ import annotations

import pytest

from gridlock.engine.match import MatchState
from gridlock.engine.models import Pos
from gridlock.engine.rules import IllegalActionError
from tests.helpers import flat, make_state


def _scenario() -> MatchState:
    """Standard setup: player vanguard P0 at (3,3), enemy A0 at (3,4),
    enemy sniper far away."""
    return make_state(
        flat(8, 8),
        [
            {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
            {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            {"id": "A1", "side": "A", "kind": "SNIPER", "r": 7, "c": 7},
        ],
    )


class TestIllegalMoves:
    def test_out_of_range_move_rejected(self):
        state = _scenario()
        with pytest.raises(IllegalActionError, match="not reachable"):
            state.do_move("P0", 7, 7)

    def test_move_onto_enemy_rejected(self):
        state = _scenario()
        with pytest.raises(IllegalActionError):
            state.do_move("P0", 3, 4)

    def test_move_to_own_tile_rejected(self):
        state = _scenario()
        unit = state.unit_by_id("P0")
        with pytest.raises(IllegalActionError, match="already at"):
            state.do_move("P0", unit.pos.r, unit.pos.c)

    def test_moving_ai_unit_rejected(self):
        state = _scenario()
        with pytest.raises(IllegalActionError, match="belongs to"):
            state.do_move("A0", 2, 4)

    def test_double_move_rejected(self):
        state = _scenario()
        state.do_move("P0", 3, 2)
        with pytest.raises(IllegalActionError, match="already"):
            state.do_move("P0", 3, 1)

    def test_unknown_unit_rejected(self):
        state = _scenario()
        with pytest.raises(IllegalActionError, match="Unknown unit"):
            state.do_move("ZZ9", 3, 2)

    def test_action_during_ai_phase_rejected(self):
        state = _scenario()
        state.phase = "AI"
        with pytest.raises(IllegalActionError, match="not the player phase"):
            state.do_move("P0", 3, 2)


class TestIllegalAttacks:
    def test_out_of_range_attack_rejected(self):
        state = _scenario()
        # Vanguard range is 1; A1 is far away.
        with pytest.raises(IllegalActionError, match="out of range"):
            state.do_attack("P0", "A1")

    def test_attacking_friendly_rejected(self):
        state = make_state(
            flat(6, 6),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
                {"id": "P1", "side": "P", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        with pytest.raises(IllegalActionError, match="friendly"):
            state.do_attack("P0", "P1")

    def test_attacking_with_enemy_unit_rejected(self):
        state = _scenario()
        with pytest.raises(IllegalActionError, match="belongs to"):
            state.do_attack("A0", "P0")

    def test_double_attack_rejected(self):
        state = _scenario()
        state.do_attack("P0", "A0")
        with pytest.raises(IllegalActionError, match="already attacked"):
            state.do_attack("P0", "A0")

    def test_sniper_min_range_blocks_adjacent_attack(self):
        state = make_state(
            flat(6, 6),
            [
                {"id": "P0", "side": "P", "kind": "SNIPER", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        with pytest.raises(IllegalActionError, match="out of range"):
            state.do_attack("P0", "A0")

    def test_move_then_attack_in_same_turn_allowed(self):
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        state.do_move("P0", 3, 3)  # step adjacent to the enemy
        event = state.do_attack("P0", "A0")  # then strike with the last AP
        assert event["type"] == "attack"
        assert event["damage"] == 4


class TestWaitAndTurnRules:
    def test_wait_consumes_all_ap(self):
        state = _scenario()
        state.do_wait("P0")
        unit = state.unit_by_id("P0")
        assert unit.ap == 0
        with pytest.raises(IllegalActionError):
            state.do_wait("P0")

    def test_wait_after_full_ap_spend_rejected(self):
        state = _scenario()
        state.do_attack("P0", "A0")  # 1 AP left after attacking
        state.do_wait("P0")  # legal: waits out the remaining AP
        with pytest.raises(IllegalActionError, match="already finished"):
            state.do_wait("P0")  # 0 AP left: rejected

    def test_end_turn_advances_and_resets_flags(self):
        state = _scenario()
        state.do_move("P0", 3, 2)
        events = state.end_turn()
        assert state.turn == 2
        assert state.phase == "PLAYER"
        assert state.unit_by_id("P0").ap == 2
        assert any(e["type"] == "end_turn" for e in events)
        assert any(e["side"] == "AI" for e in events)


class TestUndo:
    def test_undo_restores_position_and_truncates_log(self):
        state = _scenario()
        events_before = len(state.events)
        state.do_move("P0", 3, 2)
        assert len(state.events) == events_before + 1
        assert state.can_undo()
        assert state.undo() is True
        assert state.unit_by_id("P0").pos == Pos(3, 3)
        assert state.unit_by_id("P0").ap == 2
        # The event log must shrink back in lockstep with the state,
        # otherwise replays would diverge from live state.
        assert len(state.events) == events_before

    def test_undo_chain(self):
        state = _scenario()
        state.do_move("P0", 3, 2)  # snapshot 1
        state.do_wait("P0")  # snapshot 2 (legal: 1 AP left after moving)
        with pytest.raises(IllegalActionError):
            state.do_wait("P0")  # fails; must not consume an undo step
        assert state.can_undo() is True
        state.undo()  # revert the wait
        assert state.unit_by_id("P0").pos == Pos(3, 2)
        assert state.unit_by_id("P0").ap == 1
        state.undo()  # revert the move
        assert state.unit_by_id("P0").pos == Pos(3, 3)
        assert state.unit_by_id("P0").ap == 2
        assert state.can_undo() is False

    def test_failed_action_does_not_consume_undo(self):
        state = _scenario()
        with pytest.raises(IllegalActionError):
            state.do_move("P0", 7, 7)  # out of range
        assert state.can_undo() is False
        assert state.undo() is False

    def test_undo_unavailable_after_end_turn(self):
        state = _scenario()
        state.do_move("P0", 3, 2)
        state.end_turn()
        assert state.can_undo() is False
        assert state.undo() is False
