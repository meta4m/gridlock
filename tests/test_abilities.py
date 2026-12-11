"""Active unit abilities: Brace, Mark, and Push."""

from __future__ import annotations

import pytest

from gridlock.engine.models import BRACE_REDUCTION, MARK_BONUS, PUSH_DAMAGE, Pos
from gridlock.engine.rules import IllegalActionError, compute_damage
from tests.helpers import flat, make_state


class TestBrace:
    def test_brace_reduces_incoming_damage(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "TANK", "r": 3, "c": 4},
            ],
        )
        player = state.unit_by_id("P0")
        tank = state.unit_by_id("A0")
        before = compute_damage(state.terrain, tank, player)
        state.do_ability("P0")
        assert player.brace == BRACE_REDUCTION
        assert player.ability_used
        assert compute_damage(state.terrain, tank, player) == max(1, before - BRACE_REDUCTION)

    def test_brace_clears_at_next_player_turn(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "TANK", "r": 0, "c": 0},
            ],
        )
        state.do_ability("P0")
        assert state.unit_by_id("P0").brace == BRACE_REDUCTION
        state.end_turn()
        assert state.phase == "PLAYER"
        assert state.unit_by_id("P0").brace == 0


class TestMark:
    def test_mark_adds_bonus_to_next_attack(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "SNIPER", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 5},
            ],
        )
        sniper = state.unit_by_id("P0")
        target = state.unit_by_id("A0")
        before = compute_damage(state.terrain, sniper, target)
        state.do_ability("P0", "A0")
        assert target.marked
        assert compute_damage(state.terrain, sniper, target) == before + MARK_BONUS
        # Attacking consumes the mark.
        state.do_attack("P0", "A0")
        assert not target.marked

    def test_mark_requires_target_in_range(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "SNIPER", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 0, "c": 0},
            ],
        )
        with pytest.raises(IllegalActionError, match="out of range"):
            state.do_ability("P0", "A0")


class TestPush:
    def test_push_damages_and_knocks_back(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        target = state.unit_by_id("A0")
        hp = target.hp
        state.do_ability("P0", "A0")
        assert target.hp == max(0, hp - PUSH_DAMAGE)
        assert target.pos == Pos(3, 5)

    def test_push_blocked_by_board_edge(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 1},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 0},
            ],
        )
        target = state.unit_by_id("A0")
        state.do_ability("P0", "A0")
        assert target.pos == Pos(3, 0)  # cannot be pushed off the board

    def test_push_requires_adjacent(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 0, "c": 0},
            ],
        )
        with pytest.raises(IllegalActionError, match="adjacent"):
            state.do_ability("P0", "A0")


class TestAbilityLimits:
    def test_ability_once_per_turn(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 0, "c": 0},
            ],
        )
        state.do_ability("P0")
        with pytest.raises(IllegalActionError, match="already used"):
            state.do_ability("P0")

    def test_orders_expose_ability(self):
        state = make_state(
            flat(7, 7),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        orders = state.orders_for("P0")
        assert orders["ability"]["kind"] == "PUSH"
        assert orders["ability"]["usable"] is True
        assert [t["target_id"] for t in orders["ability"]["targets"]] == ["A0"]
