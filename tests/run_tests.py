"""Test runner for agenda-task integration tests with progress bar support."""

import argparse
import glob
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from common.conf_manager import cfg
from common.testlib.progress_bar import ProgressBar

BAR_OPTIONS = {"title": "agenda-task tests", "cell_width": 4}

CFG_TOTAL_TESTS = 8
CFG_TEST_FILE_GLOBS = ['/tmp/test_*.txt', '/tmp/perf_test_*.log']
CFG_PERF_LOG_GLOB = '/tmp/perf_test_*.log'
CFG_SERVER_START_WAIT = 5

import logging
logger = logging.getLogger(__name__)


def cleanup_test_files():
    files_to_remove = []
    for pattern in CFG_TEST_FILE_GLOBS:
        files_to_remove.extend(glob.glob(pattern))
    for filepath in files_to_remove:
        try:
            os.remove(filepath)
        except Exception as e:
            pass

def run_single_test(test_num, load_test, parallel_mode=False, bar=None):
    cmd = ['pytest', 'tests/test_integration.py', '-v', '-s']
    if load_test:
        cmd.append('--load-test')
    if parallel_mode:
        cmd.append('-o')
        cmd.append('addopts=--disable-server-fixture')

    if test_num:
        test_mapping = {
            1: 'tests/test_integration.py::test_1_one_shot_date_task',
            2: 'tests/test_integration.py::test_2_cron_task_with_skip',
            3: 'tests/test_integration.py::test_3_reschedule_with_expiry',
            4: 'tests/test_integration.py::test_4_reschedule_with_skip',
            5: 'tests/test_integration.py::test_5_reschedule_and_reset',
            6: 'tests/test_integration.py::test_6_complex_task_with_subtasks',
            7: 'tests/test_integration.py::test_7_complex_task_validation',
            8: 'tests/test_integration.py::test_8_legacy_task_migration'
        }
        if test_num in test_mapping:
            cmd[1] = test_mapping[test_num]
        else:
            logger.info(f"Invalid test number: {test_num}")
            return False
    python_cmd = [sys.executable, '-m', 'pytest'] + cmd[1:]
    env = os.environ.copy()
    env['PROGRESS_BAR'] = '0'  # Disable child progress bar
    
    if bar:
        bar.begin(test_num - 1, f"test_{test_num}")
    
    result = subprocess.run(python_cmd, cwd=_ROOT, env=env)
    
    if bar:
        bar.record("ok" if result.returncode == 0 else "fail")
        status = "PASS" if result.returncode == 0 else "FAIL"
        bar.say(f"[{test_num}/{CFG_TOTAL_TESTS}] {status}  test_{test_num}")
    
    return result.returncode == 0

def run_pytest_tests(test_num=None, load_test=False, parallel=False):
    if parallel and not test_num:
        logger.info("Starting FastAPI server for parallel tests...")
        server_process = start_fastapi_server()
        if server_process is None:
            return False
        
        bar = ProgressBar(CFG_TOTAL_TESTS, options=BAR_OPTIONS)
        bar.start()
        
        try:
            logger.info("Running all tests in parallel...")
            test_numbers = list(range(1, CFG_TOTAL_TESTS + 1))
            with ThreadPoolExecutor(max_workers=len(test_numbers)) as executor:
                futures = [executor.submit(run_single_test, num, load_test, True, bar) for num in test_numbers]
                
                results = [future.result() for future in futures]

            bar.stop()
            bar.redraw(end="\n")

            passed = sum(results)
            failed = len(results) - passed
            logger.info(f"\n{'='*60}")
            logger.info(f"Parallel Test Results: {passed} passed, {failed} failed")
            logger.info(f"{'='*60}")
            test_names = {
                1: 'ONE-SHOT DATE TASK',
                2: 'CRON TASK WITH SKIP',
                3: 'RESCHEDULE WITH EXPIRY',
                4: 'RESCHEDULE WITH SKIP',
                5: 'RESCHEDULE AND RESET',
                6: 'COMPLEX TASK WITH SUBTASKS',
                7: 'COMPLEX TASK VALIDATION',
                8: 'LEGACY TASK MIGRATION'
            }
            logger.info("\nIndividual Test Results:")
            for i, (test_num, result) in enumerate(zip(test_numbers, results), 1):
                status = f"✅ Test {test_num} PASSED" if result else f"❌ Test {test_num} FAILED"
                logger.info(f"  Test {i}: {test_names[test_num]} - {status}")
            logger.info(f"\n{'='*60}")
            log_files = sorted(glob.glob(CFG_PERF_LOG_GLOB))

            for log_file in log_files:
                test_name = os.path.basename(log_file).replace('perf_test_', '').replace('.log', '')
                try:
                    with open(log_file, 'r') as f:
                        duration = f.read().strip()
                        logger.info(f"{test_name:<40} | {duration:<12}")
                except Exception as e:
                    logger.info(f"{test_name:<40} | Error reading")
            logger.info("="*60 + "\n")
            return all(results)
        finally:
            stop_fastapi_server(server_process)
    else:
        bar = ProgressBar(1, options=BAR_OPTIONS) if test_num else None
        if bar:
            bar.start()
        
        result = run_single_test(test_num, load_test, False, bar)
        
        if bar:
            bar.stop()
            bar.redraw(end="\n")
        
        if test_num:
            logger.info(f"\n{'='*60}")
            if result:
                logger.info(f"Test {test_num} PASSED")
            else:
                logger.info(f"Test {test_num} FAILED")
            logger.info(f"{'='*60}")
        return result

