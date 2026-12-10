"""Movement & pathfinding boundary tests."""

from __future__ import annotations

import pytest

from gridlock.engine.models import Pos, Side, Terrain
from gridlock.engine.rules import IllegalActionError, reachable_tiles, validate_move
from tests.helpers import flat, make_state


def _vanguard(r: int = 4, c: int = 4) -> dict:
    return {"id": "P0", "side": "P", "kind": "VANGUARD", "r": r, "c": c}


class TestReachableTiles:
    def test_open_field_bfs_radius(self):
        # Vanguard move=4 on an open field: every tile within manhattan 4.
        state = make_state(flat(9, 9), [_vanguard(4, 4)])
        unit = state.unit_by_id("P0")
        reach = reachable_tiles(state.terrain, state.units, unit)
        assert reach[unit.pos] == 0
        for r in range(9):
            for c in range(9):
                dist = abs(r - 4) + abs(c - 4)
                if dist <= 4:
                    assert Pos(r, c) in reach, f"({r},{c}) dist {dist} missing"
                else:
                    assert Pos(r, c) not in reach

    def test_water_and_mountain_block(self):
        rows = [
            "....",
            ".ww.",
            ".ww.",
            "....",
        ]
        state = make_state(rows, [_vanguard(0, 0)])
        unit = state.unit_by_id("P0")
        reach = reachable_tiles(state.terrain, state.units, unit)
        # Must route around the 2x2 water block; the direct diagonal is cut.
        # Water tiles must never be reachable.
        for pos in reach:
            assert state.terrain[pos.r][pos.c] is not Terrain.WATER
            assert state.terrain[pos.r][pos.c] is not Terrain.MOUNTAIN
        assert Pos(1, 1) not in reach and Pos(2, 2) not in reach
        # Detour tiles are reachable within move budget.
        assert Pos(3, 1) in reach

    def test_enemy_blocks_passage_and_stopping(self):
        rows = flat(5, 5)
        state = make_state(
            rows,
            [_vanguard(2, 2), {"id": "A0", "side": "A", "kind": "TANK", "r": 2, "c": 3}],
        )
        unit = state.unit_by_id("P0")
        reach = reachable_tiles(state.terrain, state.units, unit)
        assert Pos(2, 3) not in reach  # enemy tile: blocked
        # Cannot pass *through* the enemy either: right column beyond is
        # still reachable by going around, but the enemy tile itself is not.
        assert Pos(4, 4) in reach

    def test_friendly_traversable_but_not_stoppable(self):
        rows = flat(5, 5)
        state = make_state(
            rows,
            [_vanguard(2, 2), {"id": "P1", "side": "P", "kind": "TANK", "r": 2, "c": 3}],
        )
        unit = state.unit_by_id("P0")
        reach = reachable_tiles(state.terrain, state.units, unit)
        assert Pos(2, 3) not in reach  # cannot stop on friend
        assert Pos(2, 4) in reach  # but can pass through and stop beyond

    def test_no_move_when_flag_spent(self):
        state = make_state(flat(5, 5), [_vanguard(2, 2)])
        unit = state.unit_by_id("P0")
        unit.moved = True
        assert reachable_tiles(state.terrain, state.units, unit) == {}


class TestValidateMove:
    def test_legal_move(self):
        state = make_state(flat(6, 6), [_vanguard(3, 3)])
        unit = state.unit_by_id("P0")
        validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(3, 1))

    def test_out_of_range_rejected(self):
        state = make_state(flat(9, 9), [_vanguard(4, 4)])
        unit = state.unit_by_id("P0")
        # Distance 8 > move 4.
        with pytest.raises(IllegalActionError):
            validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(8, 8))
        # Distance exactly 4 is legal (boundary of the movement range).
        validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(4, 8))

    def test_off_board_rejected(self):
        state = make_state(flat(6, 6), [_vanguard(0, 0)])
        unit = state.unit_by_id("P0")
        with pytest.raises(IllegalActionError):
            validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(-1, 0))

    def test_moving_enemy_unit_rejected(self):
        state = make_state(flat(6, 6), [{"id": "A0", "side": "A", "kind": "TANK", "r": 3, "c": 3}])
        unit = state.unit_by_id("A0")
        with pytest.raises(IllegalActionError, match="belongs to"):
            validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(3, 2))

    def test_double_move_rejected(self):
        state = make_state(flat(6, 6), [_vanguard(3, 3)])
        unit = state.unit_by_id("P0")
        unit.moved = True
        with pytest.raises(IllegalActionError, match="already"):
            validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(3, 2))

    def test_move_onto_blocked_tile_rejected(self):
        rows = [
            "......",
            ".mm...",
            "......",
        ]
        state = make_state(rows, [_vanguard(2, 1)])
        unit = state.unit_by_id("P0")
        with pytest.raises(IllegalActionError):
            validate_move(state.terrain, state.units, unit, Side.PLAYER, Pos(1, 1))
