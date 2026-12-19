"""Standalone stdlib selftest: API reachability and read-only endpoint smoke checks."""

import json
import ssl
import sys
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from common.conf_manager import cfg
from common.testlib.progress_bar import ProgressBar

BAR_OPTIONS = {"title": "selftest", "cell_width": 3}

CFG_TIMEOUT_SECONDS = 5


def _base_url() -> str:
    key_pem = getattr(cfg.system, 'key_pem', '') or ''
    cert_pem = getattr(cfg.system, 'cert_pem', '') or ''
    use_tls = key_pem and cert_pem and Path(key_pem).exists() and Path(cert_pem).exists()
    scheme = 'https' if use_tls else 'http'
    return f'{scheme}://localhost:{cfg.common.agenda_task.port}'


def _get(path: str):
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(f'{_base_url()}{path}')
    with urllib.request.urlopen(request, timeout=CFG_TIMEOUT_SECONDS, context=context) as response:
        return response.status, json.loads(response.read().decode() or '{}')


def check_api_reachable():
    status, body = _get('/')
    assert status == 200, f'root returned {status}'
    return body.get('status', 'ok')


def check_tasks_list():
    status, body = _get('/tasks')
    assert status == 200 and 'tasks' in body, 'missing tasks key'
    return f"{len(body['tasks'])} task(s)"


def check_functions_index():
    status, body = _get('/functions')
    assert status == 200, f'/functions returned {status}'
    functions = body.get('functions', body)
    return f"{len(functions)} function(s)"


CHECKS = [
    ('api_reachable', check_api_reachable),
    ('tasks_list', check_tasks_list),
    ('functions_index', check_functions_index),
]


def main() -> int:
    total = len(CHECKS)
    bar = ProgressBar(total, options=BAR_OPTIONS)
    bar.start()
    failures = []
    for i, (name, fn) in enumerate(CHECKS):
        bar.begin(i, name)
        try:
            detail = fn()
            bar.record("ok")
            bar.say(f"[{i + 1}/{total}] PASS  {name}  {detail}")
        except Exception as e:
            bar.record("fail")
            failures.append(name)
            bar.say(f"[{i + 1}/{total}] FAIL  {name}  {e}")
    bar.stop()
    bar.redraw(end="\n")
    summary = f"{total - len(failures)}/{total} passed"
    if failures:
        summary += " - failed: " + ", ".join(failures)
    print(summary)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())