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
| `python -m pytest tests/test_gui.py --disable-server-fixture` | 23 Playwright GUI tests against the isolated test-mode instance (port 9510) |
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

`tests/testmode_server.py` launches an isolated agenda-task instance: it patches `cfg.config_dir` to `~/Documents/agenda-task/mock/` before importing the app, seeds a demo `tasks.json` (6 tasks covering default/hide/legacy-hidden/complex) and serves plain HTTP on `127.0.0.1:9510` (`CFG_TEST_PORT`). Production data (`~/Documents/agenda-task/tasks.json`, `themes.json`) is never touched — all test data lives in the `mock/` subdirectory; the fixture in `test_gui.py` fails fast when the port is already served (stale server from a previous run).

| Item | Detail |
|---|---|
| Dependency | `playwright` in the shared venv + `playwright install chromium` |
| Viewport | 1440x1600: the task modal form overflows a 720p window; its body scrolls between the pinned header and the pinned Save/Cancel footer (short-screen layout covered by test 16) |
| Side effect | The app's STT file server binds hardcoded port 9501 while test mode runs |
| Flag | Use `--disable-server-fixture` when an API instance already runs on `system.port` |

### GUI tests

| # | Test | Simulated user input |
|---|---|---|
| 1 | `test_gui_loads_with_theme_filter` | Page load, header, 3-option theme filter (Default preselected) |
| 2 | `test_list_shows_seeded_tasks` | Switch to List + All filter, seeded rows |
| 3 | `test_theme_filter_switching` | Filter hide/Default/all; legacy hidden shows under Hide |
| 4 | `test_calendar_theme_styles` | Card styles (hide dimmed + badge, Default green border) |
| 5 | `test_create_task_via_modal` | Add modal: id, description, date trigger, theme, 2 subtasks with args and delay, Save |
| 6 | `test_edit_theme_roundtrip` | Edit modal prefills theme, change it, Save, restore |
| 7 | `test_delete_task_via_ui` | Delete button + confirm dialog |
| 8 | `test_pause_resume_via_ui` | Pause then resume buttons, status verified through the API and tasks.json |
| 9 | `test_create_oneshot_task_via_modal_json` | One-shot creation (date trigger): tasks.json block + next-execution |
| 10 | `test_create_cron_task_via_modal_json` | Cron creation: cron block + next-execution in tasks.json |
| 11 | `test_skip_cron_occurrence_via_calendar` | Calendar ⏭️ toggles skip_next, Skipped badge, API skip round-trip |
| 12 | `test_cron_temporary_reschedule_via_modal` | Temporary checkbox + end date → reschedule; Reset restores the original cron |
| 13 | `test_cron_permanent_edit_via_modal` | Permanent cron edit (minute, day of week) via PUT |
| 14 | `test_oneshot_run_date_change_via_modal` | One-shot execution date changed via the edit modal |
| 15 | `test_oneshot_cleanup_after_execution` | One-shot self-removes from tasks.json right after execution |
| 16 | `test_modal_save_reachable_on_short_screen` | 720p viewport: header and Save/Cancel footer stay pinned, only the form body scrolls |
| 17 | `test_save_blocked_when_required_arg_empty` | Required subtask args enforced: red border + inline message until filled |
| 18 | `test_subtask_reorder_via_drag` | ⠿ handle drag & drop reorders subtask rows; Remove and Cancel still work |
| 19 | `test_add_and_delete_user_theme_via_manager` | Theme manager: add a user theme (filter option, red card), delete → tasks fall back to no theme |
| 20 | `test_themes_api_validation` | /themes contract: 400 validation, built-in protection, 404 unknown |
| 21 | `test_utils_methods_discovered` | Utils static methods indexed with signatures, selectable in the modal |
| 22 | `test_utils_method_execution` | One-shot on `conf_manager.Utils.get_server_ip` runs and self-cleans |
| 23 | `test_func_filter_dropdown` | Function field: substring filter, dropdown click + Enter select, outside-click close |

### Scenario coverage (tasks.json verified)

The lifecycle tests read `~/Documents/agenda-task/mock/tasks.json` directly (`_json_task` helper);
nothing touches the production config, and the one-shot of test 15 only runs the harmless
`/tmp` writer function — verification needs no real execution side effects.

| Scenario | Test |
|---|---|
| Create a one-shot task (date trigger) | 9 |
| Create a cron task | 10 |
| Pause / resume | 8 |
| Skip a cron occurrence (calendar ⏭️ + API) | 11 |
| Temporary cron change (reschedule + end date) | 12 |
| Reset a temporary cron change | 12 |
| Permanent cron change | 13 |
| Change a one-shot execution date | 14 |
| One-shot cleanup after execution (no manual delete) | 15 |
| Add / delete user themes (manager modal + API) | 19, 20 |
| Select / execute a Utils method (`conf_manager.Utils.*` task) | 21, 22 |
| Required subtask arg blocks the save until filled | 17 |
| Reorder subtask rows by dragging | 18 |

### Visual feedback (artifacts)

Each run records the whole suite as one video (`~/Documents/agenda-task/mock/artifacts/videos/*.webm`).
Screenshots are captured **only on test failure** (`.../artifacts/screenshots/<test>.png`) for quick
diagnosis; previous videos and failure screenshots are removed when the fixture starts. Artifacts live
in the test instance's config directory (`CFG_TEST_BASE_DIR`), outside the repo; the fixture prints
the locations at teardown (visible with `-s`).

## Conventions

Per `common/CONVENTIONS.md`:

1. Layout: `tests/` with pytest, thin conftest and standalone selftest.
2. Services: tests exercise the real running services.
3. Fail, never skip: no `pytest.skip`; missing targets fail with the reason.
4. Ports/targets come from `cfg`; run from the repo root.
5. Constants: `CFG_`-prefixed tunables in the top block of each script.
6. Every runner prints a final summary and exits 0 only when all checks pass.