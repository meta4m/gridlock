"""Terrain modifiers, deterministic combat math, and win conditions."""

from __future__ import annotations

from gridlock.engine.match import HOLD_TURNS_TO_WIN
from gridlock.engine.models import Side
from gridlock.engine.rules import compute_damage, resolve_attack
from tests.helpers import flat, make_state


def _units():
    return [
        {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3},
        {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
    ]


class TestCombatMath:
    def test_base_damage(self):
        # Vanguard power 5 - Vanguard armor 1 = 4 on open ground.
        state = make_state(flat(6, 6), _units())
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        assert compute_damage(state.terrain, attacker, defender) == 4

    def test_high_ground_attack_bonus(self):
        rows = flat(6, 6)
        rows[3] = rows[3][:3] + "h" + rows[3][4:]
        state = make_state(rows, _units())
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        assert compute_damage(state.terrain, attacker, defender) == 6

    def test_forest_cover_reduces_damage(self):
        rows = flat(6, 6)
        rows[3] = rows[3][:4] + "f" + rows[3][5:]
        state = make_state(rows, _units())
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        assert compute_damage(state.terrain, attacker, defender) == 2

    def test_high_ground_minus_forest(self):
        rows = flat(6, 6)
        rows[3] = rows[3][:3] + "hf" + rows[3][5:]
        state = make_state(rows, _units())
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        # 5 + 2 - 1 - 2 = 4
        assert compute_damage(state.terrain, attacker, defender) == 4

    def test_minimum_damage_is_one(self):
        # Sniper (power 6) vs Tank (armor 3) in forest: 6 - 3 - 2 = 1.
        rows = flat(6, 6)
        rows[3] = rows[3][:4] + "f" + rows[3][5:]
        state = make_state(
            rows,
            [
                {"id": "P0", "side": "P", "kind": "SNIPER", "r": 3, "c": 1},
                {"id": "A0", "side": "A", "kind": "TANK", "r": 3, "c": 4},
            ],
        )
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        assert compute_damage(state.terrain, attacker, defender) == 1

    def test_sniper_cannot_hit_adjacent(self):
        from gridlock.engine.rules import attackable_targets

        state = make_state(
            flat(6, 6),
            [
                {"id": "P0", "side": "P", "kind": "SNIPER", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
            ],
        )
        attacker = state.unit_by_id("P0")
        assert attackable_targets(state.units, attacker) == []

    def test_resolve_attack_marks_and_damages(self):
        state = make_state(flat(6, 6), _units())
        attacker = state.unit_by_id("P0")
        defender = state.unit_by_id("A0")
        damage = resolve_attack(state.terrain, attacker, defender)
        assert damage == 4
        assert defender.hp == 12 - 4
        assert attacker.attacked is True


class TestWinConditions:
    def test_elimination_wins(self):
        state = make_state(
            flat(6, 6),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 3, "c": 3},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4, "hp": 2},
            ],
        )
        event = state.do_attack("P0", "A0")
        assert event["killed"] is True
        assert state.winner is Side.PLAYER
        assert state.phase == "FINISHED"
        assert state.events[-1]["type"] == "victory"
        # No further actions allowed after the match is over.
        try:
            state.do_wait("P0")
            raised = False
        except Exception:
            raised = True
        assert raised

    def test_objective_hold_wins_after_two_turns(self):
        rows = flat(7, 7)
        rows[3] = rows[3][:3] + "o" + rows[3][4:]
        state = make_state(
            rows,
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 0, "c": 6},
            ],
        )
        # Move onto the objective, then end the turn: hold 1/2.
        state.do_move("P0", 3, 3)
        state.end_turn()
        assert state.winner is None
        assert state.player_hold == 1

        # Turn 2: hold again -> victory.
        state.do_wait("P0")
        state.end_turn()
        assert state.winner is Side.PLAYER
        assert state.player_hold == HOLD_TURNS_TO_WIN

    def test_leaving_objective_resets_hold(self):
        rows = flat(7, 7)
        rows[3] = rows[3][:3] + "o" + rows[3][4:]
        state = make_state(
            rows,
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 0, "c": 6},
            ],
        )
        state.do_move("P0", 3, 3)
        state.end_turn()
        assert state.player_hold == 1
        # Step off the objective and end the turn: hold resets to 0.
        state.do_move("P0", 2, 3)
        state.end_turn()
        assert state.player_hold == 0
        assert state.winner is None

    def test_mutual_elimination_is_a_draw(self):
        state = make_state(
            flat(5, 5),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 2, "c": 2},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 2, "c": 3},
            ],
        )
        for unit in state.units:
            unit.hp = 0
        state._check_victory()
        assert state.winner is None
        assert state.draw is True
        assert state.phase == "FINISHED"
        assert state.events[-1]["type"] == "draw"

    def test_ai_hold_progress_tracked(self):
        rows = flat(7, 7)
        rows[3] = rows[3][:3] + "o" + rows[3][4:]
        state = make_state(
            rows,
            [
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 2},
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 6, "c": 6},
            ],
        )
        state.end_turn()  # AI moves toward player; may or may not take objective
        # Regardless of AI behavior the state must remain consistent.
        assert state.phase in ("PLAYER", "FINISHED")
        assert state.ai_hold in (0, 1)
