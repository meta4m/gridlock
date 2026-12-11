# Gridlock

[![CI](https://github.com/meta4m/gridlock/actions/workflows/ci.yml/badge.svg)](https://github.com/meta4m/gridlock/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![No build step](https://img.shields.io/badge/frontend-vanilla%20JS%2FCSS-brightgreen.svg)](./gridlock/static)

A turn-based tactical grid strategy game for the browser, inspired by
*Into the Breach* and *Advance Wars*. You command the blue force against a
deterministic heuristic AI, then revisit any battle in a step-by-step replay
viewer.

The backend is the single source of truth for the rules: the frontend never
decides what is legal, it asks the server for orders and submits actions.

- **Backend** — Python 3.11+, FastAPI, SQLite persistence, pure-rules engine.
- **Frontend** — dependency-free vanilla JS/CSS, installable as a PWA. No
  bundler, no framework, no build step.
- **Designed for low-end machines** (4 GB RAM laptops): light tooling, small
  dependency tree, fast test suite.

---

## Features

- **Tactical combat** on hand-built, rotationally symmetric maps with terrain
  that matters: forest cover, high-ground attack bonus, impassable mountains
  and water, and objective capture points.
- **Three unit classes with active abilities** (once per turn, 1 AP):
  - 🪖 **Vanguard** — *Brace*: +3 damage reduction until your next turn.
  - 🎯 **Sniper** — *Mark*: the next attack on the target deals +2 damage.
  - 🛡️ **Heavy Tank** — *Push*: 2 damage and knockback to an adjacent enemy.
- **Deterministic AI** with three difficulties (`easy`, `normal`, `hard`) and
  weighted heuristics: focus fire, threat avoidance, cover, objectives.
- **Two win conditions** per match: eliminate the enemy force, or hold an
  objective at the end of two of your turns. Mutual annihilation is a draw.
- **Undo** within your turn, a structured combat log, and a prominent phase
  banner so you always know whose turn it is.
- **Full replay viewer** for every match, plus AI-turn playback on the battle
  board.
- **Persistence** in SQLite: in-progress matches resume automatically after a
  restart.
- **Keyboard accessible** board navigation (arrows, Enter/Space, Escape) and an
  in-game *How to Play* panel.

---

## Quick start

Requirements: Python 3.11+ and a virtualenv.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m gridlock.api.server
# open http://127.0.0.1:8000
```

The database (`gridlock.db`) is created automatically on first run.

### Configuration

| Variable / setting | Default | Notes |
| --- | --- | --- |
| Host / port | `127.0.0.1:8000` | `python -m gridlock.api.server` |
| Database | `gridlock.db` | SQLite file in the project root |

---

## How to play

You command the **blue** forces; the **red** AI commands the opposing side.
Each unit has **2 action points** per turn: 1 to move and 1 to attack or use
its ability (in any order). *Wait* spends a unit's remaining actions.

**Win conditions**

1. Eliminate every enemy unit, **or**
2. Hold an objective 🚩 at the end of **2** of your turns.

**Terrain**

| Terrain | Effect |
| --- | --- |
| Open Ground | — |
| Forest 🌲 | −2 damage taken (cover) |
| Mountain ⛰️ / Water 〰️ | impassable |
| High Ground ⬆️ | +2 attack power when firing from it |
| Capture Point 🚩 | objective tile |

**Units**

| Unit | HP | Move | Range | Power | Armor | Ability |
| --- | --- | --- | --- | --- | --- | --- |
| 🪖 Vanguard | 12 | 4 | 1 | 5 | 1 | Brace |
| 🎯 Sniper | 7 | 3 | 2–4 | 6 | 0 | Mark |
| 🛡️ Heavy Tank | 18 | 2 | 1 | 7 | 3 | Push |

Combat is fully deterministic:

```text
damage = max(1, power + high-ground − armor − cover − brace [± mark])
```

**Controls** — click a unit, then a blue move tile or a red target. Hover a
cell for terrain info and damage previews; attacks need explicit confirmation.
On the board you can also use the arrow keys, `Enter`/`Space` to act, and
`Escape` to cancel.

---

## PWA / offline

Gridlock ships as a Progressive Web App:

- `gridlock/static/manifest.webmanifest` describes the app (name, icons,
  standalone display, theme color).
- `gridlock/static/sw.js` is served from `/sw.js` so it controls the whole
  origin. It caches the app shell for offline use and **never caches `/api/`
  responses** — gameplay always talks to the live server.
- Icons live in `gridlock/static/icons/` (PNG + SVG, including a maskable icon).

Service workers require a **secure context**: `https://` or `localhost`.
Browsers will offer “Install app” / “Add to Home Screen” once the app is loaded
from such an origin.

> When you change the frontend, bump `CACHE` in `sw.js` (keep it in sync with
> `BUILD_TAG` in `gridlock/api/server.py`) so installed clients fetch the new
> shell.

---

## Running it on GitHub

**GitHub Pages cannot host the game**: Pages only serves static files, and
Gridlock needs the Python/FastAPI backend for rules, AI, and persistence.
What GitHub *can* do:

- **Host the source, issues, and CI** (this repository).
- **Run the test suite** on every push/PR via GitHub Actions
  (`.github/workflows/ci.yml`).
- **Serve a static-only preview** of the shell on Pages if you ever want a
  demo page without gameplay.

To play a deployed instance you need a host that runs Python:

- **GitHub Codespaces** (dev container, quickest, needs a GitHub plan/quota),
- any container/PaaS host (Render, Fly.io, Railway, a VPS…), or
- a small home server behind a reverse proxy.

The included app is a single FastAPI process with SQLite, so a one-container
deployment is enough. HTTPS is required for PWA installation (all the hosts
above provide it).

---

## API

The frontend is just a client of the JSON API:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness + number of matches loaded |
| `GET` | `/api/config` | Maps, difficulties, unit stats, abilities, AI weights |
| `POST` | `/api/matches` | Start a match (`map_name`, `difficulty`) |
| `GET` | `/api/matches` | List saved matches |
| `GET` | `/api/matches/{id}` | Current match state |
| `GET` | `/api/matches/{id}/orders` | Legal moves/attacks/ability targets |
| `POST` | `/api/matches/{id}/actions` | `move` / `attack` / `wait` / `ability` |
| `POST` | `/api/matches/{id}/end_turn` | End your turn, run the AI phase |
| `POST` | `/api/matches/{id}/undo` | Undo your last action |
| `GET` | `/api/matches/{id}/replay?step=N` | Board snapshot + event at step N |

Illegal actions are rejected with **HTTP 400** and a readable message; the
engine validation is never bypassed.

---

## Architecture

```text
gridlock/
├── engine/            # Pure game logic - no I/O allowed here
│   ├── models.py      #   Terrain, Side, Unit, UnitKind, Ability, stat tables
│   ├── maps.py        #   Map presets (ASCII art, rotationally symmetric)
│   ├── rules.py       #   Movement BFS, targeting, combat math, validation
│   ├── match.py       #   MatchState: turn flow, events, undo, win conditions
│   ├── ai.py          #   Deterministic heuristic AI (difficulty weights)
│   └── replay.py      #   Pure event-log replay reconstruction
├── storage/db.py      # SQLite persistence (matches + structured event log)
├── api/server.py      # FastAPI HTTP layer + static frontend
└── static/            # Vanilla JS/CSS frontend, PWA manifest & service worker
tests/                 # pytest suite (rules, AI, persistence, replay, API)
```

Key invariants:

- `engine/` never imports `fastapi`, `sqlite3`, or performs I/O.
- The backend validates every action; the client only renders hints.
- The AI is deterministic: no randomness, ordered tie-breaks.
- Every mutation is a structured event; a match is reconstructible from
  `initial_state + events`.

---

## Development

```bash
.venv/bin/ruff check .          # lint
.venv/bin/ruff format .         # format
.venv/bin/mypy gridlock         # type check
.venv/bin/pytest               # tests (fast, in-memory SQLite)
```

CI (`.github/workflows/ci.yml`) runs lint, format check, mypy, and pytest on
every push and pull request. Full production builds are not part of this
project (there is nothing to bundle), so local checks are the whole loop.

See [AGENTS.md](./AGENTS.md) for the engineering rules and
[CICD.md](./CICD.md) for the inherited CI/CD standards.

---

## Credits & stack

**Agents and models**

- **Initial scaffolding and the first playable version** were built by
  **QWEN4-35B**, self-hosted on Google Colab. The game started as a small
  experiment to try out that model.
- **Polishing, gameplay depth, and engineering hardening** (unit abilities,
  AI-turn playback, draw handling, registry eviction, PWA support, tests and
  docs) were done by the **OpenCode** coding agent running
  **SubQ Savant 1.4** (`subq-savant-1.4`, SubQ AI).

**Complete stack**

| Layer | Technology |
| --- | --- |
| Backend language | Python 3.11+ |
| Web framework | FastAPI + Uvicorn |
| Validation / serialization | Pydantic |
| Persistence | SQLite via the standard-library `sqlite3` |
| Frontend | Vanilla JavaScript (ES2020+) and CSS — no framework, no bundler, no build step |
| PWA | Web App Manifest + Service Worker (`sw.js`) |
| Testing | pytest + httpx (`TestClient`) |
| Linting / formatting | Ruff |
| Static typing | mypy (`disallow_untyped_defs`) |
| CI | GitHub Actions (`.github/workflows/ci.yml`) |
| License | MIT |

---

## Roadmap

- More maps and a symmetric map generator.
- Missions / campaign structure.
- Fog of war and vision ranges.
- Sound and richer animations.
- Replay scrubber and per-event log side by side.

---

## License

[MIT](./LICENSE) © 2026 meta4m
