"""Shared test helpers: quick construction of custom board scenarios."""

from __future__ import annotations

from gridlock.engine.match import MatchState
from gridlock.engine.models import UNIT_STATS, Pos, Side, Terrain, Unit, UnitKind

_CHARS: dict[str, Terrain] = {
    ".": Terrain.PLAIN,
    "f": Terrain.FOREST,
    "m": Terrain.MOUNTAIN,
    "w": Terrain.WATER,
    "h": Terrain.HIGHLAND,
    "o": Terrain.OBJECTIVE,
}


def make_state(
    rows: list[str],
    units: list[dict],
    match_id: str = "test-match",
    difficulty: str = "normal",
) -> MatchState:
    """Build a MatchState from ASCII terrain rows and unit specs.

    Each unit spec: ``{"id", "side", "kind", "r", "c", "hp"?}`` where side is
    "P"/"A" and kind a UnitKind value. HP defaults to the kind's max.
    """
    width = len(rows[0])
    for row in rows:
        assert len(row) == width, "ragged test map"
    terrain = [[_CHARS[ch] for ch in row] for row in rows]
    unit_objects: list[Unit] = []
    for spec in units:
        kind = UnitKind(spec["kind"])
        side = Side.PLAYER if spec["side"] == "P" else Side.AI
        unit_objects.append(
            Unit(
                id=spec["id"],
                side=side,
                kind=kind,
                pos=Pos(r=spec["r"], c=spec["c"]),
                hp=spec.get("hp", UNIT_STATS[kind].max_hp),
            )
        )
    return MatchState(
        match_id=match_id,
        map_name="custom",
        difficulty=difficulty,
        terrain=terrain,
        units=unit_objects,
    )


def flat(rows: int, cols: int) -> list[str]:
    return ["." * cols for _ in range(rows)]
