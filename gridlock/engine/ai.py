"""Deterministic heuristic AI opponent.

The AI evaluates every (destination x action) combination for each of its
units, in a fixed order, with no randomness:

* **Focus fire** — attacks are scored with a bonus when other AI units can
  also reach the same target, and lethal damage gets a large bonus.
* **Terrain** — forests (cover) and high ground (attack bonus) raise a
  tile's value; the AI prefers firing from high ground.
* **Threat avoidance** — every tile is weighted by how much player damage it
  could absorb next turn; damaged units avoid hot tiles more strongly.
* **Objectives** — the AI is pulled toward capture points, races to finish a
  hold when one turn from victory, and tries to deny/attack units standing
  on objectives while the player is holding.

Ties are broken deterministically by (score, action rank, row, col, target).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from gridlock.engine.models import (
    PUSH_DAMAGE,
    UNIT_ABILITY,
    Ability,
    Pos,
    Side,
    Terrain,
    Unit,
    terrain_defense,
)
from gridlock.engine.rules import (
    attackable_targets,
    compute_damage,
    in_bounds,
    living_units,
    reachable_tiles,
    terrain_at,
)

if TYPE_CHECKING:
    from gridlock.engine.match import MatchState


@dataclass(frozen=True)
class AiWeights:
    """Evaluation weights; difficulty presets tweak these."""

    aggression: float = 10.0
    kill_bonus: float = 60.0
    focus_fire_bonus: float = 8.0
    cover_bonus: float = 3.0
    highground_bonus: float = 2.0
    threat_weight: float = 1.5
    threat_lethality: float = 50.0
    objective_pull: float = 2.0
    hold_finish_bonus: float = 500.0
    denial_bonus: float = 40.0
    approach_cost: float = 3.0
    brace_bonus: float = 6.0
    mark_bonus: float = 6.0
    push_bonus: float = 8.0


DIFFICULTY_WEIGHTS: dict[str, AiWeights] = {
    "easy": AiWeights(
        aggression=8.0,
        kill_bonus=40.0,
        focus_fire_bonus=0.0,
        cover_bonus=0.0,
        highground_bonus=0.0,
        threat_weight=0.0,
        threat_lethality=0.0,
        objective_pull=1.0,
        brace_bonus=0.0,
        mark_bonus=0.0,
        push_bonus=0.0,
    ),
    "normal": AiWeights(),
    "hard": AiWeights(
        aggression=12.0,
        kill_bonus=80.0,
        focus_fire_bonus=12.0,
        cover_bonus=4.0,
        highground_bonus=3.0,
        threat_weight=3.0,
        objective_pull=2.5,
        denial_bonus=60.0,
        brace_bonus=8.0,
        mark_bonus=10.0,
        push_bonus=12.0,
    ),
}


# ---------------------------------------------------------------------------
# Board analysis
# ---------------------------------------------------------------------------


def objective_positions(state: MatchState) -> list[Pos]:
    return [
        Pos(r=r, c=c)
        for r in range(len(state.terrain))
        for c in range(len(state.terrain[0]))
        if state.terrain[r][c] is Terrain.OBJECTIVE
    ]


def build_threat_map(state: MatchState, side: Side) -> dict[Pos, float]:
    """Tiles ``side`` could attack next turn, weighted by attacking power.

    Movement flags are ignored so the map reflects full potential mobility.
    """
    threat: dict[Pos, float] = {}
    for attacker in living_units(state.units, side):
        stats = attacker.stats
        positions = reachable_tiles(state.terrain, state.units, attacker, ignore_flags=True)
        for origin in positions:
            for dr in range(-stats.max_range, stats.max_range + 1):
                for dc in range(-stats.max_range, stats.max_range + 1):
                    if abs(dr) + abs(dc) < stats.min_range:
                        continue
                    if abs(dr) + abs(dc) > stats.max_range:
                        continue
                    tile = Pos(r=origin.r + dr, c=origin.c + dc)
                    if not in_bounds(state.terrain, tile):
                        continue
                    threat[tile] = threat.get(tile, 0.0) + stats.power
    return threat


def focus_counts(state: MatchState) -> dict[str, int]:
    """For each player unit: how many living AI units can reach a tile from
    which they could attack it (used for focus-fire scoring)."""
    counts: dict[str, int] = {}
    targets = living_units(state.units, Side.PLAYER)
    for target in targets:
        n = 0
        for attacker in living_units(state.units, Side.AI):
            positions = reachable_tiles(state.terrain, state.units, attacker, ignore_flags=True)
            if any(
                attacker.stats.min_range <= pos.manhattan(target.pos) <= attacker.stats.max_range
                for pos in positions
            ):
                n += 1
        counts[target.id] = n
    return counts


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _exposure(unit: Unit) -> float:
    """How cautiously a unit should treat threatened tiles: 0..1-ish, higher
    when hurt."""
    return (unit.stats.max_hp - unit.hp + 2.0) / unit.stats.max_hp


def _lethality_penalty(
    unit: Unit, dest: Pos, threat: dict[Pos, float], weights: AiWeights
) -> float:
    """Extra penalty when the incoming threat could destroy this unit."""
    if weights.threat_lethality and threat.get(dest, 0.0) >= unit.hp:
        return weights.threat_lethality
    return 0.0


def _positional_score(
    state: MatchState,
    unit: Unit,
    dest: Pos,
    weights: AiWeights,
    threat: dict[Pos, float],
    objectives: list[Pos],
) -> float:
    enemies = living_units(state.units, Side.PLAYER)
    if not enemies:
        return 0.0
    nearest_enemy = min(dest.manhattan(e.pos) for e in enemies)
    score = -weights.approach_cost * nearest_enemy
    if objectives:
        score -= weights.objective_pull * min(dest.manhattan(o) for o in objectives)
    terrain = terrain_at(state.terrain, dest)
    if terrain is Terrain.FOREST:
        score += weights.cover_bonus
    if terrain is Terrain.HIGHLAND:
        score += weights.highground_bonus
    if terrain is Terrain.OBJECTIVE and state.ai_hold >= 1:
        score += weights.hold_finish_bonus  # one more held turn wins
    score -= weights.threat_weight * threat.get(dest, 0.0) * _exposure(unit)
    score -= _lethality_penalty(unit, dest, threat, weights)
    return score


def _attack_score(
    state: MatchState,
    unit: Unit,
    dest: Pos,
    target: Unit,
    weights: AiWeights,
    threat: dict[Pos, float],
    focus: dict[str, int],
) -> float:
    damage = compute_damage(state.terrain, unit, target, from_pos=dest)
    score = damage * weights.aggression
    if damage >= target.hp:
        score += weights.kill_bonus + target.stats.power * 2.0 + target.stats.armor
    score += weights.focus_fire_bonus * max(0, focus.get(target.id, 1) - 1)
    if terrain_at(state.terrain, dest) is Terrain.HIGHLAND:
        score += weights.highground_bonus
    if (
        weights.denial_bonus
        and state.player_hold >= 1
        and terrain_at(state.terrain, target.pos) is Terrain.OBJECTIVE
    ):
        score += weights.denial_bonus
    score -= weights.threat_weight * threat.get(dest, 0.0) * _exposure(unit)
    score -= _lethality_penalty(unit, dest, threat, weights)
    return score


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

_Plan = tuple[float, tuple[int, int, int, str], str, Pos | None, str | None]
# (score, tiebreak, action, dest, target_id)


def _plan_for_unit(
    state: MatchState,
    unit: Unit,
    weights: AiWeights,
    threat: dict[Pos, float],
    focus: dict[str, int],
    objectives: list[Pos],
) -> _Plan:
    reachable = reachable_tiles(state.terrain, state.units, unit)
    if not reachable:
        reachable = {unit.pos: 0}
    best: _Plan | None = None

    def offer(plan: _Plan) -> None:
        nonlocal best
        if best is None or plan[0] > best[0] or (plan[0] == best[0] and plan[1] < best[1]):
            best = plan

    for dest in sorted(reachable, key=lambda p: (p.r, p.c)):
        # Attack options from this tile.
        if unit.can_attack():
            for target in attackable_targets(state.units, unit, from_pos=dest):
                score = _attack_score(state, unit, dest, target, weights, threat, focus)
                offer(
                    (
                        score,
                        (0, dest.r, dest.c, target.id),
                        "attack",
                        dest,
                        target.id,
                    )
                )
        # Ability options from this tile.
        ability = UNIT_ABILITY[unit.kind]
        if unit.can_use_ability():
            if (
                ability is Ability.BRACE
                and weights.brace_bonus
                and dest == unit.pos
                and unit.hp < unit.stats.max_hp
                and threat.get(dest, 0.0) < unit.hp
            ):
                score = weights.brace_bonus * _exposure(unit) + weights.threat_weight * threat.get(
                    dest, 0.0
                ) * 0.5 * _exposure(unit)
                offer((score, (1, dest.r, dest.c, ""), "ability", dest, None))
            elif ability is Ability.MARK and weights.mark_bonus:
                for target in attackable_targets(state.units, unit, from_pos=dest):
                    score = weights.mark_bonus * max(1, focus.get(target.id, 1))
                    score += target.stats.armor
                    offer((score, (1, dest.r, dest.c, target.id), "ability", dest, target.id))
            elif ability is Ability.PUSH and weights.push_bonus:
                for target in living_units(state.units, Side.PLAYER):
                    if dest.manhattan(target.pos) != 1:
                        continue
                    dealt = min(PUSH_DAMAGE, target.hp)
                    score = weights.push_bonus + dealt * weights.aggression * 0.5
                    if dealt >= target.hp:
                        score += weights.kill_bonus
                    offer((score, (1, dest.r, dest.c, target.id), "ability", dest, target.id))
        # Move/hold option: positional value of standing on this tile.
        pos_score = _positional_score(state, unit, dest, weights, threat, objectives)
        if dest == unit.pos:
            pos_score -= 0.5  # slight nudge to act rather than wait
        offer((pos_score, (2, dest.r, dest.c, ""), "move", dest, None))

    assert best is not None
    return best


def take_ai_turn(state: MatchState) -> None:
    """Run the whole AI phase. Mutates ``state``; records events."""
    weights = DIFFICULTY_WEIGHTS.get(state.difficulty, DIFFICULTY_WEIGHTS["normal"])
    threat = build_threat_map(state, Side.PLAYER)
    focus = focus_counts(state)
    objectives = objective_positions(state)

    for unit in sorted(living_units(state.units, Side.AI), key=lambda u: u.id):
        if state.winner is not None or state.draw:
            return
        if unit.ap < 1:
            continue
        _score, _tiebreak, action, dest, target_id = _plan_for_unit(
            state, unit, weights, threat, focus, objectives
        )
        if action == "attack" and dest is not None and target_id is not None:
            if dest != unit.pos:
                state.ai_move(unit.id, dest.r, dest.c)
            if state.winner is not None or state.draw:
                return
            state.ai_attack(unit.id, target_id)
        elif action == "ability" and dest is not None:
            if dest != unit.pos:
                state.ai_move(unit.id, dest.r, dest.c)
            if state.winner is not None or state.draw:
                return
            state.ai_use_ability(unit.id, target_id)
        elif action == "move" and dest is not None:
            if dest != unit.pos:
                state.ai_move(unit.id, dest.r, dest.c)
            else:
                state.ai_wait(unit.id)
        else:
            state.ai_wait(unit.id)


def evaluate_board(state: MatchState, side: Side) -> float:
    """Simple deterministic board evaluation (used by tests / debugging)."""
    mine = 0.0
    for unit in living_units(state.units, side):
        value = unit.hp + unit.stats.power + unit.stats.armor
        terrain = terrain_at(state.terrain, unit.pos)
        value += terrain_defense(terrain) * 2
        mine += value
    opponent = Side.AI if side is Side.PLAYER else Side.PLAYER
    theirs = 0.0
    for unit in living_units(state.units, opponent):
        theirs += unit.hp + unit.stats.power + unit.stats.armor
    return mine - theirs
