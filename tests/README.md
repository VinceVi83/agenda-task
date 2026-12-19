# agenda-task tests

Integration suite for the scheduler API plus a stdlib selftest. See [`../README.md`](../README.md) for the project.

## Run

| Command | Scope |
|---|---|
| `python tests/selftest.py` | Stdlib smoke checks against a running API (`/`, `/tasks`, `/functions`) |
| `python tests/run_tests.py` | All 8 integration tests, one pytest process each (starts its own API) |
| `python tests/run_tests.py 6` | Single test by number (1-8) |
| `python tests/run_tests.py -p` | All tests in parallel against one shared API process |
| `python common/tests/test_all.py` | Master runner: discovers every part under one fractional bar |
| `python -m pytest tests/test_gui.py --disable-server-fixture` | 8 Playwright GUI tests against the isolated test-mode instance (port 9510) |
| `python tests/testmode_server.py` | Manual test-mode instance: browse `http://127.0.0.1:9510/gui` (Ctrl-C to stop) |

When an API is already running on `system.port`, bypass the fixture:
```bash
python -m pytest tests/test_integration.py --disable-server-fixture
```

## Layout

| File | Role |
|---|---|
| `conftest.py` | Thin wiring: progress-bar hooks, perf logs, warnings filter, fixture re-export |
| `helpers.py` | API client (`make_api_request`), server fixture, `tasks.json` backup/restore |
| `test_integration.py` | The 8 integration tests |
| `run_tests.py` | Sequential/parallel runner with progress bar |
| `selftest.py` | Standalone check runner, stdlib only |
| `testmode_server.py` | Test-mode launcher: isolated config dir, seeded `tasks.json`, HTTP port 9510 |
| `test_gui.py` | Playwright GUI tests simulating user input against the test-mode instance |

## Tests

| # | Test | Covers |
|---|---|---|
| 1 | `test_1_one_shot_date_task` | One-shot `date` task executes at `run_date` |
| 2 | `test_2_cron_task_with_skip` | Cron task, skip one execution, resumes |
| 3 | `test_3_reschedule_with_expiry` | Reschedule to a faster cron, expiry reset |
| 4 | `test_4_reschedule_with_skip` | Reschedule combined with skip |
| 5 | `test_5_reschedule_and_reset` | Reset restores the original schedule |
| 6 | `test_6_complex_task_with_subtasks` | Ordered subtasks with cumulative delay |
| 7 | `test_7_complex_task_validation` | Negative `delay_minutes` rejected (HTTP 400) |
| 8 | `test_8_legacy_task_migration` | Legacy `function/args/kwargs` task still runs |

## GUI tests (test mode)

`tests/testmode_server.py` launches an isolated agenda-task instance: it patches `cfg.config_dir` to `~/Documents/agenda-task-test/` before importing the app, seeds a demo `tasks.json` (6 tasks covering theme1/theme2/hide/no-theme/legacy-hidden/complex) and serves plain HTTP on `127.0.0.1:9510` (`CFG_TEST_PORT`). The production config and `~/Documents/agenda-task/tasks.json` are never touched; the fixture in `test_gui.py` fails fast when the port is already served (stale server from a previous run).

| Item | Detail |
|---|---|
| Dependency | `playwright` in the shared venv + `playwright install chromium` |
| Viewport | 1440x1600: the task modal is taller than a 720p window and has no scroll on short screens |
| Side effect | The app's STT file server binds hardcoded port 9501 while test mode runs |
| Flag | Use `--disable-server-fixture` when an API instance already runs on `system.port` |

### GUI tests

| # | Test | Simulated user input |
|---|---|---|
| 1 | `test_gui_loads_with_theme_filter` | Page load, header, 5-option theme filter |
| 2 | `test_list_shows_seeded_tasks` | Switch to List tab, seeded rows |
| 3 | `test_theme_filter_switching` | Filter hide/theme1/no-theme/theme2/all; legacy hidden shows under Hide |
| 4 | `test_calendar_theme_styles` | Card colors (theme1 violet, theme2 cyan, hide dimmed) + theme badge |
| 5 | `test_create_task_via_modal` | Add modal: id, description, date trigger, theme, 2 subtasks with args and delay, Save |
| 6 | `test_edit_theme_roundtrip` | Edit modal prefills theme, change it, Save, restore |
| 7 | `test_delete_task_via_ui` | Delete button + confirm dialog |
| 8 | `test_pause_resume_via_ui` | Pause then resume buttons, status verified through the API |
| 9 | `test_modal_save_reachable_on_short_screen` | 720p viewport: modal scrolls internally, Save stays clickable |

## Conventions

Per `common/CONVENTIONS.md`:

1. Layout: `tests/` with pytest, thin conftest and standalone selftest.
2. Services: tests exercise the real running services.
3. Fail, never skip: no `pytest.skip`; missing targets fail with the reason.
4. Ports/targets come from `cfg`; run from the repo root.
5. Constants: `CFG_`-prefixed tunables in the top block of each script.
6. Every runner prints a final summary and exits 0 only when all checks pass.