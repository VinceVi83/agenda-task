# Scheduler API & Service Orchestrator

A FastAPI service and browser UI for managing scheduled Python tasks and MCP tools.

## Features
- Schedule one-time and cron-triggered tasks.
- Complex tasks: an ordered list of subtasks, each with a cumulative delay after the previous one.
- Per-task UI themes: a non-deletable `Hide` theme plus user-defined themes (name + color) managed from the header; tasks without a theme use `Default`.
- List, update, remove, pause, resume, skip, and reschedule tasks.
- Discover Python functions (top-level and static utility-class methods such as `conf_manager.Utils`) from configured scripts and tools from MCP SSE servers.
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
| GET, POST | `/themes` | List/create themes (built-in + user) |
| DELETE | `/themes/{theme_id}` | Delete a user theme; affected tasks fall back to no theme |
| POST | `/tasks/instant` | Execute immediately |
| POST | `/shutdown` | Shut down the scheduler |
| GET | `/gui` | Serve `index.html` |
| GET | `/functions`, `/function_docs.json` | Read function index |
| GET | `/api/config` | Return UI API URL |
| GET | `/logs`, `/logs/list` | Read configured log files/profiles |
| POST | `/stt` | Upload audio for transcription and MCP dispatch |

## Task model

| Field | Type | Notes |
|---|---|---|
| `id` | str | Unique identifier |
| `trigger_type` | `cron` \| `date` | Trigger kind |
| `cron` / `run_date` | object / ISO str | Trigger parameters |
| `subtasks` | list | Ordered calls: `{function, args, kwargs, delay_minutes, description}` |
| `function`, `args`, `kwargs` | — | Legacy single-call form; migrated to one subtask on load |
| `theme` | `""` \| `theme1` \| `theme2` \| `hide` | UI theme; legacy `hidden: "yes"` migrates to `theme: "hide"` |
| `state`, `status`, `skip_next`, `end_date` | — | Lifecycle and scheduling controls |

Delays are minutes waited after the previous subtask (first subtask always 0); the chain runs inside the job thread. Negative delays are rejected with HTTP 400.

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
    ├── __init__.py
    ├── conftest.py          # Pytest wiring (progress bar, fixtures)
    ├── helpers.py           # API client, server fixture, tasks.json backup
    ├── run_tests.py         # Integration-test runner
    ├── selftest.py          # Standalone stdlib smoke checks
    ├── test_gui.py          # Playwright GUI tests (test-mode instance)
    ├── test_integration.py
    └── testmode_server.py   # Isolated test-mode launcher (config dir, tasks.json, port 9510)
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
The API binds to `0.0.0.0` on `system.port` (example: `18888`). Open `http://localhost:18888/gui` for the UI; no separate frontend process starts.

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
Create a complex task: a 7:00 cron with two subtasks, the second one 5 minutes later:
```bash
curl -i -X POST http://127.0.0.1:18888/tasks \
  -H 'Content-Type: application/json' \
  -d '{"id":"example-complex","trigger_type":"cron","cron":{"minute":"0","hour":"7","day":"*","month":"*","day_of_week":"*"},"subtasks":[{"function":"mcp_server.display","args":["morning"],"delay_minutes":0},{"function":"mcp_server.display","args":["coffee"],"delay_minutes":5}],"theme":"theme1"}'
```
See `fast_api.py` for other route definitions and request models.

## Extend
Add public documented Python functions to a `.py` file and list it under `system.scripts`. Configure remote MCP tools under `system.mcp_servers`. UI changes belong in `index.html`; API routes in `fast_api.py`; scheduler behavior in `scheduler.py`.

## Tests
Run from the repository root with a configured environment:
```bash
python tests/selftest.py                # Stdlib smoke checks (needs the API running)
python tests/run_tests.py               # Full integration suite (manages the API process)
python tests/run_tests.py -p            # Parallel suite against one shared API
python common/tests/test_all.py         # Master runner: all parts under one bar
python -m pytest tests/test_gui.py --disable-server-fixture   # Playwright GUI suite (isolated test mode)
```
Integration tests create and delete `test_*` tasks and write `/tmp/test_*.txt` markers; the API process binds `system.port`. The GUI suite launches an isolated test-mode instance (`tests/testmode_server.py`: own config dir `~/Documents/agenda-task/mock/`, seeded `tasks.json`, plain HTTP on `127.0.0.1:9510`) and drives it with headless Chromium; it needs `playwright` plus `playwright install chromium`. See [`tests/README.md`](tests/README.md) for details.

## Credits and license
Copyright (c) 2026 Vincent NGUYEN. Distributed under the MIT License; see [`LICENSE`](LICENSE).
