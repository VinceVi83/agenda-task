"""GUI tests: Playwright drives the test-mode agenda-task instance like a real user."""

import json
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests
from playwright.sync_api import expect, sync_playwright

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from .testmode_server import CFG_TEST_BASE_DIR, CFG_TEST_PORT, seed_tasks_json
except ImportError:
    from testmode_server import CFG_TEST_BASE_DIR, CFG_TEST_PORT, seed_tasks_json

BAR_OPTIONS = {"title": "gui", "cell_width": 3}

CFG_GUI_URL = f'http://127.0.0.1:{CFG_TEST_PORT}'
CFG_SERVER_SCRIPT = 'tests/testmode_server.py'
CFG_SERVER_LOG_PATH = '/tmp/agenda_gui_test_server.log'
CFG_SERVER_READY_RETRIES = 90
CFG_HTTP_TIMEOUT = 10
CFG_SEED_IDS = ['gui_theme1_demo', 'gui_theme2_demo', 'gui_hide_demo',
                'gui_legacy_hidden', 'gui_plain_demo', 'gui_complex_demo']
CFG_TASKS_JSON_PATH = CFG_TEST_BASE_DIR / 'tasks.json'
CFG_FUNCTION = 'mcp_server.write_file_task'
CFG_ONESHOT_LEAD_SECONDS = 30
CFG_UTILS_LEAD_SECONDS = 15
CFG_CLEANUP_TIMEOUT = 150
CFG_CLEANUP_POLL_SECONDS = 2
CFG_ARTIFACTS_DIR = CFG_TEST_BASE_DIR / 'artifacts'


@pytest.fixture(scope='module')
def gui_server():
    # Fail fast on a stale test-mode server: it would serve the previous run's tasks.json.
    try:
        requests.get(f'{CFG_GUI_URL}/', timeout=1)
        pytest.fail(f'Port {CFG_TEST_PORT} already serves; kill the stale test-mode server first')
    except requests.RequestException:
        pass
    seed_tasks_json()
    log_file = open(CFG_SERVER_LOG_PATH, 'w')
    process = subprocess.Popen(
        [sys.executable, CFG_SERVER_SCRIPT],
        cwd=str(_ROOT), stdout=log_file, stderr=log_file, text=True)
    ready = False
    for _ in range(CFG_SERVER_READY_RETRIES):
        if process.poll() is not None:
            break
        try:
            if requests.get(f'{CFG_GUI_URL}/', timeout=1).status_code == 200:
                ready = True
                break
        except requests.RequestException:
            time.sleep(1)
    if not ready:
        process.terminate()
        process.wait()
        log_file.close()
        pytest.fail(f'Test-mode server did not start; see {CFG_SERVER_LOG_PATH}')
    yield CFG_GUI_URL
    process.terminate()
    process.wait()
    log_file.close()


@pytest.fixture(scope='module')
def page(gui_server):
    videos_dir = CFG_ARTIFACTS_DIR / 'videos'
    videos_dir.mkdir(parents=True, exist_ok=True)
    for old_video in videos_dir.glob('*.webm'):
        old_video.unlink()
    for old_shot in (CFG_ARTIFACTS_DIR / 'screenshots').glob('*.png'):
        old_shot.unlink()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        # Tall viewport: the task modal is taller than the default 720p window.
        browser_page = browser.new_page(
            viewport={'width': 1440, 'height': 1600},
            record_video_dir=str(videos_dir),
            record_video_size={'width': 1440, 'height': 1600})
        browser_page.on('dialog', lambda dialog: dialog.accept())
        browser_page.goto(f'{gui_server}/gui')
        browser_page.wait_for_load_state('networkidle')
        browser_page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
        yield browser_page
        video_path = browser_page.video.path() if browser_page.video else None
        browser.close()
        if video_path:
            print(f'\n[gui] Suite video: {video_path}')
            print(f"[gui] Screenshots: {CFG_ARTIFACTS_DIR / 'screenshots'}")


def _api_task(gui_server, task_id):
    resp = requests.get(f'{gui_server}/tasks', timeout=CFG_HTTP_TIMEOUT)
    tasks = resp.json().get('tasks', [])
    return next((t for t in tasks if t['id'] == task_id), None)


def _json_tasks():
    return json.loads(CFG_TASKS_JSON_PATH.read_text(encoding='utf-8'))


def _json_task(task_id):
    return next((t for t in _json_tasks() if t.get('id') == task_id), None)


