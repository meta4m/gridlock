"""Map presets.

Each preset is defined by ASCII art rows:

=====  ======  ==================================
Char   Terrain
=====  ======  ==================================
.        Open Ground
f        Forest (cover: -2 damage taken)
m        Mountain (impassable)
w        Water (impassable)
h        High Ground (+2 attack power)
o        Capture Point objective
=====  ======  ==================================

Terrain and unit placement are 180-degree rotationally symmetric so neither
side has an advantage. Only player spawns are declared; AI spawns are derived
by mirroring the player layout.
"""

from __future__ import annotations

from dataclasses import dataclass

from gridlock.engine.models import Pos, Terrain

_TERRAIN_CHARS: dict[str, Terrain] = {
    ".": Terrain.PLAIN,
    "f": Terrain.FOREST,
    "m": Terrain.MOUNTAIN,
    "w": Terrain.WATER,
    "h": Terrain.HIGHLAND,
    "o": Terrain.OBJECTIVE,
}


@dataclass(frozen=True)
class UnitSpawn:
    kind: str  # matches UnitKind values
    pos: Pos


@dataclass(frozen=True)
class MapPreset:
    name: str
    label: str
    rows: list[str]
    player_spawns: list[UnitSpawn]

    @property
    def height(self) -> int:
        return len(self.rows)

    @property
    def width(self) -> int:
        return len(self.rows[0])

    def terrain_grid(self) -> list[list[Terrain]]:
        return [[_TERRAIN_CHARS[ch] for ch in row] for row in self.rows]

    def mirrored_ai_spawns(self) -> list[UnitSpawn]:
        """AI spawns mirrored 180 degrees from the player layout."""
        return [
            UnitSpawn(
                kind=spawn.kind,
                pos=Pos(
                    r=self.height - 1 - spawn.pos.r,
                    c=self.width - 1 - spawn.pos.c,
                ),
            )
            for spawn in self.player_spawns
        ]


def _preset(name: str, label: str, rows: list[str], spawns: list[UnitSpawn]) -> MapPreset:
    width = len(rows[0])
    for row in rows:
        if len(row) != width:
            raise ValueError(f"Preset '{name}' has ragged rows.")
        for ch in row:
            if ch not in _TERRAIN_CHARS:
                raise ValueError(f"Preset '{name}' has unknown terrain char '{ch}'.")
    return MapPreset(name=name, label=label, rows=rows, player_spawns=spawns)


MAP_PRESETS: dict[str, MapPreset] = {
    # Balanced arena: symmetric cover, two capture points near the center.
    "arena": _preset(
        "arena",
        "Arena (8x8, balanced cover)",
        [
            "..h..f..",
            ".f..m...",
            "...ff.w.",
            ".w.o..h.",
            ".h..o.w.",
            ".w.ff...",
            "...m..f.",
            "..f..h..",
        ],
        [
            UnitSpawn("VANGUARD", Pos(6, 2)),
            UnitSpawn("SNIPER", Pos(7, 4)),
            UnitSpawn("TANK", Pos(7, 1)),
        ],
    ),
    # River divides the board; choke points around the objectives.
    "crossfire": _preset(
        "crossfire",
        "Crossfire (8x8, river choke points)",
        [
            "h..f.m..",
            ".m..w..f",
            "..f.w...",
            "f.oww..h",
            "h..wwo.f",
            "...w.f..",
            "f..w..m.",
            "..m.f..h",
        ],
        [
            UnitSpawn("VANGUARD", Pos(6, 1)),
            UnitSpawn("SNIPER", Pos(7, 5)),
            UnitSpawn("TANK", Pos(6, 5)),
        ],
    ),
}


def get_preset(name: str) -> MapPreset:
    try:
        return MAP_PRESETS[name]
    except KeyError:
        raise ValueError(
            f"Unknown map '{name}'. Available: {', '.join(sorted(MAP_PRESETS))}"
        ) from None


def list_presets() -> list[dict[str, str]]:
    return [{"name": preset.name, "label": preset.label} for preset in MAP_PRESETS.values()]
