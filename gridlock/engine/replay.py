"""Replay engine: reconstructs board state at any point from the event log.

A replay starts from :meth:`MatchState.replay_snapshot` and applies each
structured event in order. This module is pure and side-effect free, which
makes round-trip testing (save -> load -> replay) straightforward.
"""

from __future__ import annotations

import copy
from typing import Any

Event = dict[str, Any]
Snapshot = dict[str, Any]


def apply_event(snapshot: Snapshot, event: Event) -> Snapshot:
    """Return a *new* snapshot with ``event`` applied (original untouched)."""
    state = copy.deepcopy(snapshot)
    etype = event.get("type")

    if etype == "move":
        for unit in state["units"]:
            if unit["id"] == event["unit_id"]:
                unit["r"] = event["to"]["r"]
                unit["c"] = event["to"]["c"]
                break

    elif etype == "attack":
        for unit in state["units"]:
            if unit["id"] == event["target_id"]:
                unit["hp"] = event["target_hp"]
                if unit["hp"] <= 0 or event.get("killed"):
                    unit["dead"] = True
                break

    elif etype == "ability" and event.get("ability") == "PUSH":
        for unit in state["units"]:
            if unit["id"] == event.get("target_id"):
                unit["hp"] = event.get("target_hp", unit["hp"])
                if unit["hp"] <= 0:
                    unit["dead"] = True
                pushed = event.get("pushed_to")
                if pushed:
                    unit["r"] = pushed["r"]
                    unit["c"] = pushed["c"]
                break

    elif etype == "turn_start":
        state["turn"] = event.get("turn", state["turn"])

    elif etype == "hold":
        if event["side"] == "PLAYER":
            state["player_hold"] = event["hold"]
        else:
            state["ai_hold"] = event["hold"]

    elif etype == "victory":
        state["winner"] = event["winner"]

    elif etype == "draw":
        state["draw"] = True
        state["winner"] = None

    return state


def replay_to(events: list[Event], step: int, initial: Snapshot) -> Snapshot:
    """State after applying the first ``step`` events (clamped to [0, len])."""
    step = max(0, min(step, len(events)))
    snapshot = copy.deepcopy(initial)
    for event in events[:step]:
        snapshot = apply_event(snapshot, event)
    return snapshot


def describe_event(event: Event) -> str:
    """Human readable one-liner for the replay/log UI."""
    etype = event.get("type")
    unit = event.get("unit_id", "?")
    side = "Player" if event.get("side") == "PLAYER" else "AI"
    if etype == "move":
        frm = event["from"]
        to = event["to"]
        return f"{side} {unit} moves ({frm['r']},{frm['c']}) -> ({to['r']},{to['c']})"
    if etype == "attack":
        outcome = "DESTROYS" if event.get("killed") else "hits"
        return (
            f"{side} {unit} attacks {event['target_id']} for {event['damage']} damage — {outcome}"
        )
    if etype == "ability":
        ability = event.get("ability")
        if ability == "BRACE":
            return f"{side} {unit} braces (+{event.get('brace', 3)} defense)"
        if ability == "MARK":
            return f"{side} {unit} marks {event.get('target_id')} (+2 next hit)"
        if ability == "PUSH":
            knock = " and knocks it back" if event.get("pushed_to") else ""
            return (
                f"{side} {unit} pushes {event.get('target_id')} "
                f"for {event.get('damage')} damage{knock}"
            )
        return f"{side} {unit} uses {ability}"
    if etype == "wait":
        return f"{side} {unit} holds position"
    if etype == "end_turn":
        return f"{side} ends the turn"
    if etype == "turn_start":
        return f"— Turn {event.get('turn')} —"
    if etype == "hold":
        hold = event.get("hold", 0)
        if not hold:
            return f"{side} lost the objective hold"
        return f"{side} holds an objective ({hold}/{event.get('hold_turns_to_win', 2)})"
    if etype == "victory":
        winner = "Player" if event.get("winner") == "PLAYER" else "AI"
        return f"*** {winner} WINS ***"
    if etype == "draw":
        return "*** DRAW ***"
    return f"{side} {etype}"
