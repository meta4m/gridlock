"""AI turn execution, determinism, and heuristic behaviour tests."""

from __future__ import annotations

import contextlib

from gridlock.engine import ai
from gridlock.engine.match import MatchState
from gridlock.engine.models import Pos, Side
from tests.helpers import flat, make_state


def _standard_ai_state(difficulty: str = "normal") -> MatchState:
    preset = MatchState.new(map_name="arena", difficulty=difficulty)
    return preset


class TestAiTurnExecution:
    def test_ai_turn_produces_valid_events(self):
        state = _standard_ai_state()
        before = len(state.events)
        state.end_turn()  # runs a full AI phase
        ai_events = [e for e in state.events[before:] if e["side"] == "AI"]
        assert ai_events, "AI must act on its turn"
        for event in ai_events:
            assert event["type"] in {"move", "attack", "wait", "ability"}
            assert event["turn"] == 1

    def test_all_ai_units_act_or_wait(self):
        state = _standard_ai_state()
        state.end_turn()
        acted = {e["unit_id"] for e in state.events if e["side"] == "AI"}
        ai_ids = {u.id for u in state.units if u.side is Side.AI and u.hp > 0}
        assert acted == ai_ids

    def test_no_crash_on_any_difficulty(self):
        for difficulty in ("easy", "normal", "hard"):
            state = _standard_ai_state(difficulty)
            state.end_turn()
            assert state.phase in ("PLAYER", "FINISHED")

    def test_determinism_same_state_same_events(self):
        events_a = []
        events_b = []
        for sink in (events_a, events_b):
            state = _standard_ai_state("hard")
            state.end_turn()
            sink.extend(
                (e["type"], e.get("unit_id"), e.get("to"), e.get("target_id"))
                for e in state.events
                if e["side"] == "AI"
            )
        assert events_a == events_b
        assert events_a, "deterministic run must still produce actions"

    def test_determinism_across_full_games(self):
        def play_out() -> list:
            state = _standard_ai_state("normal")
            # Player does something simple and identical every turn.
            for _ in range(6):
                if state.winner is not None:
                    break
                with contextlib.suppress(Exception):
                    # Unit may be dead or already spent this turn.
                    state.do_move(
                        "P0", state.unit_by_id("P0").pos.r, state.unit_by_id("P0").pos.c - 1
                    )
                state.end_turn()
            return [
                (e["type"], e.get("unit_id"), e.get("to"), e.get("target_id")) for e in state.events
            ]

        assert play_out() == play_out()


class TestAiHeuristics:
    def test_ai_finishes_low_hp_unit(self):
        # AI vanguard adjacent to a 1-HP player unit: focus fire must kill it.
        state = make_state(
            flat(8, 8),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 3, "c": 3, "hp": 1},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 4},
                {"id": "A1", "side": "A", "kind": "TANK", "r": 6, "c": 6},
            ],
        )
        state.end_turn()
        attacks = [e for e in state.events if e["side"] == "AI" and e["type"] == "attack"]
        assert attacks, "AI should attack the adjacent wounded unit"
        assert attacks[0]["target_id"] == "P0"
        assert attacks[0]["killed"] is True
        assert state.winner is Side.AI

    def test_ai_moves_toward_objective_when_about_to_win_hold(self):
        # AI already holds 1/2; a vanguard one step from the objective must
        # take it rather than chase the player.
        rows = flat(8, 8)
        rows[3] = rows[3][:3] + "o" + rows[3][4:]
        state = make_state(
            rows,
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 7, "c": 7},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 3, "c": 2},
            ],
        )
        state.ai_hold = 1
        state.end_turn()
        a0 = state.unit_by_id("A0")
        assert a0.pos == Pos(3, 3), "AI must step onto the objective to finish the hold"
        # ...and holding it at end of the AI phase should win or progress.
        assert state.ai_hold == 2 or state.winner is Side.AI

    def test_ai_avoids_deep_threat_when_hurt(self):
        # A badly hurt AI unit should not park next to (or lunge at) a
        # full-HP player tank when safer ground exists.
        state = make_state(
            flat(9, 9),
            [
                {"id": "P0", "side": "P", "kind": "TANK", "r": 4, "c": 4},
                {"id": "A0", "side": "A", "kind": "VANGUARD", "r": 4, "c": 6, "hp": 2},
            ],
        )
        start_distance = state.unit_by_id("A0").pos.manhattan(state.unit_by_id("P0").pos)
        state.end_turn()
        a0 = state.unit_by_id("A0")
        tank = state.unit_by_id("P0")
        distance = a0.pos.manhattan(tank.pos)
        # Tank reach is manhattan 3 (move 2 + range 1) and would kill this
        # 2-HP unit; the AI must end its move out of that zone.
        assert distance > start_distance
        assert distance >= 3

    def test_threat_map_covers_attack_reach(self):
        state = make_state(
            flat(9, 9),
            [
                {"id": "P0", "side": "P", "kind": "VANGUARD", "r": 4, "c": 4},
            ],
        )
        threat = ai.build_threat_map(state, Side.PLAYER)
        # Vanguard: move 4 + range 1 -> every tile within manhattan 5.
        assert threat.get(Pos(4, 4), 0) > 0
        for pos in threat:
            assert pos.manhattan(Pos(4, 4)) <= 5
        assert Pos(4, 5) in threat  # adjacent strike tile
        assert Pos(0, 0) not in threat  # manhattan 8 away: unreachable

    def test_evaluate_board_symmetry(self):
        state = _standard_ai_state()
        # Identical armies -> evaluation from either side should mirror.
        assert ai.evaluate_board(state, Side.PLAYER) == 0.0