def _api_create(gui_server, task_id, trigger_type, **extra):
    payload = {
        'id': task_id,
        'function': CFG_FUNCTION,
        'trigger_type': trigger_type,
        'args': [f'/tmp/{task_id}.txt', f'created by {task_id}'],
        'status': 'active',
        'state': 'active',
        'skip_next': [],
    }
    payload.update(extra)
    resp = requests.post(f'{gui_server}/tasks', json=payload, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 200, f'API task creation failed: {resp.status_code} {resp.text}'


def _list_row_ids(page):
    return page.locator('#listTableBody tr td:first-child').all_inner_texts()


def test_gui_loads_with_theme_filter(page):
    expect(page.locator('h1')).to_contain_text('Task Orchestrator')
    expect(page.locator('#themeFilter')).to_be_visible()
    expect(page.locator('#themeFilter option')).to_have_count(3)
    expect(page.locator('#themeFilter')).to_have_value('notheme')
    expect(page.locator('header button')).to_have_count(2)
    expect(page.locator('#themeBtn')).to_be_visible()


def test_list_shows_seeded_tasks(page):
    page.locator('#tabListBtn').click()
    page.locator('#themeFilter').select_option('all')
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))
    assert sorted(_list_row_ids(page)) == sorted(CFG_SEED_IDS)


def test_theme_filter_switching(page):
    page.locator('#tabListBtn').click()
    page.locator('#themeFilter').select_option('hide')
    expect(page.locator('#listTableBody tr')).to_have_count(2)
    # gui_legacy_hidden has hidden='yes' and no theme: the legacy fallback shows it under Hide.
    assert sorted(_list_row_ids(page)) == ['gui_hide_demo', 'gui_legacy_hidden']
    page.locator('#themeFilter').select_option('notheme')
    expect(page.locator('#listTableBody tr')).to_have_count(4)
    assert sorted(_list_row_ids(page)) == ['gui_complex_demo', 'gui_plain_demo', 'gui_theme1_demo', 'gui_theme2_demo']
    page.locator('#themeFilter').select_option('all')
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))


def test_calendar_theme_styles(page):
    page.locator('#tabCalBtn').click()
    # Daily crons render one card per visible day column: keep the locator strict-safe.
    hide_title = page.locator('div[title="gui_hide_demo"]').first
    expect(hide_title.locator('xpath=..')).to_have_css('opacity', '0.6')
    expect(hide_title).to_contain_text('🎨')
    plain_card = page.locator('div[title="gui_plain_demo"]').first.locator('xpath=..')
    expect(plain_card).to_have_css('border-left-color', 'rgb(86, 211, 100)')


