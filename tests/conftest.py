"""Pytest wiring for the agenda-task suite: progress bar, per-test perf logs, warnings filter, server fixture, failure screenshots."""

import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest

try:
    from .helpers import fastapi_server  # noqa: F401  (session fixture re-export)
except ImportError:
    from helpers import fastapi_server  # noqa: F401

from common.testlib.pytest_helpers import conftest_hooks

globals().update(conftest_hooks(bar_env="PROGRESS_BAR"))

CFG_PERF_LOG_PATH = '/tmp/perf_{}.log'


def pytest_addoption(parser):
    parser.addoption("--load-test", action="store_true",
                     help="Run in load test mode (no backup/restore)")
    parser.addoption("--disable-server-fixture", action="store_true",
                     help="Skip fastapi_server fixture startup (use when server is already running)")


def pytest_configure(config):
    config.addinivalue_line(
        "filterwarnings",
        "ignore::urllib3.exceptions.InsecureRequestWarning",
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    start = time.perf_counter()
    yield
    duration = time.perf_counter() - start
    with open(CFG_PERF_LOG_PATH.format(item.name), "w") as f:
        f.write(f"{duration:.2f}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    # Failure-only visual feedback for the GUI suite: snapshot the Playwright page.
    outcome = yield
    report = outcome.get_result()
    if report.when == 'call' and report.failed:
        page = item.funcargs.get('page')
        if page is not None:
            try:
                from .test_gui import CFG_ARTIFACTS_DIR
            except ImportError:
                from test_gui import CFG_ARTIFACTS_DIR
            shots_dir = CFG_ARTIFACTS_DIR / 'screenshots'
            shots_dir.mkdir(parents=True, exist_ok=True)
            try:
                page.screenshot(path=str(shots_dir / f'{item.name}.png'), full_page=True)
            except Exception as exc:
                print(f'[gui] Failure screenshot failed for {item.name}: {exc}')