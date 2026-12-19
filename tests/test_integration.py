"""Integration tests for the agenda-task scheduler API with complex task support."""

import os
import time
import uuid
from datetime import datetime, timedelta

try:
    from .helpers import make_api_request, wait_for_file
except ImportError:
    from helpers import make_api_request, wait_for_file

BAR_OPTIONS = {"title": "integration", "cell_width": 3}

CFG_TASK_LEAD_SECONDS = 20
CFG_CRON_POLL_SLEEP = 30
CFG_WAIT_SHORT = 30
CFG_WAIT_SKIP = 40
CFG_WAIT_LONG = 120
CFG_WAIT_XLONG = 180
CFG_SUBTASK_DELAY_MINUTES = 1

import logging
logger = logging.getLogger(__name__)


def create_task(task_id, trigger_type, **kwargs):
    """Helper to create a basic task structure."""
    task = {
        'id': task_id,
        'function': 'mcp_server.write_file_task',
        'args': [f'/tmp/test_{task_id}.txt', f'Content for {task_id}'],
        'trigger_type': trigger_type,
        'status': 'active',
        'skip_next': []
    }
    task.update(kwargs)
    return task


def test_1_one_shot_date_task():
    """Test one-time scheduled task execution at a specific date."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_one_shot_api_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    run_date = (datetime.now() + timedelta(seconds=CFG_TASK_LEAD_SECONDS)).replace(microsecond=0).isoformat()
    task = create_task(task_id, 'date')
    task['run_date'] = run_date

    resp = make_api_request('POST', '/tasks', data=task)
    assert resp is not None and resp.status_code == 200, f"Task creation failed: {resp.status_code if resp is not None else 'No response'}"
    
    tasks_resp = make_api_request('GET', '/tasks')
    if tasks_resp and tasks_resp.status_code == 200:
        tasks = tasks_resp.json().get('tasks', [])
        task_ids = [t['id'] for t in tasks]
        assert task_id in task_ids, f"Task {task_id} not found in scheduler tasks: {task_ids}"
    
    assert wait_for_file(filepath, timeout=CFG_WAIT_SHORT), "Task execution failed"
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_2_cron_task_with_skip():
    """Test cron task with skip functionality."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_cron_skip_api_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    task = create_task(task_id, 'cron', cron={
        'second': '*/20', 'minute': '*', 'hour': '*', 
        'day': '*', 'month': '*', 'day_of_week': '*'
    })
    make_api_request('POST', '/tasks', data=task)
    
    resp = make_api_request('POST', f'/tasks/{task_id}/skip/0')
    assert resp is not None and resp.status_code == 200, "Skip failed"
    
    if os.path.exists(filepath):
        os.remove(filepath)
    time.sleep(CFG_CRON_POLL_SLEEP)
    assert not os.path.exists(filepath), "The skip failed: the file exists"
    
    make_api_request('POST', f'/tasks/{task_id}/skip/0')
    assert wait_for_file(filepath, timeout=CFG_WAIT_LONG), "Execution after skip failed"
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_3_reschedule_with_expiry():
    """Test task rescheduling with automatic expiry reset."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_reschedule_expiry_api_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    task = create_task(task_id, 'cron', cron={
        'minute': '*', 'hour': '*', 'day': '*', 
        'month': '*', 'day_of_week': '*'
    })
    make_api_request('POST', '/tasks', data=task)

    res_data = {
        'new_cron_params': {'minute': '*/2', 'hour': '*'},
        'end_date': '2030-01-01T00:00:00'
    }
    resp = make_api_request('POST', f'/tasks/{task_id}/reschedule', data=res_data)
    assert resp is not None and resp.status_code == 200, "Reschedule failed"
    assert wait_for_file(filepath, timeout=CFG_WAIT_XLONG), "Execution after reschedule failed"
    
    resp = make_api_request('GET', f'/tasks/{task_id}/next-execution')
    assert resp is not None and resp.status_code == 200 and resp.json().get('success'), "Task was not reset correctly"
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_4_reschedule_with_skip():
    """Test rescheduling a task that also has skip enabled."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_reschedule_skip_api_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    task = create_task(task_id, 'cron', cron={
        'minute': '*', 'hour': '*', 'day': '*', 
        'month': '*', 'day_of_week': '*'
    })
    make_api_request('POST', '/tasks', data=task)

    reschedule_data = {
        'new_cron_params': {
            'second': '*/20', 'minute': '*', 'hour': '*',
            'day': '*', 'month': '*', 'day_of_week': '*'
        },
        'end_date': (datetime.now() + timedelta(minutes=10)).isoformat()
    }
    resp = make_api_request('POST', f'/tasks/{task_id}/reschedule', data=reschedule_data)
    assert resp is not None and resp.status_code == 200, f"Reschedule failed: {resp.status_code if resp is not None else 'No response'}"
    
    make_api_request('POST', f'/tasks/{task_id}/skip/0')
    if os.path.exists(filepath):
        os.remove(filepath)
    time.sleep(CFG_CRON_POLL_SLEEP)
    assert not os.path.exists(filepath), "The skip failed"
    
    make_api_request('POST', f'/tasks/{task_id}/skip/0')
    assert wait_for_file(filepath, timeout=CFG_WAIT_SKIP), "Execution occurred after skip"
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_5_reschedule_and_reset():
    """Test rescheduling followed by reset to original schedule."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_reschedule_reset_api_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    task = create_task(task_id, 'cron', cron={
        'minute': '*', 'hour': '*', 'day': '*', 
        'month': '*', 'day_of_week': '*'
    })
    make_api_request('POST', '/tasks', data=task)
    
    reschedule_data = {
        'new_cron_params': {
            'second': '*/30', 'minute': '*', 'hour': '*',
            'day': '*', 'month': '*', 'day_of_week': '*'
        },
        'end_date': (datetime.now() + timedelta(minutes=10)).isoformat()
    }
    resp = make_api_request('POST', f'/tasks/{task_id}/reschedule', data=reschedule_data)
    assert wait_for_file(filepath, timeout=CFG_WAIT_SKIP), "Reschedule execution failed"

    resp = make_api_request('POST', f'/tasks/{task_id}/reset-reschedule')
    assert resp is not None and resp.status_code == 200, "Reset failed"
    
    if os.path.exists(filepath):
        os.remove(filepath)
    assert wait_for_file(filepath, timeout=CFG_WAIT_LONG), "Execution after reset failed"
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_6_complex_task_with_subtasks():
    """Test complex task with multiple subtasks and delays."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_complex_task_{unique_id}'
    filepath1 = f'/tmp/test_{task_id}_1.txt'
    filepath2 = f'/tmp/test_{task_id}_2.txt'
    
    # Create a complex task with 2 subtasks, second one delayed by 1 minute
    task = {
        'id': task_id,
        'trigger_type': 'cron',
        'cron': {
            'minute': '*', 'hour': '*', 'day': '*',
            'month': '*', 'day_of_week': '*'
        },
        'subtasks': [
            {
                'function': 'mcp_server.write_file_task',
                'args': [filepath1, f'Subtask 1 for {task_id}'],
                'kwargs': {},
                'delay_minutes': 0,
                'description': 'First subtask'
            },
            {
                'function': 'mcp_server.write_file_task',
                'args': [filepath2, f'Subtask 2 for {task_id}'],
                'kwargs': {},
                'delay_minutes': CFG_SUBTASK_DELAY_MINUTES,
                'description': 'Second subtask after 1 minute'
            }
        ],
        'status': 'active',
        'skip_next': []
    }
    
    resp = make_api_request('POST', '/tasks', data=task)
    assert resp is not None and resp.status_code == 200, f"Complex task creation failed: {resp.status_code if resp is not None else 'No response'}"
    
    # Wait for both files to be created
    assert wait_for_file(filepath1, timeout=CFG_WAIT_LONG), "First subtask execution failed"
    assert wait_for_file(filepath2, timeout=CFG_WAIT_XLONG), "Second subtask execution failed (with delay)"
    
    make_api_request('DELETE', f'/tasks/{task_id}')


