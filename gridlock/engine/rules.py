"""Pure tactical rules: movement, targeting, deterministic combat math.

All functions here are side-effect free w.r.t. game state except the explicit
``resolve_attack`` helper, which mutates HP in place. Validation is strict and
raises :class:`IllegalActionError` with a human readable reason.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

from gridlock.engine.models import (
    HIGHLAND_ATTACK_BONUS,
    Pos,
    Side,
    Terrain,
    Unit,
    is_passable,
    terrain_defense,
)

Grid = Sequence[Sequence[Terrain]]


class IllegalActionError(ValueError):
    """Raised when a requested action violates the rules."""


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def unit_at(units: Sequence[Unit], pos: Pos) -> Unit | None:
    for unit in units:
        if unit.hp > 0 and unit.pos == pos:
            return unit
    return None


def living_units(units: Sequence[Unit], side: Side | None = None) -> list[Unit]:
    return [u for u in units if u.hp > 0 and (side is None or u.side is side)]


def in_bounds(terrain: Grid, pos: Pos) -> bool:
    return 0 <= pos.r < len(terrain) and 0 <= pos.c < len(terrain[0])


def terrain_at(terrain: Grid, pos: Pos) -> Terrain:
    return terrain[pos.r][pos.c]


def reachable_tiles(
    terrain: Grid, units: Sequence[Unit], unit: Unit, ignore_flags: bool = False
) -> dict[Pos, int]:
    """BFS over passable terrain; returns {tile: move_cost} for tiles the unit
    may *stop* on. Friendly units are traversable but block stopping; enemy
    units block both traversal and stopping. With ``ignore_flags`` the unit's
    spent-action flags are ignored (used for threat estimation)."""
    if not ignore_flags and not unit.can_move():
        return {}
    occupied_by_enemy: set[Pos] = {u.pos for u in units if u.hp > 0 and u.side is not unit.side}
    occupied_by_friendly: set[Pos] = {
        u.pos for u in units if u.hp > 0 and u.side is unit.side and u is not unit
    }
    best: dict[Pos, int] = {unit.pos: 0}
    queue: deque[Pos] = deque([unit.pos])
    while queue:
        current = queue.popleft()
        cost = best[current]
        if cost >= unit.stats.move:
            continue
        for nxt in current.neighbors():
            if not in_bounds(terrain, nxt) or nxt in best:
                continue
            if not is_passable(terrain_at(terrain, nxt)):
                continue
            if nxt in occupied_by_enemy:
                continue
            best[nxt] = cost + 1
            queue.append(nxt)
    # Units may pass through friends but may not end their move on them.
    return {pos: cost for pos, cost in best.items() if pos not in occupied_by_friendly}


def attackable_targets(
    units: Sequence[Unit], unit: Unit, from_pos: Pos | None = None
) -> list[Unit]:
    """Enemy units the given unit could attack from ``from_pos`` (default:
    current position), ignoring the ``attacked`` flag."""
    origin = from_pos if from_pos is not None else unit.pos
    stats = unit.stats
    targets: list[Unit] = []
    for other in units:
        if other.hp <= 0 or other.side is unit.side:
            continue
        distance = origin.manhattan(other.pos)
        if stats.min_range <= distance <= stats.max_range:
            targets.append(other)
    return targets


def compute_damage(
    terrain: Grid, attacker: Unit, defender: Unit, from_pos: Pos | None = None
) -> int:
    """Deterministic combat math.

    damage = max(1, attacker.power
                  + high-ground bonus (attacker tile)
                  - defender.armor
                  - defender terrain defense)
    """
    origin = from_pos if from_pos is not None else attacker.pos
    attack_bonus = HIGHLAND_ATTACK_BONUS if terrain_at(terrain, origin) is Terrain.HIGHLAND else 0
    defense = terrain_defense(terrain_at(terrain, defender.pos))
    raw = attacker.stats.power + attack_bonus - defender.stats.armor - defense
    return max(1, raw)


def can_attack_from(unit: Unit, from_pos: Pos, target: Unit) -> bool:
    distance = from_pos.manhattan(target.pos)
    return unit.stats.min_range <= distance <= unit.stats.max_range


# ---------------------------------------------------------------------------
# Action validation (strict)
# ---------------------------------------------------------------------------


def validate_move(
    terrain: Grid,
    units: Sequence[Unit],
    unit: Unit,
    active_side: Side,
    destination: Pos,
) -> dict[Pos, int]:
    """Validate a move action; returns the reachable set or raises."""
    if unit.side is not active_side:
        raise IllegalActionError(
            f"Cannot move {unit.id}: it belongs to {unit.side.value}, "
            f"but {active_side.value} is acting."
        )
    if unit.hp <= 0:
        raise IllegalActionError(f"Cannot move destroyed unit {unit.id}.")
    if not unit.can_move():
        raise IllegalActionError(f"Unit {unit.id} has already moved (or spent its action points).")
    if not in_bounds(terrain, destination):
        raise IllegalActionError(f"Destination {destination.as_tuple()} is off the board.")
    if destination == unit.pos:
        raise IllegalActionError(f"Unit {unit.id} is already at {destination.as_tuple()}.")
    reachable = reachable_tiles(terrain, units, unit)
    if destination not in reachable:
        raise IllegalActionError(
            f"Tile {destination.as_tuple()} is not reachable by {unit.id} "
            f"(out of range or blocked)."
        )
    return reachable


def validate_attack(
    terrain: Grid,
    units: Sequence[Unit],
    unit: Unit,
    active_side: Side,
    target: Unit,
) -> int:
    """Validate an attack action; returns predicted damage or raises."""
    if unit.side is not active_side:
        raise IllegalActionError(f"Cannot attack with {unit.id}: it belongs to {unit.side.value}.")
    if unit.hp <= 0:
        raise IllegalActionError(f"Destroyed unit {unit.id} cannot attack.")
    if not unit.can_attack():
        raise IllegalActionError(f"Unit {unit.id} has already attacked this turn.")
    if target.hp <= 0:
        raise IllegalActionError(f"Target {target.id} is already destroyed.")
    if target.side is unit.side:
        raise IllegalActionError(f"Unit {unit.id} cannot attack friendly unit {target.id}.")
    if not can_attack_from(unit, unit.pos, target):
        raise IllegalActionError(
            f"Target {target.id} is out of range for {unit.id} "
            f"(range {unit.stats.min_range}-{unit.stats.max_range})."
        )
    return compute_damage(terrain, unit, target)


def validate_wait(unit: Unit, active_side: Side) -> None:
    if unit.side is not active_side:
        raise IllegalActionError(f"Unit {unit.id} does not belong to {active_side.value}.")
    if unit.hp <= 0:
        raise IllegalActionError(f"Destroyed unit {unit.id} cannot wait.")
    if unit.ap < 1:
        raise IllegalActionError(f"Unit {unit.id} has already finished its turn.")


# ---------------------------------------------------------------------------
# Mutation helpers
# ---------------------------------------------------------------------------


def resolve_attack(terrain: Grid, attacker: Unit, defender: Unit) -> int:
    """Apply combat: mark the attack used, deal damage, return damage dealt.

    The defender is *not* removed on kill here; the caller decides.
    """
    attacker.attacked = True
    damage = compute_damage(terrain, attacker, defender)
    defender.hp = max(0, defender.hp - damage)
    return damage


# ---------------------------------------------------------------------------
# Win conditions
# ---------------------------------------------------------------------------


def check_elimination(units: Sequence[Unit]) -> Side | None:
    """Return the winning side if one side has been fully eliminated."""
    player_alive = any(u.hp > 0 and u.side is Side.PLAYER for u in units)
    ai_alive = any(u.hp > 0 and u.side is Side.AI for u in units)
    if not ai_alive and player_alive:
        return Side.PLAYER
    if not player_alive and ai_alive:
        return Side.AI
    return None