def _api_base_url():
    import os as _os
    key_pem = getattr(cfg.system, 'key_pem', '') or ''
    cert_pem = getattr(cfg.system, 'cert_pem', '') or ''
    scheme = 'https' if key_pem and cert_pem and _os.path.exists(key_pem) and _os.path.exists(cert_pem) else 'http'
    return f'{scheme}://localhost:{cfg.common.agenda_task.port}'

def start_fastapi_server():
    try:
        try:
            response = requests.get(f'{_api_base_url()}/', timeout=1, verify=False)
            if response.status_code == 200:
                logger.info(f"⚠️  Found existing server on port {cfg.common.agenda_task.port}, attempting to kill it...")
                import psutil
                for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                    try:
                        if proc.info['cmdline'] and 'fast_api.py' in ' '.join(proc.info['cmdline']):
                            logger.info(f"Killing existing process {proc.info['pid']}")
                            proc.kill()
                            proc.wait(timeout=5)
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
                        pass
        except:
            pass

        cmd = [sys.executable, 'fast_api.py']
        cwd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        process = subprocess.Popen(
            cmd, 
            cwd=cwd, 
            stdout=subprocess.PIPE, 
            stderr=subprocess.PIPE, 
            text=True
        )

        time.sleep(CFG_SERVER_START_WAIT)
        if process.poll() is not None:
            error_output = process.stderr.read()
            logger.info(f"❌ Server failed to start. Error: {error_output}")
            return None
        try:
            response = requests.get(f'{_api_base_url()}/', timeout=2, verify=False)
            if response.status_code == 200:
                logger.info("✅ FastAPI server started successfully and responding")
                return process
            else:
                logger.info(f"❌ Server started but returned status {response.status_code}")
                process.terminate()
                return None
        except Exception as e:
            logger.info(f"❌ Server process running but not responding: {e}")
            process.terminate()
            return None
    except Exception as e:
        logger.info(f"❌ Failed to start server: {e}")
        return None

def stop_fastapi_server(process):
    try:
        process.terminate()
        process.wait(timeout=5)
        logger.info("✅ FastAPI server stopped")
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        logger.info("⚠️  FastAPI server killed (timeout)")

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run FastAPI scheduler tests')
    parser.add_argument('test_num', nargs='?', type=int, help='Test number to run (1-8)')
    parser.add_argument('--load-test', action='store_true', help='Run tests without cleaning up between them (for load testing)')
    parser.add_argument('-p', '--parallel', action='store_true', help='Run all tests in parallel (only works when no test_num is specified)')
    args = parser.parse_args()
    logger.info("Cleaning up test files before running tests...")
    cleanup_test_files()
    success = run_pytest_tests(args.test_num, args.load_test, args.parallel)
    if not args.load_test:
        logger.info("Cleaning up test files after running tests...")
        cleanup_test_files()
    if success:
        sys.exit(0)
    else:
        sys.exit(1)
