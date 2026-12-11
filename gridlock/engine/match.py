"""Match orchestration: turn flow, action application, event log, undo.

:class:`MatchState` is the single source of truth for a game. Every mutation
goes through strict validation (see :mod:`gridlock.engine.rules`) and is
recorded as a structured, replayable event.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from gridlock.engine import ai as ai_module
from gridlock.engine.maps import get_preset
from gridlock.engine.models import (
    ABILITY_DESCRIPTIONS,
    ABILITY_LABELS,
    PUSH_DAMAGE,
    UNIT_ABILITY,
    UNIT_STATS,
    Ability,
    Pos,
    Side,
    Terrain,
    Unit,
    UnitKind,
    pos_to_dict,
    terrain_label,
    unit_from_dict,
)
from gridlock.engine.rules import (
    IllegalActionError,
    ability_targets,
    attackable_targets,
    check_elimination,
    compute_damage,
    reachable_tiles,
    resolve_ability,
    resolve_attack,
    terrain_at,
    unit_at,
    validate_ability,
    validate_attack,
    validate_move,
    validate_wait,
)

VALID_DIFFICULTIES = ("easy", "normal", "hard")

#: A side must end this many of its turns holding an objective tile to win.
HOLD_TURNS_TO_WIN = 2


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class MatchState:
    """Full authoritative state of one match."""

    def __init__(
        self,
        match_id: str,
        map_name: str,
        difficulty: str,
        terrain: list[list[Terrain]],
        units: list[Unit],
    ) -> None:
        self.match_id = match_id
        self.map_name = map_name
        self.difficulty = difficulty
        self.terrain = terrain
        self.units = units
        self.turn: int = 1
        self.phase: str = "PLAYER"  # PLAYER | AI | FINISHED
        self.winner: Side | None = None
        self.draw: bool = False
        self.player_hold: int = 0
        self.ai_hold: int = 0
        self.events: list[dict[str, Any]] = []
        self.created_at: str = _now()
        self.updated_at: str = self.created_at
        self._undo_stack: list[tuple[dict[str, Any], int]] = []
        # Captured at construction: the pristine board a replay starts from.
        # `None` for states rebuilt mid-game via from_dict (the DB keeps the
        # original snapshot for those).
        self.initial_snapshot: dict[str, Any] | None = self.replay_snapshot()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    @classmethod
    def new(cls, map_name: str = "arena", difficulty: str = "normal") -> MatchState:
        if difficulty not in VALID_DIFFICULTIES:
            raise ValueError(
                f"Unknown difficulty '{difficulty}'. Valid: {', '.join(VALID_DIFFICULTIES)}"
            )
        preset = get_preset(map_name)
        terrain = preset.terrain_grid()
        units: list[Unit] = []
        for index, spawn in enumerate(preset.player_spawns):
            kind = UnitKind(spawn.kind)
            units.append(
                Unit(
                    id=f"P{index}",
                    side=Side.PLAYER,
                    kind=kind,
                    pos=spawn.pos,
                    hp=UNIT_STATS[kind].max_hp,
                )
            )
        for index, spawn in enumerate(preset.mirrored_ai_spawns()):
            kind = UnitKind(spawn.kind)
            units.append(
                Unit(
                    id=f"A{index}",
                    side=Side.AI,
                    kind=kind,
                    pos=spawn.pos,
                    hp=UNIT_STATS[kind].max_hp,
                )
            )
        return cls(
            match_id=uuid.uuid4().hex,
            map_name=preset.name,
            difficulty=difficulty,
            terrain=terrain,
            units=units,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MatchState:
        state = cls(
            match_id=str(data["match_id"]),
            map_name=str(data["map_name"]),
            difficulty=str(data["difficulty"]),
            terrain=[[Terrain(t) for t in row] for row in data["terrain"]],
            units=[unit_from_dict(u) for u in data["units"]],
        )
        state.turn = int(data["turn"])
        state.phase = str(data["phase"])
        state.winner = Side(data["winner"]) if data.get("winner") else None
        state.draw = bool(data.get("draw", False))
        state.player_hold = int(data.get("player_hold", 0))
        state.ai_hold = int(data.get("ai_hold", 0))
        state.events = list(data.get("events", []))
        state.created_at = str(data.get("created_at", ""))
        state.updated_at = str(data.get("updated_at", ""))
        # This is a mid-game reconstruction, not a pristine board: the DB
        # already holds the real initial snapshot for resumption.
        state.initial_snapshot = None
        return state

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def unit_by_id(self, unit_id: str) -> Unit:
        for unit in self.units:
            if unit.id == unit_id:
                return unit
        raise IllegalActionError(f"Unknown unit '{unit_id}'.")

    def unit_at(self, pos: Pos) -> Unit | None:
        return unit_at(self.units, pos)

    def terrain_label_at(self, pos: Pos) -> str:
        return terrain_label(terrain_at(self.terrain, pos))

    def is_player_turn(self) -> bool:
        return self.phase == "PLAYER" and self.winner is None and not self.draw

    def orders_for(self, unit_id: str) -> dict[str, Any]:
        """Legal orders available for one unit right now (for UI hints)."""
        unit = self.unit_by_id(unit_id)
        player_can_act = self.is_player_turn() and unit.side is Side.PLAYER
        moves: list[dict[str, int]] = []
        if player_can_act and unit.can_move():
            moves = [
                pos_to_dict(pos)
                for pos in sorted(
                    reachable_tiles(self.terrain, self.units, unit),
                    key=lambda p: (p.r, p.c),
                )
                if pos != unit.pos
            ]
        attacks: list[dict[str, Any]] = []
        if player_can_act and unit.can_attack():
            for target in attackable_targets(self.units, unit):
                damage = compute_damage(self.terrain, unit, target)
                attacks.append(
                    {
                        "target_id": target.id,
                        "damage": damage,
                        "lethal": damage >= target.hp,
                    }
                )
        ability = UNIT_ABILITY[unit.kind]
        ability_info: dict[str, Any] = {
            "kind": ability.value,
            "name": ABILITY_LABELS[ability],
            "description": ABILITY_DESCRIPTIONS[ability],
            "requires_target": ability is not Ability.BRACE,
            "usable": player_can_act and unit.can_use_ability(),
            "targets": [],
        }
        if ability_info["usable"] and ability is not Ability.BRACE:
            for target in ability_targets(self.units, unit):
                entry: dict[str, Any] = {"target_id": target.id, "damage": None, "lethal": False}
                if ability is Ability.PUSH:
                    damage = min(PUSH_DAMAGE, target.hp)
                    entry.update({"damage": damage, "lethal": damage >= target.hp})
                ability_info["targets"].append(entry)
        on_objective = terrain_at(self.terrain, unit.pos) is Terrain.OBJECTIVE
        return {
            "unit_id": unit_id,
            "moves": moves,
            "attacks": attacks,
            "ability": ability_info,
            "on_objective": on_objective,
            "can_wait": player_can_act and unit.ap >= 1,
        }

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _record(self, event: dict[str, Any]) -> dict[str, Any]:
        event["seq"] = len(self.events)
        event["turn"] = self.turn
        self.events.append(event)
        self.updated_at = _now()
        return event

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def _push_undo(self) -> None:
        snapshot = self.to_dict(include_events=False)
        # Remember how many events existed so undo can truncate the log too.
        self._undo_stack.append((snapshot, len(self.events)))

    def can_undo(self) -> bool:
        return self.is_player_turn() and bool(self._undo_stack)

    def undo(self) -> bool:
        """Revert the last player action (state *and* event log).

        Returns False if nothing to undo.
        """
        if not self._undo_stack or not self.is_player_turn():
            return False
        snapshot, event_count = self._undo_stack.pop()
        snapshot["events"] = self.events[:event_count]
        restored = MatchState.from_dict(snapshot)
        restored._undo_stack = self._undo_stack  # keep the remaining stack
        self.__dict__.update(restored.__dict__)
        return True

    # ------------------------------------------------------------------
    # Player actions
    # ------------------------------------------------------------------

    def _require_player_action(self) -> None:
        if self.winner is not None:
            raise IllegalActionError("The match is already finished.")
        if self.phase != "PLAYER":
            raise IllegalActionError("It is not the player phase.")

    def do_move(self, unit_id: str, r: int, c: int) -> dict[str, Any]:
        self._require_player_action()
        unit = self.unit_by_id(unit_id)
        destination = Pos(r=r, c=c)
        # Validate *before* snapshotting so failed actions never consume undo.
        validate_move(self.terrain, self.units, unit, Side.PLAYER, destination)
        self._push_undo()
        return self._apply_move(unit, Side.PLAYER, destination)

    def do_attack(self, unit_id: str, target_id: str) -> dict[str, Any]:
        self._require_player_action()
        unit = self.unit_by_id(unit_id)
        target = self.unit_by_id(target_id)
        validate_attack(self.terrain, self.units, unit, Side.PLAYER, target)
        self._push_undo()
        return self._apply_attack(unit, target, Side.PLAYER)

    def do_wait(self, unit_id: str) -> dict[str, Any]:
        self._require_player_action()
        unit = self.unit_by_id(unit_id)
        validate_wait(unit, Side.PLAYER)
        self._push_undo()
        return self._apply_wait(unit, Side.PLAYER)

    def do_ability(self, unit_id: str, target_id: str | None = None) -> dict[str, Any]:
        self._require_player_action()
        unit = self.unit_by_id(unit_id)
        target = self.unit_by_id(target_id) if target_id is not None else None
        validate_ability(unit, Side.PLAYER, target)
        self._push_undo()
        return self._apply_ability(unit, Side.PLAYER, target)

    # ------------------------------------------------------------------
    # Shared action appliers (player + AI)
    # ------------------------------------------------------------------

    def _apply_move(self, unit: Unit, side: Side, destination: Pos) -> dict[str, Any]:
        validate_move(self.terrain, self.units, unit, side, destination)
        origin = unit.pos
        unit.pos = destination
        unit.moved = True
        return self._record(
            {
                "side": side.value,
                "type": "move",
                "unit_id": unit.id,
                "unit_kind": unit.kind.value,
                "from": pos_to_dict(origin),
                "to": pos_to_dict(destination),
            }
        )

    def _apply_attack(self, unit: Unit, target: Unit, side: Side) -> dict[str, Any]:
        validate_attack(self.terrain, self.units, unit, side, target)
        damage = resolve_attack(self.terrain, unit, target)
        killed = target.hp <= 0
        event = self._record(
            {
                "side": side.value,
                "type": "attack",
                "unit_id": unit.id,
                "unit_kind": unit.kind.value,
                "target_id": target.id,
                "target_kind": target.kind.value,
                "damage": damage,
                "target_hp": target.hp,
                "killed": killed,
            }
        )
        self._check_victory()
        return event

    def _apply_wait(self, unit: Unit, side: Side) -> dict[str, Any]:
        validate_wait(unit, side)
        unit.moved = True
        unit.attacked = True
        unit.ability_used = True
        return self._record(
            {
                "side": side.value,
                "type": "wait",
                "unit_id": unit.id,
            }
        )

    def _apply_ability(self, unit: Unit, side: Side, target: Unit | None) -> dict[str, Any]:
        validate_ability(unit, side, target)
        result = resolve_ability(self.terrain, self.units, unit, target)
        event = self._record(
            {
                "side": side.value,
                "type": "ability",
                "unit_id": unit.id,
                "unit_kind": unit.kind.value,
                **result,
            }
        )
        self._check_victory()
        return event

    # ------------------------------------------------------------------
    # AI action appliers (called by gridlock.engine.ai)
    # ------------------------------------------------------------------

    def ai_move(self, unit_id: str, r: int, c: int) -> dict[str, Any]:
        return self._apply_move(self.unit_by_id(unit_id), Side.AI, Pos(r=r, c=c))

    def ai_attack(self, unit_id: str, target_id: str) -> dict[str, Any]:
        return self._apply_attack(self.unit_by_id(unit_id), self.unit_by_id(target_id), Side.AI)

    def ai_wait(self, unit_id: str) -> dict[str, Any]:
        return self._apply_wait(self.unit_by_id(unit_id), Side.AI)

    def ai_use_ability(self, unit_id: str, target_id: str | None = None) -> dict[str, Any]:
        unit = self.unit_by_id(unit_id)
        target = self.unit_by_id(target_id) if target_id is not None else None
        return self._apply_ability(unit, Side.AI, target)

    # ------------------------------------------------------------------
    # Turn flow
    # ------------------------------------------------------------------

    def end_turn(self) -> list[dict[str, Any]]:
        """End the player phase, run the AI phase, start the next turn."""
        self._require_player_action()
        self._undo_stack.clear()
        self._record({"side": Side.PLAYER.value, "type": "end_turn"})

        self._apply_hold_check(Side.PLAYER)
        if self.phase == "FINISHED":
            return list(self.events)

        self.phase = "AI"
        for unit in self.units:
            if unit.side is Side.AI:
                unit.reset_turn_flags()
        ai_module.take_ai_turn(self)

        if self.phase == "FINISHED":
            return list(self.events)

        self._apply_hold_check(Side.AI)
        if self.phase == "FINISHED":
            return list(self.events)

        self.turn += 1
        self.phase = "PLAYER"
        for unit in self.units:
            if unit.side is Side.PLAYER:
                unit.reset_turn_flags()
        self._record({"side": Side.PLAYER.value, "type": "turn_start", "turn": self.turn})
        return list(self.events)

    def _units_on_objectives(self, side: Side) -> int:
        count = 0
        for unit in self.units:
            if (
                unit.hp > 0
                and unit.side is side
                and terrain_at(self.terrain, unit.pos) is Terrain.OBJECTIVE
            ):
                count += 1
        return count

    def _apply_hold_check(self, side: Side) -> None:
        """End-of-phase objective hold check: standing on an objective at the
        end of your phase scores hold progress; HOLD_TURNS_TO_WIN wins."""
        holding = self._units_on_objectives(side) > 0
        previous = self.player_hold if side is Side.PLAYER else self.ai_hold
        if holding:
            if side is Side.PLAYER:
                self.player_hold += 1
            else:
                self.ai_hold += 1
        else:
            if side is Side.PLAYER:
                self.player_hold = 0
            else:
                self.ai_hold = 0
        holds = self.player_hold if side is Side.PLAYER else self.ai_hold
        # Record every *change*, including a reset to 0, so replay stays in
        # sync with the live hold counters.
        if holds != previous:
            self._record(
                {
                    "side": side.value,
                    "type": "hold",
                    "hold": holds,
                    "hold_turns_to_win": HOLD_TURNS_TO_WIN,
                }
            )
        if holds >= HOLD_TURNS_TO_WIN:
            self.winner = side
            self.phase = "FINISHED"
            self._undo_stack.clear()
            self._record({"side": side.value, "type": "victory", "winner": side.value})

    def _check_victory(self) -> None:
        winner = check_elimination(self.units)
        if winner is not None:
            self.winner = winner
            self.phase = "FINISHED"
            self._undo_stack.clear()
            self._record({"side": winner.value, "type": "victory", "winner": winner.value})
        elif not any(u.hp > 0 for u in self.units):
            # Mutual annihilation: a draw, not an ongoing match.
            self.draw = True
            self.phase = "FINISHED"
            self._undo_stack.clear()
            self._record({"side": "", "type": "draw"})

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def to_dict(self, include_events: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "match_id": self.match_id,
            "map_name": self.map_name,
            "difficulty": self.difficulty,
            "width": len(self.terrain[0]),
            "height": len(self.terrain),
            "terrain": [[t.value for t in row] for row in self.terrain],
            "units": [u.to_dict() for u in self.units],
            "turn": self.turn,
            "phase": self.phase,
            "winner": self.winner.value if self.winner else None,
            "draw": self.draw,
            "player_hold": self.player_hold,
            "ai_hold": self.ai_hold,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if include_events:
            data["events"] = self.events
        return data

    def replay_snapshot(self) -> dict[str, Any]:
        """The board state a replay starts from (before any events)."""
        return {
            "width": len(self.terrain[0]),
            "height": len(self.terrain),
            "terrain": [[t.value for t in row] for row in self.terrain],
            "units": [
                {
                    "id": u.id,
                    "side": u.side.value,
                    "kind": u.kind.value,
                    "r": u.pos.r,
                    "c": u.pos.c,
                    "hp": u.hp,
                    "max_hp": u.stats.max_hp,
                }
                for u in self.units
            ],
            "turn": 1,
            "winner": None,
        }
