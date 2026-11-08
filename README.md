# Scheduler API & Service Orchestrator

A FastAPI service and browser UI for managing scheduled Python tasks and MCP tools.

## Features
- Schedule one-time and cron-triggered tasks.
- List, update, remove, pause, resume, skip, and reschedule tasks.
- Discover Python functions from configured scripts and tools from MCP SSE servers.
- Serve a browser UI at `/gui`; provide task, function, log, and configuration endpoints.
- Include example FastMCP tools in `mcp_server.py`.

## Prerequisites
- Python 3.10 or later and Git with submodule support.
- Source-imported packages: FastAPI, Uvicorn, Pydantic, APScheduler, MCP, FastMCP, and `nest_asyncio`. Tests also use pytest and requests.

### API endpoints in the source

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Health check |
| GET, POST | `/config` | Read/update the calendar `days_to_show` setting |
| GET, POST | `/tasks` | List/create tasks |
| PUT, DELETE | `/tasks/{task_id}` | Modify/remove a task |
| POST | `/tasks/{task_id}/pause` or `/resume` | Pause/resume |
| POST | `/tasks/{task_id}/reschedule` or `/reset-reschedule` | Temporary cron change/reset |
| POST, DELETE | `/tasks/{task_id}/skip/{number}` | Add/remove a skip count |
| GET | `/tasks/{task_id}/next-execution` | Read next scheduled time |
| POST | `/tasks/instant` | Execute immediately |
| POST | `/shutdown` | Shut down the scheduler |
| GET | `/gui` | Serve `index.html` |
| GET | `/functions`, `/function_docs.json` | Read function index |
| GET | `/api/config` | Return UI API URL |
| GET | `/logs`, `/logs/list` | Read configured log files/profiles |
| POST | `/stt` | Upload audio for transcription and MCP dispatch |

## Repository structure

```text
.
├── .gitmodules              # Declares required common/ submodule
├── LICENSE                  # MIT license, 2026 Vincent NGUYEN
├── README.md
├── config_example.yaml      # Example settings, with comments/placeholders
├── common/                  # Empty in supplied archive; populated by Git submodule
├── fast_api.py              # FastAPI app, HTTP routes, STT endpoint
├── index.html               # Browser interface served at /gui
├── main.py                  # Starts the API through Uvicorn
├── mcp_server.py            # Example FastMCP tools
├── scheduler.py             # APScheduler integration, MCP/function loading
└── tests/
    ├── conftest.py
    ├── run_tests.py         # Integration-test runner
    └── test_integration.py
```

## Install
Clone with submodules, or initialize an existing checkout:
```bash
git clone --recurse-submodules <REPOSITORY_URL>
cd agenda-task-main
# Existing checkout: git submodule update --init --recursive
```
Create a virtual environment and install the import-derived packages:
```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install fastapi uvicorn pydantic apscheduler mcp fastmcp nest_asyncio pytest requests
```
Install any additional dependencies required by `common` as specified by that submodule.

## Configuration

Complete the `config.yaml` file created in `~/Documents/Projectdir` at execution, using [`config_example.yaml`](config_example.yaml) as a reference. Replace the placeholders with your own values and never share your credentials.

## Run
After initializing the submodule, installing packages, and configuring settings:
```bash
python main.py
```
The API binds to `0.0.0.0` on `system.port` (example: `18888`). Open `http://localhost:18888/gui` for the UI; no separate frontend process starts. The application was not run for this update.

## Usage examples
Loopback requests bypass Basic authentication in the current implementation:
```bash
curl -i http://127.0.0.1:18888/
curl -i http://127.0.0.1:18888/tasks
```
Create a one-time `mcp_server.display` task at a future time. Ensure `mcp_server.py` is included in `system.scripts`:
```bash
curl -i -X POST http://127.0.0.1:18888/tasks \
  -H 'Content-Type: application/json' \
  -d '{"id":"example-once","function":"mcp_server.display","trigger_type":"date","run_date":"2030-01-01T12:00:00","args":["hello"]}'
```
See `fast_api.py` for other route definitions and request models.

## Repository structure
- `main.py` — starts Uvicorn and the API; `fast_api.py` — API routes and UI serving.
- `scheduler.py` — scheduling, indexing, and MCP discovery; `index.html` — browser UI.
- `mcp_server.py` — example tools; `config_example.yaml` — configuration reference.
- `common/` — required submodule, empty in the supplied archive; `tests/` — integration tests.
- `LICENSE` — MIT license.

## Extend
Add public documented Python functions to a `.py` file and list it under `system.scripts`. Configure remote MCP tools under `system.mcp_servers`. UI changes belong in `index.html`; API routes in `fast_api.py`; scheduler behavior in `scheduler.py`.

## Tests
After configuration, run the integration test runner from the repository root:
```bash
python tests/run_tests.py
```
Tests start or contact an API process, bind ports, and may modify runtime task state. Tests were not run for this update; results are unverified.

## Credits and license
Copyright (c) 2026 Vincent NGUYEN. Distributed under the MIT License; see [`LICENSE`](LICENSE).
