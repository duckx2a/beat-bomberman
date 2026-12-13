# BeatBomberman

Rhythm-synced multiplayer Bomberman with Ghost Preview, deterministic 5-phase turn resolution, and a C++17/`pybind11` multi-difficulty AI core (Phases 1–4 implemented per [`spec.md`](./spec.md)).

## Architecture

- `cpp_ai/` — C++17 + CMake + `pybind11` native AI engine (`beat_bomberman_cpp`): Flyweight `ArenaTopology`, zero-allocation `FastSimulator`, 4-tier `ISearchStrategy` (`easy` / `normal` / `hard` / `master` including 2-bomb chain threats, simultaneous `MovementGame`, shrink-pace-aware urgency scaling, and 64-cell Bitboard Alpha-Beta + Fictitious Play endgame solver), and RAII `CppBotAgent` with cooperative `std::atomic<bool>` cancellation.
- `backend/` — Authoritative Python FastAPI + Asyncio WebSocket server, `GameEngine`, multi-strategy `IMapGenerator`, configurable `ShrinkPace`, 5-phase `IPhaseProcessor` pipeline, server-computed blast/chain preview & tiered `danger_actions` masks, `IRoomState` state machine, and `CppBotClient` async adapter with per-bot difficulty control.
- `frontend/` — Pure Thin-Client React + TypeScript + HTML5 Canvas client with Web Audio API `BeatClock`, Cutoff lock scheduler, smooth movement interpolation, local Ghost Preview (with opposite-key cancel), server-driven two-tier danger telegraphing, and waiting-room controls for map layout, shrink pace, BPM, and per-bot difficulty.

## Arena Options & Gameplay Mechanics

### Map Presets (`IMapGenerator`)

All map strategies enforce rotational/central symmetry, keep spawn safe zones clear with at least 2 open exits, and guarantee full board connectivity:

- `classic` (`StandardMapGenerator`) — Uniform even-coordinate pillar grid.
- `labyrinth` (`LabyrinthMapGenerator`) — Symmetric corridor bars creating dead-ends and L-shaped ambush corners while keeping the center 3×3 accessible for endgame shrink.
- `fortress` (`FortressMapGenerator`) — Central walled chamber with four 1-tile gates, interior tactical pillars, and outer-ring bastions / alcoves.

### Shrink Pace (`ShrinkPace`)

- `fast` *(default)* — Early action (~30% first shrink turn, 50% interval; e.g. 2P starts shrinking at turn 45, every 10 turns).
- `standard` — Mid-paced matches (~55% first shrink turn, 70% interval; e.g. 2P starts at turn 82, every 14 turns).
- `arena` *(Endurance)* — Full long-form tournament timing (e.g. 2P starts at turn 150, every 20 turns).

### Authoritative Blast Telegraphing & Controls

- **Server-Computed Preview**: Each `BEAT_STATE` includes authoritative Phase-4 `blast_cells` (wall/crate/bomb occlusion + shortest-path chain-detonation countdowns), per-player `bomb_preview_cells`, and structured two-tier `danger_actions` (`safe`, amber `caution` when standing in an upcoming blast radius `rem >= 1`, and crimson `lethal` when detonating this turn / chained / in active flames).
- **Controls**: Move with `WASD` / Arrow keys, toggle bomb with `Space` / `Enter`, stay with `Q` / `.`, or press the opposite direction of your current Ghost Preview to pull it back to stay (`S`).

## Building the C++17 AI Core (`beat_bomberman_cpp`)

Requires a C++17 compiler, CMake ($\ge 3.18$), and `pybind11` installed in `backend/.venv`:

```bash
backend/.venv/bin/pip install pybind11
cmake -S cpp_ai -B cpp_ai/build \
  -DCMAKE_BUILD_TYPE=Release \
  -DPython3_EXECUTABLE="$(pwd)/backend/.venv/bin/python" \
  -Dpybind11_DIR="$(backend/.venv/bin/python -m pybind11 --cmakedir)" \
  -DBEAT_BOMBERMAN_OUTPUT_DIR="$(pwd)/backend"
cmake --build cpp_ai/build --parallel
```

## Bot Difficulty Tiers

Each AI bot slot in a waiting room can independently select one of 4 difficulty tiers:

- `easy` (`NoviceStrategy`) — Short horizon (5), simulated 1-beat reaction lag on newly placed distant enemy bombs, crate-focused wandering, softmax move sampling.
- `normal` (`TacticalStrategy`) — Default balanced opponent for 70–100 BPM human play; 6-turn forecast, weighted center navigation, reactive play without simultaneous drop prediction, mild softmax sampling.
- `hard` (`AdvancedSearchStrategy`) — 10-turn forecast, escape bottleneck width, tunnel risk, multi-enemy threat enumeration (`delay=0..1`) and blocking anticipation.
- `master` (`MasterSearchStrategy`) — Full arena-strength AI (12-turn horizon) with 2-bomb chain-extension threats, simultaneous volley + multi-enemy envelope, full `MovementGame` collision minimax, and 64-cell bitboard Alpha-Beta + Fictitious Play endgame solver.

## Running Backend Tests

```bash
backend/.venv/bin/pytest -v backend/tests
```

## Running the Application

1. Start the FastAPI WebSocket server:

```bash
backend/.venv/bin/uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

2. Start the Vite React frontend (in another terminal):

```bash
npm --prefix frontend run dev
```

3. Open `http://localhost:5173` in your browser, create a room, add AI bots with your chosen difficulties (or join from another tab), ready up, and start the match.

## Running with Docker Compose

Build and start both backend (compiling `cpp_ai/` in a multi-stage Docker build) and frontend containers:

```bash
docker compose up --build -d
```

Then open `http://localhost:8080` in your browser (Nginx serves the frontend and proxies `/api` and `/ws` to the FastAPI backend).

Optional port overrides:

```bash
FRONTEND_PORT=3000 BACKEND_PORT=8000 docker compose up --build -d
```

Stop and remove containers:

```bash
docker compose down
```
