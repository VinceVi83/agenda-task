"""GUI tests: Playwright drives the test-mode agenda-task instance like a real user."""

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
    from .testmode_server import CFG_TEST_PORT, seed_tasks_json
except ImportError:
    from testmode_server import CFG_TEST_PORT, seed_tasks_json

BAR_OPTIONS = {"title": "gui", "cell_width": 3}

CFG_GUI_URL = f'http://127.0.0.1:{CFG_TEST_PORT}'
CFG_SERVER_SCRIPT = 'tests/testmode_server.py'
CFG_SERVER_LOG_PATH = '/tmp/agenda_gui_test_server.log'
CFG_SERVER_READY_RETRIES = 90
CFG_HTTP_TIMEOUT = 10
CFG_SEED_IDS = ['gui_theme1_demo', 'gui_theme2_demo', 'gui_hide_demo',
                'gui_legacy_hidden', 'gui_plain_demo', 'gui_complex_demo']
CFG_FUNCTION = 'mcp_server.write_file_task'
CFG_THEME1_BORDER = 'rgb(163, 113, 247)'
CFG_THEME2_BORDER = 'rgb(57, 197, 207)'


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
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        # Tall viewport: the task modal is taller than the default 720p window.
        browser_page = browser.new_page(viewport={'width': 1440, 'height': 1600})
        browser_page.on('dialog', lambda dialog: dialog.accept())
        browser_page.goto(f'{gui_server}/gui')
        browser_page.wait_for_load_state('networkidle')
        browser_page.wait_for_function('typeof tasksData !== "undefined" && tasksData.length > 0')
        yield browser_page
        browser.close()


def _api_task(gui_server, task_id):
    resp = requests.get(f'{gui_server}/tasks', timeout=CFG_HTTP_TIMEOUT)
    tasks = resp.json().get('tasks', [])
    return next((t for t in tasks if t['id'] == task_id), None)


def _list_row_ids(page):
    return page.locator('#listTableBody tr td:first-child').all_inner_texts()


def test_gui_loads_with_theme_filter(page):
    expect(page.locator('h1')).to_contain_text('Task Orchestrator')
    expect(page.locator('#themeFilter')).to_be_visible()
    expect(page.locator('#themeFilter option')).to_have_count(5)
    expect(page.locator('#themeFilter')).to_have_value('all')
    expect(page.locator('header button')).to_have_count(1)


def test_list_shows_seeded_tasks(page):
    page.locator('#tabListBtn').click()
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))
    assert sorted(_list_row_ids(page)) == sorted(CFG_SEED_IDS)


def test_theme_filter_switching(page):
    page.locator('#tabListBtn').click()
    page.locator('#themeFilter').select_option('hide')
    expect(page.locator('#listTableBody tr')).to_have_count(2)
    # gui_legacy_hidden has hidden='yes' and no theme: the legacy fallback shows it under Hide.
    assert sorted(_list_row_ids(page)) == ['gui_hide_demo', 'gui_legacy_hidden']
    page.locator('#themeFilter').select_option('theme1')
    assert sorted(_list_row_ids(page)) == ['gui_complex_demo', 'gui_theme1_demo']
    page.locator('#themeFilter').select_option('notheme')
    expect(page.locator('#listTableBody tr')).to_have_count(1)
    assert _list_row_ids(page) == ['gui_plain_demo']
    page.locator('#themeFilter').select_option('theme2')
    expect(page.locator('#listTableBody tr')).to_have_count(1)
    assert _list_row_ids(page) == ['gui_theme2_demo']
    page.locator('#themeFilter').select_option('all')
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))


def test_calendar_theme_styles(page):
    page.locator('#tabCalBtn').click()
    # Daily crons render one card per visible day column: keep the locator strict-safe.
    theme1_id = page.locator('div[title="gui_theme1_demo"]').first
    expect(theme1_id.locator('xpath=..')).to_have_css('border-left-color', CFG_THEME1_BORDER)
    expect(theme1_id).to_contain_text('🎨')
    expect(page.locator('div[title="gui_theme2_demo"]').first.locator('xpath=..')).to_have_css(
        'border-left-color', CFG_THEME2_BORDER)
    expect(page.locator('div[title="gui_hide_demo"]').first.locator('xpath=..')).to_have_css('opacity', '0.6')