def test_create_task_via_modal(page, gui_server):
    task_id = f'gui_ui_created_{str(uuid.uuid4())[:8]}'
    page.locator('#addTaskBtn').click()
    expect(page.locator('#taskModal')).to_be_visible()
    expect(page.locator('#modalTitle')).to_have_text('Add New Task')
    page.locator('#t_id').fill(task_id)
    page.locator('#t_desc').fill('Created via Playwright')
    page.locator('#t_trigger').select_option('date')
    page.locator('#t_date').fill((datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'))
    page.locator('#t_theme').select_option('hide')

    rows = page.locator('.subtask-row')
    expect(rows).to_have_count(1)
    rows.nth(0).locator('.subtask-func').fill(CFG_FUNCTION)
    args0 = rows.nth(0).locator('.subtask-arg-input')
    expect(args0).to_have_count(2)
    args0.nth(0).fill(f'/tmp/{task_id}_1.txt')
    args0.nth(1).fill('first from ui')

    page.locator('button:has-text("Add Subtask")').click()
    expect(rows).to_have_count(2)
    rows.nth(1).locator('.subtask-func').fill(CFG_FUNCTION)
    rows.nth(1).locator('.subtask-delay').fill('2')
    args1 = rows.nth(1).locator('.subtask-arg-input')
    args1.nth(0).fill(f'/tmp/{task_id}_2.txt')
    args1.nth(1).fill('second from ui')

    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')

    task = _api_task(gui_server, task_id)
    assert task is not None, 'Task created through the UI is missing from the API'
    assert task['theme'] == 'hide'
    assert len(task['subtasks']) == 2
    assert task['subtasks'][1]['delay_minutes'] == 2
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_edit_theme_roundtrip(page, gui_server):
    page.locator('#tabListBtn').click()
    edit_selector = "#listTableBody button[onclick=\"openModal('edit', 'gui_plain_demo')\"]"
    page.locator(edit_selector).click()
    expect(page.locator('#modalTitle')).to_have_text('Edit Task')
    expect(page.locator('#t_theme')).to_have_value('')
    expect(page.locator('#t_id')).to_be_disabled()

    page.locator('#t_theme').select_option('hide')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function('tasksData.find(t => t.id === "gui_plain_demo").theme === "hide"')
    assert _api_task(gui_server, 'gui_plain_demo')['theme'] == 'hide'

    # Restore the seed state through the same UI flow.
    page.locator(edit_selector).click()
    page.locator('#t_theme').select_option('')
    page.locator('#modalForm button[type="submit"]').click()
    page.wait_for_function('tasksData.find(t => t.id === "gui_plain_demo").theme === ""')
    assert _api_task(gui_server, 'gui_plain_demo')['theme'] == ''


def test_delete_task_via_ui(page, gui_server):
    task_id = f'gui_to_delete_{str(uuid.uuid4())[:8]}'
    payload = {
        'id': task_id,
        'function': CFG_FUNCTION,
        'trigger_type': 'date',
        'run_date': (datetime.now() + timedelta(days=3)).isoformat(),
        'args': [f'/tmp/{task_id}.txt', 'to be deleted'],
        'status': 'active',
        'state': 'active',
        'skip_next': [],
    }
    resp = requests.post(f'{gui_server}/tasks', json=payload, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 200, 'Seed task creation failed'

    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#tabListBtn').click()
    page.locator(f"#listTableBody button[onclick=\"deleteTask('{task_id}')\"]").click()  # confirm dialog auto-accepted
    page.wait_for_function(f'!tasksData.some(t => t.id === "{task_id}")')
    page.locator('#themeFilter').select_option('all')
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))
    assert _api_task(gui_server, task_id) is None


def test_pause_resume_via_ui(page, gui_server):
    page.locator('#tabListBtn').click()
    pause_selector = '#listTableBody tr:has-text("gui_theme2_demo") td:last-child button >> nth=0'
    page.locator(pause_selector).click()
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme2_demo").status === "pause"')
    assert _api_task(gui_server, 'gui_theme2_demo')['status'] == 'pause'
    assert _json_task('gui_theme2_demo')['status'] == 'pause'

    page.locator(pause_selector).click()  # icon flipped to resume
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme2_demo").status === "active"')
    assert _api_task(gui_server, 'gui_theme2_demo')['status'] == 'active'
    assert _json_task('gui_theme2_demo')['status'] == 'active'


def test_create_oneshot_task_via_modal_json(page, gui_server):
    # One-shot creation through the modal, verified in tasks.json without executing anything.
    task_id = f'gui_oneshot_{str(uuid.uuid4())[:8]}'
    target_date = (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%d')
    page.locator('#addTaskBtn').click()
    expect(page.locator('#t_trigger')).to_have_value('cron')
    page.locator('#t_id').fill(task_id)
    page.locator('#t_desc').fill('One-shot via Playwright')
    page.locator('#t_trigger').select_option('date')
    expect(page.locator('#cronFields')).to_be_hidden()
    expect(page.locator('#dateFields')).to_be_visible()
    page.locator('#t_date').fill(f'{target_date}T10:30')
    rows = page.locator('.subtask-row')
    rows.nth(0).locator('.subtask-func').fill(CFG_FUNCTION)
    args0 = rows.nth(0).locator('.subtask-arg-input')
    args0.nth(0).fill(f'/tmp/{task_id}.txt')
    args0.nth(1).fill('oneshot from ui')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')

    task = _json_task(task_id)
    assert task is not None, 'One-shot created through the UI is missing from tasks.json'
    assert task['trigger_type'] == 'date'
    assert task['run_date'] == f'{target_date}T10:30:00'
    assert task['cron'] is None
    assert task['function'] == CFG_FUNCTION
    assert task['subtasks'][0]['args'] == [f'/tmp/{task_id}.txt', 'oneshot from ui']
    assert task['status'] == 'active'
    assert task['theme'] == ''
    next_exec = requests.get(f'{gui_server}/tasks/{task_id}/next-execution', timeout=CFG_HTTP_TIMEOUT).json()
    assert next_exec['success'] and next_exec['next_execution'].startswith(f'{target_date}T10:30')
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_create_cron_task_via_modal_json(page, gui_server):
    # Cron creation through the modal, verified in tasks.json and next-execution.
    task_id = f'gui_cron_{str(uuid.uuid4())[:8]}'
    page.locator('#addTaskBtn').click()
    expect(page.locator('#cronFields')).to_be_visible()
    expect(page.locator('#dateFields')).to_be_hidden()
    page.locator('#t_id').fill(task_id)
    page.locator('#t_desc').fill('Cron via Playwright')
    page.locator('#c_min').fill('17')
    page.locator('#c_hour').fill('4')
    page.locator('#c_dow').fill('*')
    rows = page.locator('.subtask-row')
    rows.nth(0).locator('.subtask-func').fill(CFG_FUNCTION)
    args0 = rows.nth(0).locator('.subtask-arg-input')
    args0.nth(0).fill(f'/tmp/{task_id}.txt')
    args0.nth(1).fill('cron from ui')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')

    task = _json_task(task_id)
    assert task is not None, 'Cron task created through the UI is missing from tasks.json'
    assert task['trigger_type'] == 'cron'
    assert task['cron'] == {'minute': '17', 'hour': '4', 'day': '*', 'month': '*', 'day_of_week': '*'}
    assert task['run_date'] is None
    assert task['status'] == 'active'
    next_exec = requests.get(f'{gui_server}/tasks/{task_id}/next-execution', timeout=CFG_HTTP_TIMEOUT).json()
    assert next_exec['success'] and 'T04:17' in next_exec['next_execution']
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_skip_cron_occurrence_via_calendar(page, gui_server):
    # Calendar skip button toggles skip_next; the API round-trip covers another number.
    task_id = f'gui_skip_{str(uuid.uuid4())[:8]}'
    _api_create(gui_server, task_id, 'cron',
                cron={'minute': '30', 'hour': '7', 'day': '*', 'month': '*', 'day_of_week': '*'})
    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#tabCalBtn').click()
    skip_btn = page.locator(f"button[onclick=\"skipTask('{task_id}', 0)\"]")
    expect(skip_btn).to_be_visible()
    skip_btn.click()
    page.wait_for_function(f'tasksData.find(t => t.id === "{task_id}").skip_next.includes(0)')
    assert _json_task(task_id)['skip_next'] == [0]
    badge = page.locator(f'div[title="{task_id}"]').first.locator('xpath=preceding-sibling::div[1]')
    expect(badge).to_contain_text('Skipped')

    skip_btn.click()  # toggle: removes 0 from skip_next
    page.wait_for_function(f'!tasksData.find(t => t.id === "{task_id}").skip_next.includes(0)')
    assert _json_task(task_id)['skip_next'] == []

    requests.post(f'{gui_server}/tasks/{task_id}/skip/2', timeout=CFG_HTTP_TIMEOUT)
    assert _json_task(task_id)['skip_next'] == [2]
    requests.delete(f'{gui_server}/tasks/{task_id}/skip/2', timeout=CFG_HTTP_TIMEOUT)
    assert _json_task(task_id)['skip_next'] == []
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_cron_temporary_reschedule_via_modal(page, gui_server):
    # Temporary cron change: "Temporary" checkbox + end date route to /reschedule; Reset restores.
    task_id = f'gui_resched_{str(uuid.uuid4())[:8]}'
    _api_create(gui_server, task_id, 'cron',
                cron={'minute': '10', 'hour': '5', 'day': '*', 'month': '*', 'day_of_week': '*'})
    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#tabListBtn').click()
    edit_selector = f"#listTableBody button[onclick=\"openModal('edit', '{task_id}')\"]"
    page.locator(edit_selector).click()
    expect(page.locator('#modalTitle')).to_have_text('Edit Task')
    expect(page.locator('#tempTaskContainer')).to_be_visible()
    expect(page.locator('#t_temp')).not_to_be_checked()
    expect(page.locator('#endDateContainer')).to_be_hidden()
    expect(page.locator('#resetRescheduleBtn')).to_be_hidden()
    expect(page.locator('#c_min')).to_have_value('10')

    now = datetime.now()
    end_input = (now + timedelta(days=2)).strftime('%Y-%m-%d')
    expected_end = (now + timedelta(days=3)).strftime('%Y-%m-%d') + 'T00:00:00'
    page.locator('#t_temp').check()
    expect(page.locator('#endDateContainer')).to_be_visible()
    page.locator('#end_date').fill(end_input)
    page.locator('#c_min').fill('20')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.find(t => t.id === "{task_id}").state === "rescheduled"')

    task = _json_task(task_id)
    assert task['state'] == 'rescheduled'
    assert task['cron'] == {'minute': '20', 'hour': '5', 'day_of_week': '*'}
    assert task['cron_original'] == {'minute': '10', 'hour': '5', 'day': '*', 'month': '*', 'day_of_week': '*'}
    assert task['end_date'] == expected_end

    # Reopening shows the Reset button and the locked temporary state; Reset restores the original cron.
    page.locator(edit_selector).click()
    expect(page.locator('#resetRescheduleBtn')).to_be_visible()
    expect(page.locator('#t_temp')).to_be_checked()
    expect(page.locator('#t_temp')).to_be_disabled()
    expect(page.locator('#end_date')).to_have_value((now + timedelta(days=3)).strftime('%Y-%m-%d'))
    page.locator('#resetRescheduleBtn').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.find(t => t.id === "{task_id}").state === "active"')

    task = _json_task(task_id)
    assert task['cron'] == {'minute': '10', 'hour': '5', 'day': '*', 'month': '*', 'day_of_week': '*'}
    assert task['cron_original'] == {}
    assert task['state'] == 'active'
    assert 'end_date' not in task
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_cron_permanent_edit_via_modal(page, gui_server):
    # Permanent cron edit through the modal (PUT), without the temporary checkbox.
    task_id = f'gui_perm_{str(uuid.uuid4())[:8]}'
    _api_create(gui_server, task_id, 'cron',
                cron={'minute': '11', 'hour': '6', 'day': '*', 'month': '*', 'day_of_week': '*'})
    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#tabListBtn').click()
    edit_selector = f"#listTableBody button[onclick=\"openModal('edit', '{task_id}')\"]"
    page.locator(edit_selector).click()
    expect(page.locator('#c_min')).to_have_value('11')
    expect(page.locator('#c_hour')).to_have_value('6')
    expect(page.locator('#c_dow')).to_have_value('*')
    expect(page.locator('#t_temp')).to_be_visible()
    expect(page.locator('#t_temp')).not_to_be_checked()

    page.locator('#c_min').fill('45')
    page.locator('#c_dow').fill('mon')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.find(t => t.id === "{task_id}").cron.minute === "45"')

    task = _json_task(task_id)
    assert task['cron'] == {'minute': '45', 'hour': '6', 'day': '*', 'month': '*', 'day_of_week': 'mon'}
    assert task['trigger_type'] == 'cron'
    assert task['state'] == 'active'
    assert task.get('end_date') is None
    assert 'cron_original' not in task
    assert task['subtasks'][0]['function'] == CFG_FUNCTION
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_oneshot_run_date_change_via_modal(page, gui_server):
    # Change the execution date of a one-shot through the edit modal (PUT).
    task_id = f'gui_oneshot_edit_{str(uuid.uuid4())[:8]}'
    now = datetime.now()
    old_date = (now + timedelta(days=3)).strftime('%Y-%m-%d') + 'T09:00:00'
    new_date = (now + timedelta(days=5)).strftime('%Y-%m-%d') + 'T18:30'
    _api_create(gui_server, task_id, 'date', run_date=old_date)
    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#tabListBtn').click()
    edit_selector = f"#listTableBody button[onclick=\"openModal('edit', '{task_id}')\"]"
    page.locator(edit_selector).click()
    expect(page.locator('#t_trigger')).to_have_value('date')
    expect(page.locator('#t_trigger')).to_be_disabled()
    expect(page.locator('#tempTaskContainer')).to_be_hidden()
    expect(page.locator('#t_date')).to_have_value(old_date[:16])

    page.locator('#t_date').fill(new_date)
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.find(t => t.id === "{task_id}").run_date.startsWith("{new_date[:10]}")')

    task = _json_task(task_id)
    assert task['run_date'] == new_date[:10] + 'T18:30:00'
    assert task['trigger_type'] == 'date'
    assert task['cron'] is None
    assert task['subtasks'][0]['args'] == [f'/tmp/{task_id}.txt', f'created by {task_id}']
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_oneshot_cleanup_after_execution(page, gui_server):
    # A one-shot must disappear from tasks.json on its own right after execution — no manual delete.
    task_id = f'gui_cleanup_{str(uuid.uuid4())[:8]}'
    filepath = f'/tmp/{task_id}.txt'
    run_date = (datetime.now() + timedelta(seconds=CFG_ONESHOT_LEAD_SECONDS)).replace(microsecond=0).isoformat()
    _api_create(gui_server, task_id, 'date', run_date=run_date)
    assert _json_task(task_id) is not None, 'One-shot missing from tasks.json right after creation'

    page.reload()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')

    deadline = time.time() + CFG_CLEANUP_TIMEOUT
    cleaned = False
    while time.time() < deadline:
        if _json_task(task_id) is None:
            cleaned = True
            break
        time.sleep(CFG_CLEANUP_POLL_SECONDS)
    assert cleaned, f'One-shot {task_id} stayed in tasks.json after execution (no self-cleanup)'
    assert _api_task(gui_server, task_id) is None
    assert Path(filepath).exists(), 'One-shot did not run before cleanup: side-effect file missing'
    remaining = sorted(t['id'] for t in _json_tasks())
    assert remaining == sorted(CFG_SEED_IDS), f'Unexpected tasks.json content after cleanup: {remaining}'


def test_modal_save_reachable_on_short_screen(page, gui_server):
    # On a 720p screen the modal pins its header and its Save/Cancel footer:
    # only #modalFormBody scrolls, so both buttons stay visible and clickable
    # without scrolling even when the form overflows (many subtask rows).
    task_id = f'gui_short_{str(uuid.uuid4())[:8]}'
    page.set_viewport_size({'width': 1280, 'height': 720})
    try:
        page.locator('#addTaskBtn').click()
        expect(page.locator('#taskModal')).to_be_visible()
        page.locator('#t_id').fill(task_id)
        page.locator('#t_trigger').select_option('date')
        page.locator('#t_date').fill((datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'))
        rows = page.locator('.subtask-row')
        expect(rows).to_have_count(1)
        rows.nth(0).locator('.subtask-func').fill(CFG_FUNCTION)
        args_r0 = rows.nth(0).locator('.subtask-arg-input')
        args_r0.nth(0).fill(f'/tmp/{task_id}_a.txt')
        args_r0.nth(1).fill('short screen a')
        # Overflow the form body: rows left with an empty function are ignored by
        # validateModalForm()/collectSubtasks(), they only push the layout down.
        for _ in range(4):
            page.locator('button:has-text("Add Subtask")').click()
        expect(rows).to_have_count(5)
        body = page.locator('#modalFormBody')
        assert body.evaluate('el => el.scrollHeight > el.clientHeight'), \
            'form body should overflow on a 720p viewport'
        # Save and Cancel sit inside the viewport without any scrolling.
        for label, selector in (('Save', '#modalForm button[type="submit"]'),
                                ('Cancel', '#modalForm button:has-text("Cancel")')):
            box = page.locator(selector).bounding_box()
            assert box is not None, f'{label} button has no bounding box'
            assert 0 <= box['y'] and box['y'] + box['height'] <= 720, \
                f'{label} button outside the 720p viewport: {box}'
        # Scrolling the body leaves the pinned footer exactly where it was.
        save_selector = '#modalForm button[type="submit"]'
        box_before = page.locator(save_selector).bounding_box()
        body.evaluate('el => el.scrollTop = el.scrollHeight')
        assert body.evaluate('el => el.scrollTop') > 0, 'form body did not scroll'
        box_after = page.locator(save_selector).bounding_box()
        assert abs(box_after['y'] - box_before['y']) < 1, \
            f'footer moved while scrolling the body: {box_before} -> {box_after}'
        expect(page.locator('#modalTitle')).to_be_visible()  # header stays pinned too
        # Save is clickable as-is and creates the task.
        page.locator(save_selector).click()
        expect(page.locator('#taskModal')).to_be_hidden()
        page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')
        assert _api_task(gui_server, task_id) is not None
        requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)
    finally:
        page.set_viewport_size({'width': 1440, 'height': 1600})


def test_save_blocked_when_required_arg_empty(page, gui_server):
    # The red * on required args is enforced: an empty arg blocks the save,
    # turns the field red with an inline message, and clearing it unblocks once filled.
    task_id = f'gui_req_{str(uuid.uuid4())[:8]}'
    page.locator('#addTaskBtn').click()
    page.locator('#t_id').fill(task_id)
    page.locator('#t_trigger').select_option('date')
    page.locator('#t_date').fill((datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'))
    func_input = page.locator('.subtask-row').nth(0).locator('.subtask-func')
    func_input.fill(CFG_FUNCTION)
    args0 = page.locator('.subtask-row').nth(0).locator('.subtask-arg-input')
    expect(args0).to_have_count(2)

    # Leave both required args empty: Save must not close the modal nor create the task.
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_visible()
    assert _api_task(gui_server, task_id) is None
    expect(args0.nth(0)).to_have_class(re.compile('border-red-500'))
    expect(args0.nth(1)).to_have_class(re.compile('border-red-500'))
    errors = page.locator('.subtask-row').nth(0).locator('.field-error')
    expect(errors).to_have_count(2)
    expect(errors.first).to_contain_text('Required field')

    # Optional kwargs are never required: ask_coffee-style kwarg fields stay unmarked.
    # Filling only the first arg still blocks; filling both lets the save go through.
    args0.nth(0).fill(f'/tmp/{task_id}.txt')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_visible()
    expect(args0.nth(0)).not_to_have_class(re.compile('border-red-500'))
    expect(args0.nth(1)).to_have_class(re.compile('border-red-500'))

    args0.nth(1).fill('required arg test')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')
    assert _api_task(gui_server, task_id) is not None
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_subtask_reorder_via_drag(page):
    # The ⠿ handle reorders subtask rows live (HTML5 DnD); collectSubtasks() then
    # saves the new DOM order and delays travel with their row (user updates them).
    page.locator('#addTaskBtn').click()
    page.locator('button:has-text("Add Subtask")').click()
    page.locator('button:has-text("Add Subtask")').click()
    rows = page.locator('.subtask-row')
    expect(rows).to_have_count(3)
    for idx, delay in enumerate(['1', '2', '3']):
        rows.nth(idx).locator('.subtask-delay').fill(delay)

    # Deterministic drag: pick row 0 by its handle, dragover the bottom half of row 2.
    page.evaluate("""() => {
        const rows = [...document.querySelectorAll('.subtask-row')];
        const handle = rows[0].querySelector('.subtask-drag-handle');
        const dt = new DataTransfer();
        handle.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }));
        const target = rows[2];
        const rect = target.getBoundingClientRect();
        target.dispatchEvent(new DragEvent('dragover', { bubbles: true, dataTransfer: dt, clientY: rect.bottom - 5 }));
        handle.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
    }""")

    delays = page.evaluate("[...document.querySelectorAll('.subtask-row .subtask-delay')].map(i => i.value)")
    assert delays == ['2', '3', '1'], f'Drag reorder failed, delays in DOM order: {delays}'
    # The moved row keeps its id/handle wiring: removing it still works.
    page.locator('.subtask-row').last.locator('button:has-text("Remove")').click()
    expect(page.locator('.subtask-row')).to_have_count(2)
    page.locator('#modalForm button:has-text("Cancel")').click()
    expect(page.locator('#taskModal')).to_be_hidden()


def test_add_and_delete_user_theme_via_manager(page, gui_server):
    # Theme manager modal: create a user theme, color a task card with it, then delete it and check the fallback.
    task_id = f'gui_themed_{str(uuid.uuid4())[:8]}'
    page.locator('#themeBtn').click()
    expect(page.locator('#themeModal')).to_be_visible()
    expect(page.locator('#themeList > div')).to_have_count(2)  # Default + Hide built-ins
    page.locator('#newThemeLabel').fill('Playwright Theme')
    page.locator('#newThemeColor').fill('#ff0000')
    page.locator('#themeModal button:has-text("Add")').click()
    expect(page.locator('#themeList > div')).to_have_count(3)
    expect(page.locator('#themeModal button:has-text("Delete")')).to_have_count(1)
    expect(page.locator('#themeFilter option')).to_have_count(4)

    _api_create(gui_server, task_id, 'cron', theme='playwright_theme',
                cron={'minute': '30', 'hour': '8', 'day': '*', 'month': '*', 'day_of_week': '*'})
    page.reload()
    page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
    page.locator('#themeFilter').select_option('all')
    card = page.locator(f'div[title="{task_id}"]').first.locator('xpath=..')
    expect(card).to_have_css('border-left-color', 'rgb(255, 0, 0)')

    page.locator('#themeBtn').click()
    page.locator('#themeModal button:has-text("Delete")').click()  # confirm dialog auto-accepted
    expect(page.locator('#themeList > div')).to_have_count(2)
    expect(page.locator('#themeFilter option')).to_have_count(3)
    assert _json_task(task_id)['theme'] == ''
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)
    page.locator('#themeModal button').first.click()  # close the manager for the next test


def test_themes_api_validation(gui_server):
    # /themes contract: label/color validation, built-in protection, unknown theme 404.
    resp = requests.post(f'{gui_server}/themes', json={'label': '  ', 'color': '#00ff00'}, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 400
    resp = requests.post(f'{gui_server}/themes', json={'label': 'Bad Color', 'color': 'green'}, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 400
    resp = requests.post(f'{gui_server}/themes', json={'label': 'Dup Theme', 'color': '#123456'}, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 200
    resp = requests.post(f'{gui_server}/themes', json={'label': 'Dup Theme', 'color': '#654321'}, timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 400
    resp = requests.delete(f'{gui_server}/themes/hide', timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 400
    resp = requests.delete(f'{gui_server}/themes/theme1', timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 404  # removed built-ins are unknown now
    resp = requests.delete(f'{gui_server}/themes/does_not_exist', timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 404
    resp = requests.delete(f'{gui_server}/themes/dup_theme', timeout=CFG_HTTP_TIMEOUT)
    assert resp.status_code == 200
    assert resp.json()['sanitized_tasks'] == 0


def test_utils_methods_discovered(page, gui_server):
    # Utils static methods are indexed with signatures and selectable in the task modal.
    resp = requests.get(f'{gui_server}/functions', timeout=CFG_HTTP_TIMEOUT)
    functions = resp.json().get('functions', {})
    entry = functions.get('conf_manager.Utils.send_discord_notification')
    assert entry is not None, 'Utils method missing from the function index'
    assert entry['is_mcp_server'] is False
    assert entry['class_name'] == 'Utils'
    # Positional params with a default value are optional: only 'message' is required.
    assert [a['name'] for a in entry['args']] == ['message']
    assert [a['name'] for a in entry['kwargs']] == ['channel', 'files']
    # setMultiroomVolume(volume, location=None): location must not be a required arg.
    volume_entry = functions.get('conf_manager.Utils.setMultiroomVolume')
    assert volume_entry is not None
    assert [a['name'] for a in volume_entry['args']] == ['volume']
    assert [a['name'] for a in volume_entry['kwargs']] == ['location']
    assert 'conf_manager.wrapper' not in functions  # nested decorator internals stay out

    page.locator('#addTaskBtn').click()
    func_input = page.locator('.subtask-row').nth(0).locator('.subtask-func')
    func_list = page.locator('.subtask-row').nth(0).locator('.subtask-func-list')
    func_input.fill('multi')
    expect(func_list).to_be_visible()
    expect(func_list).to_contain_text('send_command_multiroom')
    expect(func_list).not_to_contain_text('write_file_task')
    func_input.fill('conf_manager.Utils.send_discord_notification')
    args0 = page.locator('.subtask-row').nth(0).locator('.subtask-arg-input')
    expect(args0).to_have_count(1)  # only 'message' is required
    kwargs0 = page.locator('.subtask-row').nth(0).locator('.subtask-kwarg-input')
    expect(kwargs0).to_have_count(2)  # channel/files have defaults: optional, no * enforcement
    page.locator('#modalForm button:has-text("Cancel")').click()
    expect(page.locator('#taskModal')).to_be_hidden()


def test_utils_method_execution(gui_server):
    # A one-shot on a Utils static method runs through the class-aware dispatch and self-cleans.
    task_id = f'gui_utils_{str(uuid.uuid4())[:8]}'
    run_date = (datetime.now() + timedelta(seconds=CFG_UTILS_LEAD_SECONDS)).replace(microsecond=0).isoformat()
    # get_server_ip takes no positional args: drop the write_file_task defaults from _api_create.
    _api_create(gui_server, task_id, 'date', run_date=run_date,
                function='conf_manager.Utils.get_server_ip', args=[])
    assert _json_task(task_id) is not None
    deadline = time.time() + CFG_CLEANUP_TIMEOUT
    cleaned = False
    while time.time() < deadline:
        if _json_task(task_id) is None:
            cleaned = True
            break
        time.sleep(CFG_CLEANUP_POLL_SECONDS)
    assert cleaned, f'Utils task {task_id} stayed in tasks.json after execution'


def test_func_filter_dropdown(page, gui_server):
    # The function field filters by substring; dropdown click and Enter select without submitting.
    page.locator('#addTaskBtn').click()
    func_input = page.locator('.subtask-row').nth(0).locator('.subtask-func')
    func_list = page.locator('.subtask-row').nth(0).locator('.subtask-func-list')

    func_input.fill('write_file')
    expect(func_list).to_be_visible()
    func_list.locator('.func-option', has_text='mcp_server.write_file_task').click()
    expect(func_input).to_have_value('mcp_server.write_file_task')
    args0 = page.locator('.subtask-row').nth(0).locator('.subtask-arg-input')
    expect(args0).to_have_count(2)

    func_input.fill('subtraction')
    func_input.press('Enter')
    expect(func_input).to_have_value('mcp_server.subtraction')
    expect(page.locator('#taskModal')).to_be_visible()  # Enter did not submit the form

    func_input.fill('write')
    expect(func_list).to_be_visible()
    page.locator('#modalTitle').click()
    expect(func_list).to_be_hidden()
    page.locator('#modalForm button:has-text("Cancel")').click()
    expect(page.locator('#taskModal')).to_be_hidden()