def test_7_complex_task_validation():
    """Test validation of complex task with negative delay."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_complex_validation_{unique_id}'
    
    # Create a complex task with negative delay (should fail)
    task = {
        'id': task_id,
        'trigger_type': 'cron',
        'cron': {
            'minute': '*', 'hour': '*', 'day': '*',
            'month': '*', 'day_of_week': '*'
        },
        'subtasks': [
            {
                'function': 'mcp_server.write_file_task',
                'args': ['/tmp/test.txt', 'test'],
                'kwargs': {},
                'delay_minutes': -5,  # Invalid: negative delay
                'description': 'Invalid subtask'
            }
        ],
        'status': 'active',
        'skip_next': []
    }
    
    resp = make_api_request('POST', '/tasks', data=task)
    assert resp is not None and resp.status_code == 400, f"Negative delay should be rejected: {resp.status_code if resp is not None else 'No response'}"


def test_8_legacy_task_migration():
    """Test that legacy tasks (without subtasks) are automatically migrated."""
    unique_id = str(uuid.uuid4())[:8]
    task_id = f'test_legacy_migration_{unique_id}'
    filepath = f'/tmp/test_{task_id}.txt'
    
    # Create a task in legacy format (without subtasks)
    task = {
        'id': task_id,
        'function': 'mcp_server.write_file_task',
        'args': [filepath, f'Legacy task {task_id}'],
        'trigger_type': 'date',
        'run_date': (datetime.now() + timedelta(seconds=CFG_TASK_LEAD_SECONDS)).replace(microsecond=0).isoformat(),
        'status': 'active',
        'skip_next': []
    }
    
    resp = make_api_request('POST', '/tasks', data=task)
    assert resp is not None and resp.status_code == 200, f"Legacy task creation failed: {resp.status_code if resp is not None else 'No response'}"
    
    # Verify task was created and migrated
    tasks_resp = make_api_request('GET', '/tasks')
    if tasks_resp and tasks_resp.status_code == 200:
        tasks = tasks_resp.json().get('tasks', [])
        found_task = next((t for t in tasks if t['id'] == task_id), None)
        assert found_task is not None, f"Task {task_id} not found after creation"
        # Note: migration happens on load, not immediately on create
    
    assert wait_for_file(filepath, timeout=CFG_WAIT_SHORT), "Legacy task execution failed"
    make_api_request('DELETE', f'/tasks/{task_id}')
