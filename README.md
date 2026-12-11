# BeatBomberman

Rhythm-synced multiplayer Bomberman with Ghost Preview and deterministic 5-phase turn resolution (Phases 1–3 implemented per [`spec.md`](./spec.md)).

## Architecture

- `backend/` — Authoritative Python FastAPI + Asyncio WebSocket server, `GameEngine`, `IMapGenerator`, 5-phase `IPhaseProcessor` pipeline, `IRoomState` state machine, and `CppBotClient` async adapter.
- `frontend/` — React + TypeScript + HTML5 Canvas client with Web Audio API `BeatClock`, Cutoff lock scheduler, smooth movement interpolation, and semi-transparent local Ghost Preview.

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

3. Open `http://localhost:5173` in your browser, create a room, add AI bots (or join from another tab), ready up, and start the match.

## Running with Docker Compose

Build and start both backend and frontend containers:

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
