# Gridlock

A polished, lightweight, browser-based **turn-based tactical grid strategy
game** (inspired by Into the Breach / Advance Wars). Fight a deterministic
heuristic AI on a tactical map, then revisit any battle in a step-by-step
replay viewer.

- **Backend**: Python + FastAPI, SQLite persistence, pure-rules game engine.
- **Frontend**: vanilla JS/CSS — no bundler, no framework, runs on anything.
- **Designed for** 4 GB RAM laptops: no heavy tooling anywhere in the loop.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m gridlock.api.server
# open http://127.0.0.1:8000
```

## How to play

- You command the **blue** forces at the bottom; the **red** AI commands the top.
- Each unit gets **2 action points** per turn: 1 to **move**, 1 to **attack**
  (either order). *Wait* skips a unit.
- **Win conditions**
  1. Eliminate every enemy unit, **or**
  2. Hold an objective 🚩 at the end of **2** of your turns.
- Terrain matters:
  | Terrain | Effect |
  | --- | --- |
  | Open Ground | — |
  | Forest 🌲 | -2 damage taken (cover) |
  | Mountain ⛰️ / Water 〰️ | impassable |
  | High Ground ⬆️ | +2 attack power when firing from it |
  | Capture Point 🚩 | objective tile |
- Units:
  | Unit | HP | Move | Range | Power | Armor |
  | --- | --- | --- | --- | --- | --- |
  | 🪖 Vanguard | 12 | 4 | 1 | 5 | 1 |
  | 🎯 Sniper | 7 | 3 | 2–4 | 6 | 0 |
  | 🛡️ Heavy Tank | 18 | 2 | 1 | 7 | 3 |
- Combat is fully deterministic:
  `damage = max(1, power + highground − armor − cover)`.
- UI: blue tiles = valid moves, red = attack targets, hover for terrain info
  and **damage previews**, attacks need explicit confirmation. Undo, combat
  log, and End Turn live in the side HUD.

## Match history & replay

Every match is persisted to SQLite (`gridlock.db`): initial board, full state,
and an ordered structured event log. The **History & Replay** tab lists all
matches; open any of them in the replay viewer to step forward/backward or
auto-play the battle move by move. In-progress matches resume automatically
when the server restarts.

## Engineering

```
gridlock/engine/   pure rules, AI, replay (no I/O)
gridlock/storage/  SQLite persistence layer
gridlock/api/      FastAPI HTTP layer + static frontend
tests/             pytest suite: movement, terrain, combat, illegal moves,
                   AI execution, save/replay round-trips, API flow
```

Verification (also enforced in CI via `.github/workflows/ci.yml`):

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy gridlock
.venv/bin/pytest
```

See [AGENTS.md](./AGENTS.md) for architecture rules and
[CICD.md](./CICD.md) for the CI/CD standards this project inherits.
