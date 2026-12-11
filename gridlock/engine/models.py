"""Core data models for the Gridlock tactical engine.

Everything in this module is pure data + helpers: no I/O, no game flow.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Terrain(StrEnum):
    """Tile terrain types."""

    PLAIN = "PLAIN"
    FOREST = "FOREST"
    MOUNTAIN = "MOUNTAIN"
    WATER = "WATER"
    HIGHLAND = "HIGHLAND"
    OBJECTIVE = "OBJECTIVE"


class Side(StrEnum):
    """The two opposing factions."""

    PLAYER = "PLAYER"
    AI = "AI"

    def opponent(self) -> Side:
        return Side.AI if self is Side.PLAYER else Side.PLAYER


class UnitKind(StrEnum):
    """Distinct unit classes."""

    VANGUARD = "VANGUARD"
    SNIPER = "SNIPER"
    TANK = "TANK"


class Ability(StrEnum):
    """Active abilities, one per unit kind, usable once per turn for 1 AP."""

    BRACE = "BRACE"
    MARK = "MARK"
    PUSH = "PUSH"


UNIT_ABILITY: dict[UnitKind, Ability] = {
    UnitKind.VANGUARD: Ability.BRACE,
    UnitKind.SNIPER: Ability.MARK,
    UnitKind.TANK: Ability.PUSH,
}

ABILITY_LABELS: dict[Ability, str] = {
    Ability.BRACE: "Brace",
    Ability.MARK: "Mark",
    Ability.PUSH: "Push",
}

#: Extra damage dealt to a marked target, then the mark is consumed.
MARK_BONUS = 2
#: Flat damage reduction granted by Brace.
BRACE_REDUCTION = 3
#: Fixed damage dealt by Push.
PUSH_DAMAGE = 2

ABILITY_DESCRIPTIONS: dict[Ability, str] = {
    Ability.BRACE: f"Gain {BRACE_REDUCTION} damage reduction until your next turn.",
    Ability.MARK: f"Mark an enemy in range: the next attack on it deals +{MARK_BONUS} damage.",
    Ability.PUSH: (f"Deal {PUSH_DAMAGE} damage to an adjacent enemy and knock it back one tile."),
}


# ---------------------------------------------------------------------------
# Static data tables
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UnitStats:
    """Immutable base statistics for a unit kind."""

    max_hp: int
    move: int
    min_range: int
    max_range: int
    power: int
    armor: int


UNIT_STATS: dict[UnitKind, UnitStats] = {
    UnitKind.VANGUARD: UnitStats(max_hp=12, move=4, min_range=1, max_range=1, power=5, armor=1),
    UnitKind.SNIPER: UnitStats(max_hp=7, move=3, min_range=2, max_range=4, power=6, armor=0),
    UnitKind.TANK: UnitStats(max_hp=18, move=2, min_range=1, max_range=1, power=7, armor=3),
}

#: Flat damage reduction granted by standing terrain.
TERRAIN_DEFENSE: dict[Terrain, int] = {Terrain.FOREST: 2}

#: Extra attack power when the attacker stands on high ground.
HIGHLAND_ATTACK_BONUS = 2

#: Terrain that no unit may ever enter.
IMPASSABLE_TERRAIN = frozenset({Terrain.MOUNTAIN, Terrain.WATER})

#: Action points every unit gets at the start of its side's phase.
MAX_AP = 2

# ---------------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Pos:
    """An immutable grid coordinate (row, col), row 0 at the top."""

    r: int
    c: int

    def manhattan(self, other: Pos) -> int:
        return abs(self.r - other.r) + abs(self.c - other.c)

    def neighbors(self) -> Iterator[Pos]:
        for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            yield Pos(self.r + dr, self.c + dc)

    def as_tuple(self) -> tuple[int, int]:
        return (self.r, self.c)

    @staticmethod
    def from_tuple(value: tuple[int, int]) -> Pos:
        return Pos(r=value[0], c=value[1])


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------


@dataclass
class Unit:
    """A mutable unit on the board."""

    id: str
    side: Side
    kind: UnitKind
    pos: Pos
    hp: int
    moved: bool = False
    attacked: bool = False
    ability_used: bool = False
    brace: int = 0
    marked: bool = False

    @property
    def stats(self) -> UnitStats:
        return UNIT_STATS[self.kind]

    @property
    def ap(self) -> int:
        """Remaining action points (move / attack / ability each cost 1)."""
        spent = int(self.moved) + int(self.attacked) + int(self.ability_used)
        return max(0, MAX_AP - spent)

    def can_move(self) -> bool:
        return self.ap >= 1 and not self.moved

    def can_attack(self) -> bool:
        return self.ap >= 1 and not self.attacked

    def can_use_ability(self) -> bool:
        return self.ap >= 1 and not self.ability_used

    def reset_turn_flags(self) -> None:
        self.moved = False
        self.attacked = False
        self.ability_used = False
        # Temporary effects last at most one full round.
        self.brace = 0
        self.marked = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "side": self.side.value,
            "kind": self.kind.value,
            "r": self.pos.r,
            "c": self.pos.c,
            "hp": self.hp,
            "max_hp": self.stats.max_hp,
            "moved": self.moved,
            "attacked": self.attacked,
            "ability_used": self.ability_used,
            "brace": self.brace,
            "marked": self.marked,
            "ap": self.ap,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Unit:
        return Unit(
            id=str(data["id"]),
            side=Side(data["side"]),
            kind=UnitKind(data["kind"]),
            pos=Pos(r=int(data["r"]), c=int(data["c"])),
            hp=int(data["hp"]),
            moved=bool(data.get("moved", False)),
            attacked=bool(data.get("attacked", False)),
            ability_used=bool(data.get("ability_used", False)),
            brace=int(data.get("brace", 0)),
            marked=bool(data.get("marked", False)),
        )


def unit_to_dict(unit: Unit) -> dict[str, Any]:
    return unit.to_dict()


def unit_from_dict(data: dict[str, Any]) -> Unit:
    return Unit.from_dict(data)


# ---------------------------------------------------------------------------
# Terrain helpers
# ---------------------------------------------------------------------------

_TERRAIN_LABELS: dict[Terrain, str] = {
    Terrain.PLAIN: "Open Ground",
    Terrain.FOREST: "Forest (cover: -2 damage taken)",
    Terrain.MOUNTAIN: "Mountain (impassable)",
    Terrain.WATER: "Water (impassable)",
    Terrain.HIGHLAND: "High Ground (+2 attack power)",
    Terrain.OBJECTIVE: "Capture Point",
}


def terrain_label(terrain: Terrain) -> str:
    return _TERRAIN_LABELS[terrain]


def terrain_defense(terrain: Terrain) -> int:
    return TERRAIN_DEFENSE.get(terrain, 0)


def is_passable(terrain: Terrain) -> bool:
    return terrain not in IMPASSABLE_TERRAIN


def parse_pos(value: dict[str, Any] | None) -> Pos | None:
    if value is None:
        return None
    return Pos(r=int(value["r"]), c=int(value["c"]))


def pos_to_dict(pos: Pos) -> dict[str, int]:
    return {"r": pos.r, "c": pos.c}
