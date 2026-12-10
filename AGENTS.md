# Gridlock — Agent & Engineering Guide

This project inherits standards from [CICD.md](./CICD.md). All full production
builds (e.g. bundling, minification, artifact generation) are prohibited
locally and offloaded to remote GitHub CI.

## Project Overview

Turn-based tactical grid strategy game (Into the Breach / Advance Wars
inspired). Python backend is the single source of truth for game rules;
the frontend is dependency-free vanilla JS (no bundler by design).

## Architecture

```
gridlock/
├── engine/           # Pure game logic — NO I/O allowed here
│   ├── models.py     #   Terrain, Side, Unit, UnitKind, stats tables
│   ├── maps.py       #   Map presets (ASCII art, rotationally symmetric)
│   ├── rules.py      #   Movement BFS, targeting, combat math, validation
│   ├── match.py      #   MatchState: turn flow, events, undo, win conditions
│   ├── ai.py         #   Deterministic heuristic AI (difficulty weights)
│   └── replay.py     #   Pure event-log replay reconstruction
├── storage/db.py     # SQLite persistence (matches + structured event log)
├── api/server.py     # FastAPI HTTP layer (validation errors -> HTTP 400)
└── static/           # Vanilla JS/CSS frontend served by the API
tests/                # pytest suite (rules, AI, persistence, API)
```

## Rules of the Road

- **Engine purity**: `engine/` must never import `fastapi`, `sqlite3`, or do
  any I/O. Keep it that way — tests depend on it.
- **Backend is truth**: the client never validates moves locally; it asks
  `/orders` for legal moves and submits actions. Never weaken server-side
  validation.
- **Determinism**: the AI uses no randomness. Tie-breaks are ordered.
- **Events**: every mutation is recorded as a structured event; replay is
  reconstructed purely from `initial_state + events`. Don't break event
  schema compatibility without updating `engine/replay.py`.
- **Type hints**: all new code must be fully typed; `mypy gridlock` runs in
  CI with `disallow_untyped_defs`.

## Local Workflow (4 GB RAM laptop)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/ruff check .          # lint
.venv/bin/ruff format .         # format
.venv/bin/mypy gridlock         # type check (fast, single pass)
.venv/bin/pytest                # test suite (~seconds)
.venv/bin/python -m gridlock.api.server   # dev server on :8000
```

- Cap test concurrency; never run watch daemons.
- Full production builds are denied locally — CI (`.github/workflows/ci.yml`)
  runs lint, format check, mypy, and pytest on every push/PR.