def test_create_task_via_modal(page, gui_server):
    task_id = f'gui_ui_created_{str(uuid.uuid4())[:8]}'
    page.locator('header button').click()
    expect(page.locator('#taskModal')).to_be_visible()
    expect(page.locator('#modalTitle')).to_have_text('Add New Task')
    page.locator('#t_id').fill(task_id)
    page.locator('#t_desc').fill('Created via Playwright')
    page.locator('#t_trigger').select_option('date')
    page.locator('#t_date').fill((datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'))
    page.locator('#t_theme').select_option('theme2')

    rows = page.locator('.subtask-row')
    expect(rows).to_have_count(1)
    rows.nth(0).locator('.subtask-func').select_option(CFG_FUNCTION)
    args0 = rows.nth(0).locator('.subtask-arg-input')
    expect(args0).to_have_count(2)
    args0.nth(0).fill(f'/tmp/{task_id}_1.txt')
    args0.nth(1).fill('first from ui')

    page.locator('button:has-text("Add Subtask")').click()
    expect(rows).to_have_count(2)
    rows.nth(1).locator('.subtask-func').select_option(CFG_FUNCTION)
    rows.nth(1).locator('.subtask-delay').fill('2')
    args1 = rows.nth(1).locator('.subtask-arg-input')
    args1.nth(0).fill(f'/tmp/{task_id}_2.txt')
    args1.nth(1).fill('second from ui')

    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')

    task = _api_task(gui_server, task_id)
    assert task is not None, 'Task created through the UI is missing from the API'
    assert task['theme'] == 'theme2'
    assert len(task['subtasks']) == 2
    assert task['subtasks'][1]['delay_minutes'] == 2
    requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)


def test_edit_theme_roundtrip(page, gui_server):
    page.locator('#tabListBtn').click()
    edit_selector = "#listTableBody button[onclick=\"openModal('edit', 'gui_theme1_demo')\"]"
    page.locator(edit_selector).click()
    expect(page.locator('#modalTitle')).to_have_text('Edit Task')
    expect(page.locator('#t_theme')).to_have_value('theme1')
    expect(page.locator('#t_id')).to_be_disabled()

    page.locator('#t_theme').select_option('theme2')
    page.locator('#modalForm button[type="submit"]').click()
    expect(page.locator('#taskModal')).to_be_hidden()
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme1_demo").theme === "theme2"')
    assert _api_task(gui_server, 'gui_theme1_demo')['theme'] == 'theme2'

    # Restore the seed state through the same UI flow.
    page.locator(edit_selector).click()
    page.locator('#t_theme').select_option('theme1')
    page.locator('#modalForm button[type="submit"]').click()
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme1_demo").theme === "theme1"')
    assert _api_task(gui_server, 'gui_theme1_demo')['theme'] == 'theme1'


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
    expect(page.locator('#listTableBody tr')).to_have_count(len(CFG_SEED_IDS))
    assert _api_task(gui_server, task_id) is None


def test_pause_resume_via_ui(page, gui_server):
    page.locator('#tabListBtn').click()
    pause_selector = '#listTableBody tr:has-text("gui_theme2_demo") td:last-child button >> nth=0'
    page.locator(pause_selector).click()
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme2_demo").status === "pause"')
    assert _api_task(gui_server, 'gui_theme2_demo')['status'] == 'pause'

    page.locator(pause_selector).click()  # icon flipped to resume
    page.wait_for_function('tasksData.find(t => t.id === "gui_theme2_demo").status === "active"')
    assert _api_task(gui_server, 'gui_theme2_demo')['status'] == 'active'


def test_modal_save_reachable_on_short_screen(page, gui_server):
    # Regression: on a 720p screen the modal card must scroll internally so Save stays clickable.
    task_id = f'gui_short_{str(uuid.uuid4())[:8]}'
    page.set_viewport_size({'width': 1280, 'height': 720})
    try:
        page.locator('header button').click()
        expect(page.locator('#taskModal')).to_be_visible()
        page.locator('#t_id').fill(task_id)
        page.locator('#t_trigger').select_option('date')
        page.locator('#t_date').fill((datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M'))
        rows = page.locator('.subtask-row')
        rows.nth(0).locator('.subtask-func').select_option(CFG_FUNCTION)
        page.locator('button:has-text("Add Subtask")').click()
        expect(rows).to_have_count(2)
        rows.nth(1).locator('.subtask-func').select_option(CFG_FUNCTION)
        page.locator('#modalForm button[type="submit"]').click()  # times out before the fix
        expect(page.locator('#taskModal')).to_be_hidden()
        page.wait_for_function(f'tasksData.some(t => t.id === "{task_id}")')
        assert _api_task(gui_server, task_id) is not None
        requests.delete(f'{gui_server}/tasks/{task_id}', timeout=CFG_HTTP_TIMEOUT)
    finally:
        page.set_viewport_size({'width': 1440, 'height': 1600})