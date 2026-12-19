"""Test-mode launcher: isolated agenda-task instance with its own config dir, tasks.json and HTTP port."""

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import common.conf_manager as conf_manager

CFG_TEST_PORT = 9510
CFG_TEST_BASE_DIR = Path.home() / 'Documents' / 'agenda-task-test'

# Daily crons at 05:0x never fire during a test run; side effects stay in /tmp.
SEED_TASKS = [
    {
        "id": "gui_theme1_demo",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "Theme 1 violet demo",
        "cron": {"minute": "0", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": ["/tmp/agenda_gui_demo.txt", "theme1 demo"],
        "kwargs": {},
        "status": "active",
        "state": "active",
        "skip_next": [],
        "theme": "theme1",
    },
    {
        "id": "gui_theme2_demo",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "Theme 2 cyan demo",
        "cron": {"minute": "1", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": ["/tmp/agenda_gui_demo.txt", "theme2 demo"],
        "kwargs": {},
        "status": "active",
        "state": "active",
        "skip_next": [],
        "theme": "theme2",
    },
    {
        "id": "gui_hide_demo",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "Hide demo",
        "cron": {"minute": "2", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": ["/tmp/agenda_gui_demo.txt", "hide demo"],
        "kwargs": {},
        "status": "active",
        "state": "active",
        "skip_next": [],
        "theme": "hide",
    },
    {
        "id": "gui_legacy_hidden",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "Legacy hidden task (no theme key)",
        "cron": {"minute": "3", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": ["/tmp/agenda_gui_demo.txt", "legacy demo"],
        "kwargs": {},
        "status": "active",
        "state": "active",
        "skip_next": [],
        "hidden": "yes",
    },
    {
        "id": "gui_plain_demo",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "No theme demo",
        "cron": {"minute": "4", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": ["/tmp/agenda_gui_demo.txt", "plain demo"],
        "kwargs": {},
        "status": "active",
        "state": "active",
        "skip_next": [],
        "theme": "",
    },
    {
        "id": "gui_complex_demo",
        "function": "mcp_server.write_file_task",
        "trigger_type": "cron",
        "description": "Complex task demo (2 subtasks)",
        "cron": {"minute": "5", "hour": "5", "day": "*", "month": "*", "day_of_week": "*"},
        "args": [],
        "kwargs": {},
        "subtasks": [
            {"function": "mcp_server.write_file_task", "args": ["/tmp/agenda_gui_demo_1.txt", "complex 1"],
             "kwargs": {}, "delay_minutes": 0, "description": "First subtask"},
            {"function": "mcp_server.write_file_task", "args": ["/tmp/agenda_gui_demo_2.txt", "complex 2"],
             "kwargs": {}, "delay_minutes": 1, "description": "Second subtask after 1 minute"},
        ],
        "status": "active",
        "state": "active",
        "skip_next": [],
        "theme": "theme1",
    },
]


def seed_tasks_json() -> None:
    CFG_TEST_BASE_DIR.mkdir(parents=True, exist_ok=True)
    (CFG_TEST_BASE_DIR / 'tasks.json').write_text(json.dumps(SEED_TASKS, indent=4), encoding='utf-8')
    (CFG_TEST_BASE_DIR / 'themes.json').write_text('[]', encoding='utf-8')


def main() -> int:
    seed_tasks_json()
    # Patch the config before the app import: scheduler and fast_api read cfg at import and startup.
    conf_manager.cfg.config_dir = CFG_TEST_BASE_DIR
    conf_manager.cfg.common.agenda_task.port = CFG_TEST_PORT
    import fast_api
    import uvicorn
    uvicorn.run(fast_api.app, host='127.0.0.1', port=CFG_TEST_PORT, log_config=None)
    return 0


if __name__ == '__main__':
    sys.exit(main())