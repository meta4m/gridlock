"""HTTP API (FastAPI) — the backend is the single source of truth.

All game mutations go through :class:`~gridlock.engine.match.MatchState`
validation; illegal actions are rejected with HTTP 400 and a clear message.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from gridlock.engine.ai import DIFFICULTY_WEIGHTS
from gridlock.engine.maps import list_presets
from gridlock.engine.match import HOLD_TURNS_TO_WIN, VALID_DIFFICULTIES, MatchState
from gridlock.engine.models import (
    ABILITY_DESCRIPTIONS,
    ABILITY_LABELS,
    UNIT_ABILITY,
    UNIT_STATS,
    terrain_label,
)
from gridlock.engine.replay import describe_event, replay_to
from gridlock.engine.rules import IllegalActionError
from gridlock.storage.db import MatchStore, open_store

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

#: Bumped on every deploy; shown in the UI so a stale browser session is
#: instantly identifiable.
BUILD_TAG = "2026-12-11.1"


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class NewMatchRequest(BaseModel):
    map_name: str = Field(default="arena")
    difficulty: str = Field(default="normal")


class PosRequest(BaseModel):
    r: int
    c: int


class ActionRequest(BaseModel):
    action: str  # move | attack | wait | ability
    unit_id: str
    to: PosRequest | None = None
    target_id: str | None = None


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(store: MatchStore | None = None) -> FastAPI:
    app = FastAPI(title="Gridlock", version="1.0.0")
    match_store = store if store is not None else open_store()
    registry: dict[str, MatchState] = {}
    lock = threading.RLock()

    for state in match_store.load_all_in_progress():
        registry[state.match_id] = state

    # Never let browsers cache the shell/assets: a stale app.js is the
    # classic cause of "button does nothing" after a deploy.
    @app.middleware("http")
    async def no_cache(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static") or path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_state(match_id: str) -> MatchState:
        # Atomic lookup/load: concurrent requests must never build two
        # MatchState instances for the same match (lost-update hazard).
        with lock:
            state = registry.get(match_id)
            if state is not None:
                return state
            loaded = match_store.get_match(match_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found.")
            registry[match_id] = loaded
            return loaded

    def _persist(state: MatchState) -> None:
        match_store.save_match(state)
        # Finished matches reload from the DB on demand: don't hold them in
        # memory forever.
        if state.winner is not None or state.draw:
            registry.pop(state.match_id, None)

    def _payload(state: MatchState) -> dict[str, Any]:
        terrain_labels = [[terrain_label(t) for t in row] for row in state.terrain]
        log = [{"seq": event["seq"], "text": describe_event(event)} for event in state.events[-40:]]
        return {
            "match_id": state.match_id,
            "map_name": state.map_name,
            "difficulty": state.difficulty,
            "width": len(state.terrain[0]),
            "height": len(state.terrain),
            "terrain": [[t.value for t in row] for row in state.terrain],
            "terrain_labels": terrain_labels,
            "units": [u.to_dict() for u in state.units],
            "turn": state.turn,
            "phase": state.phase,
            "winner": state.winner.value if state.winner else None,
            "draw": state.draw,
            "player_hold": state.player_hold,
            "ai_hold": state.ai_hold,
            "hold_turns_to_win": HOLD_TURNS_TO_WIN,
            "can_undo": state.can_undo(),
            "log": log,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
        }

    # ------------------------------------------------------------------
    # Meta
    # ------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "matches_loaded": len(registry)}

    @app.get("/health", include_in_schema=False)
    def health_alias() -> dict[str, Any]:
        return {"status": "ok", "matches_loaded": len(registry)}

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return {
            "version": BUILD_TAG,
            "maps": list_presets(),
            "difficulties": list(VALID_DIFFICULTIES),
            "unit_stats": {
                kind.value: {
                    "max_hp": s.max_hp,
                    "move": s.move,
                    "min_range": s.min_range,
                    "max_range": s.max_range,
                    "power": s.power,
                    "armor": s.armor,
                }
                for kind, s in UNIT_STATS.items()
            },
            "ai_weights": {name: weights.__dict__ for name, weights in DIFFICULTY_WEIGHTS.items()},
            "hold_turns_to_win": HOLD_TURNS_TO_WIN,
            "abilities": {
                kind.value: {
                    "ability": UNIT_ABILITY[kind].value,
                    "name": ABILITY_LABELS[UNIT_ABILITY[kind]],
                    "description": ABILITY_DESCRIPTIONS[UNIT_ABILITY[kind]],
                }
                for kind in UNIT_STATS
            },
        }

    # ------------------------------------------------------------------
    # Match lifecycle
    # ------------------------------------------------------------------

    @app.post("/api/matches")
    def new_match(request: NewMatchRequest) -> dict[str, Any]:
        try:
            state = MatchState.new(map_name=request.map_name, difficulty=request.difficulty)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        with lock:
            registry[state.match_id] = state
            _persist(state)
        return {"match": _payload(state)}

    @app.get("/api/matches")
    def list_matches() -> dict[str, Any]:
        return {"matches": match_store.list_matches()}

    @app.get("/api/matches/{match_id}")
    def get_match(match_id: str) -> dict[str, Any]:
        with lock:
            return {"match": _payload(_get_state(match_id))}

    @app.get("/api/matches/{match_id}/orders")
    def get_orders(match_id: str, unit_id: str) -> dict[str, Any]:
        with lock:
            state = _get_state(match_id)
            try:
                return state.orders_for(unit_id)
            except IllegalActionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/matches/{match_id}/actions")
    def act(match_id: str, request: ActionRequest) -> dict[str, Any]:
        state = _get_state(match_id)
        with lock:
            try:
                if request.action == "move":
                    if request.to is None:
                        raise IllegalActionError("Move action requires a 'to' position.")
                    event = state.do_move(request.unit_id, request.to.r, request.to.c)
                elif request.action == "attack":
                    if not request.target_id:
                        raise IllegalActionError("Attack action requires a 'target_id'.")
                    event = state.do_attack(request.unit_id, request.target_id)
                elif request.action == "wait":
                    event = state.do_wait(request.unit_id)
                elif request.action == "ability":
                    event = state.do_ability(request.unit_id, request.target_id)
                else:
                    raise IllegalActionError(f"Unknown action '{request.action}'.")
            except IllegalActionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            _persist(state)
        return {"match": _payload(state), "event": event}

    @app.post("/api/matches/{match_id}/end_turn")
    def end_turn(match_id: str) -> dict[str, Any]:
        state = _get_state(match_id)
        with lock:
            try:
                before = len(state.events)
                state.end_turn()
            except IllegalActionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            _persist(state)
        new_events = state.events[before:]
        return {
            "match": _payload(state),
            "ai_events": new_events,
            "ai_log": [describe_event(e) for e in new_events],
        }

    @app.post("/api/matches/{match_id}/undo")
    def undo(match_id: str) -> dict[str, Any]:
        state = _get_state(match_id)
        with lock:
            ok = state.undo()
            if not ok:
                raise HTTPException(status_code=400, detail="Nothing to undo in the current turn.")
            _persist(state)
        return {"match": _payload(state)}

    # ------------------------------------------------------------------
    # Replay
    # ------------------------------------------------------------------

    @app.get("/api/matches/{match_id}/replay")
    def replay(match_id: str, step: int = 0) -> dict[str, Any]:
        with lock:
            state = _get_state(match_id)
            events: list[dict[str, Any]] = list(state.events)
            initial = match_store.get_initial_state(match_id)
            if initial is None:
                initial = state.replay_snapshot()
            step = max(0, min(step, len(events)))
            snapshot = replay_to(events, step, initial)
            event = events[step - 1] if step > 0 else None
            return {
                "step": step,
                "total_steps": len(events),
                "snapshot": snapshot,
                "event": event,
                "event_text": describe_event(event) if event else "Initial board state",
            }

    # ------------------------------------------------------------------
    # Static frontend
    # ------------------------------------------------------------------

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        # Served from the root so it can control the whole app, not just /static.
        return FileResponse(
            str(STATIC_DIR / "sw.js"),
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    return app


def run(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    run()
