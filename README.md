# Scheduler API & Service Orchestrator

A Python task scheduler exposed through a FastAPI service, with a browser UI in `index.html`. It schedules one-time and cron-triggered tasks, indexes Python functions configured in `system.scripts`, and can discover tools from configured MCP servers over SSE.

## Implemented features

- FastAPI endpoints for health, task CRUD, pause/resume, one-time/cron scheduling, skip occurrences, temporary rescheduling, next execution, and scheduler configuration (`days_to_show`).
- APScheduler-backed task execution and persisted task/function documentation JSON files in the configuration directory supplied by `common.conf_manager`.
- Function documentation generated at startup by scanning Python files in `system.scripts`; MCP tools can also be queried from configured SSE servers.
- Static browser UI served at `/gui` and system endpoints for available functions, log files.
- An `/stt` audio-upload endpoint that forwards transcriptions to an MCP tool. This path depends on `common.llm_client` and an MCP server.

## Requirements

- Python 3.10+
- Directly imported third-party modules include FastAPI, Uvicorn, Pydantic, APScheduler, MCP client, FastMCP, `nest_asyncio`, and (for tests) pytest and requests.

## Run

From the repository root, after initializing `common`, installing dependencies and making configuration available to the config manager:

```bash
python main.py
```

### HTTP examples

The root endpoint is a health check. Loopback requests bypass Basic authentication in the current implementation:

```bash
curl -i http://127.0.0.1:18888/
curl -i http://127.0.0.1:18888/tasks
```

Create a one-time task (replace the date with a future ISO timestamp and ensure `mcp_server.display` is present in the generated function index):

```bash
curl -i -X POST http://127.0.0.1:18888/tasks \
  -H 'Content-Type: application/json' \
  -d '{"id":"example-once","function":"mcp_server.display","trigger_type":"date","run_date":"<FUTURE_ISO_DATETIME>","args":["hello from the scheduler"]}'
```

For clients not on loopback or the implementation's exempt `192.168.0.0/16` range, requests require configured Basic credentials. The `/api/config` endpoint advertises an HTTPS URL, but `main.py` starts Uvicorn without TLS; do not infer working HTTPS from that response.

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

See the FastAPI application source for request models and response details. Authentication applies to these routes as implemented in `fast_api.py`.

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

`tasks.json`, `function_docs.json`, and `config.json` are read/written at runtime, not checked-in project files. The task and function index paths use `cfg.config_dir`; the scheduler's `config.json` is separately opened as a relative path in the current working directory.

## Extending with a task function or MCP server

- **Static Python function:** add a public function to a `.py` file and list that file in `system.scripts`. `MCPManager` scans configured files with Python's AST and publishes documented function names such as `mcp_server.display`. Provide a docstring; argument documentation is extracted from an `Args:` section. Function execution/import behavior lives partly in `scheduler.py`; test additions in a controlled environment before scheduling side effects.
- **MCP server:** add a server entry beneath `system.mcp_servers`, with a unique server identifier and `host`/`port` reachable by this application over the `/sse` endpoint. The code discovers tools on startup; no external service is included or started by this repository's `main.py`.
- **Browser UI/API:** update `index.html` for UI changes or add routes/models in `fast_api.py`; scheduling behavior belongs in `scheduler.py`.

## Tests

The checked-in suite is integration-oriented and starts/contacts an API server; it is not a unit-only, isolated suite. From the repository root, after configuring the submodule and service settings:

```bash
python tests/run_tests.py
```

The runner also accepts test numbers `1`–`5`, `--load-test`, and `-p`/`--parallel` (the parallel path requires `psutil`). It can create/modify runtime task state, bind network ports, and clean temporary files. The tests were **not run** as part of this documentation update; no passing status is claimed.

## Known limitations and unverified items

- The archive contains an empty `common/` directory despite `.gitmodules` declaring a submodule. `common.conf_manager`, `common.llm_client`, logging setup, `Utils`, configuration search paths, environment-variable handling and their defaults are consequently unavailable for inspection.
- There is no dependency manifest, Dockerfile, CI configuration, `.env_template`, or function-doc generator in the supplied tree. The previous README's generator command, Streamlit frontend, generated `gui.py`/`config_loader.py` files and several claimed capabilities were stale or referenced absent files.
- `main.py` imports several modules it does not use, and its frontend process variable is never started. The backend is the only process launched by this entry point.
- The sample's `system.python_bin` and `multiroom.python_bin` are not read by the checked-in Python files. `discord` and `multiroom` settings may be used by `Utils` from the missing submodule; that cannot be verified.
- `system.scripts` has a code fallback of an empty list; MCP server list access also falls back to empty. MCP host/port lookups fall back to `127.0.0.1`/`8001` in some paths. Requiredness/defaults of other settings depend on `common` and cannot be confirmed.
- The API has permissive CORS settings and an authentication bypass for loopback and `192.168.0.0/16`. Assess exposure before deployment. Static service binding and the `/api/config` HTTPS URL do not establish TLS support when launched by `main.py`.
- Fixed STT service settings (`/tmp/audio`, port `9501`, 25 MiB upload cap) are embedded in `fast_api.py`, not configurable through the supplied YAML.

## Credits and license

Copyright (c) 2026 Vincent NGUYEN. Distributed under the MIT License; see [`LICENSE`](LICENSE).
