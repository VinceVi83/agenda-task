"""Shared test helpers: API client, server fixture and tasks.json backup/restore."""

import atexit
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import requests
import urllib3
from urllib3.exceptions import InsecureRequestWarning

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from common.conf_manager import cfg

urllib3.disable_warnings(InsecureRequestWarning)

import logging
logger = logging.getLogger(__name__)

CFG_SERVER_SCRIPT = 'fast_api.py'
CFG_SERVER_LOG_PATH = '/tmp/agenda_test_server.log'
CFG_SERVER_START_WAIT_SECONDS = 2
CFG_SERVER_READY_RETRIES = 30

TASKS_JSON = 'tasks.json'
PARENT_DIR = str(_ROOT)

_backup_file = None
_parent_tasks_json = None
_is_load_test = False
_interrupted = False


def _detect_api_scheme(port: int) -> str:
    """Return https when SSL material is configured, http otherwise."""
    key_pem = getattr(cfg.system, 'key_pem', '') or ''
    cert_pem = getattr(cfg.system, 'cert_pem', '') or ''
    if key_pem and cert_pem and os.path.exists(key_pem) and os.path.exists(cert_pem):
        return 'https'
    return 'http'


API_BASE_URL = f'{_detect_api_scheme(cfg.common.agenda_task.port)}://localhost:{cfg.common.agenda_task.port}'


def restore_tasks_json(backup_file=None, parent_tasks_json=None):
    global _backup_file, _parent_tasks_json, _is_load_test
    bfile = backup_file if backup_file is not None else _backup_file
    pjson = parent_tasks_json if parent_tasks_json is not None else _parent_tasks_json
    if bfile and os.path.exists(bfile):
        if _is_load_test:
            os.remove(bfile)
        else:
            if pjson and os.path.exists(pjson):
                os.remove(pjson)
            shutil.move(bfile, pjson)


def register_cleanup(backup_file, parent_tasks_json, is_load_test):
    global _backup_file, _parent_tasks_json, _is_load_test, _interrupted
    _backup_file = backup_file
    _parent_tasks_json = parent_tasks_json
    _is_load_test = is_load_test
    _interrupted = False
    atexit.register(restore_tasks_json)

    def monitor_interrupt():
        global _interrupted
        try:
            while True:
                time.sleep(0.1)
                if _interrupted:
                    restore_tasks_json()
                    os._exit(1)
        except KeyboardInterrupt:
            _interrupted = True

    monitor_thread = threading.Thread(target=monitor_interrupt, daemon=True)
    monitor_thread.start()

    def handle_signal(signum, frame):
        global _interrupted
        _interrupted = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)


@pytest.fixture(scope="session", autouse=True)
def fastapi_server(request):
    disable_server_fixture = request.config.getoption("--disable-server-fixture")
    if disable_server_fixture:
        yield
        return

    # A live agenda-task API on the configured port is reused as-is (README: bypass the fixture);
    # starting a second instance would die on bind.
    try:
        if requests.get(f'{API_BASE_URL}/', timeout=1, verify=False).status_code == 200:
            print(f'[helpers] Port {cfg.common.agenda_task.port} already serves: tests run against the live API')
            yield
            return
    except requests.RequestException:
        pass

    parent_tasks_json = os.path.join(PARENT_DIR, TASKS_JSON)
    backup_file = None
    if os.path.exists(parent_tasks_json):
        backup_file = parent_tasks_json + '.bak'
        shutil.copy(parent_tasks_json, backup_file)

    cmd = [sys.executable, CFG_SERVER_SCRIPT]
    server_log = open(CFG_SERVER_LOG_PATH, 'w')
    process = subprocess.Popen(cmd, cwd=PARENT_DIR, stdout=server_log, stderr=server_log, text=True)
    time.sleep(CFG_SERVER_START_WAIT_SECONDS)
    if process.poll() is not None:
        server_log.close()
        restore_tasks_json(backup_file, parent_tasks_json)
        process.kill()
        pytest.exit(f"Server process terminated unexpectedly; see {CFG_SERVER_LOG_PATH}")
    ready = False
    for _ in range(CFG_SERVER_READY_RETRIES):
        try:
            if requests.get(f'{API_BASE_URL}/', timeout=1, verify=False).status_code == 200:
                ready = True
                break
        except:
            time.sleep(1)
    if not ready:
        server_log.close()
        restore_tasks_json(backup_file, parent_tasks_json)
        process.kill()
        pytest.exit("The server did not start.")
    yield

    process.terminate()
    process.wait()
    server_log.close()
    register_cleanup(backup_file, parent_tasks_json, request.config.getoption("--load-test"))


def make_api_request(method, endpoint, data=None):
    url = f'{API_BASE_URL}{endpoint}'
    try:
        if method == 'POST': return requests.post(url, json=data, timeout=10, verify=False)
        if method == 'GET': return requests.get(url, timeout=10, verify=False)
        if method == 'PUT': return requests.put(url, json=data, timeout=10, verify=False)
        if method == 'DELETE': return requests.delete(url, timeout=10, verify=False)
    except Exception as e:
        logger.error(f"Error in make_api_request({method}, {endpoint}): {e}")
        return None


def wait_for_file(filepath, timeout=120):
    start = time.time()
    while time.time() - start < timeout:
        if os.path.exists(filepath): return True
        time.sleep(1)
    return False