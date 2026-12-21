"""APScheduler integration: task persistence, cron/date triggers, complex-task chains and MCP/static dispatch."""

import asyncio
import ast
import copy
import importlib
import inspect
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import nest_asyncio
from apscheduler.events import EVENT_ALL
from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from mcp import ClientSession
from mcp.client.sse import sse_client

from common.conf_manager import cfg

logger = logging.getLogger(__name__)

BUILTIN_THEMES = {
    'hide': {'label': 'Hide', 'color': '#8b949e'},
}
HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


class MCPManager:
    def __init__(self):
        self.sessions = {}
        self.static_files = getattr(cfg.system, 'scripts', [])
        self.lock = asyncio.Lock()
        self.ready = asyncio.Event()
        self.function_docs_path = cfg.config_dir / "function_docs.json"
        self.tasks_json_path = cfg.config_dir / 'tasks.json'
        self.functions_cache = self._parse_static_files()
        self.mcp_known_servers = []
        for item in getattr(cfg.system, 'mcp_servers', []):
            if hasattr(item, '__dict__'):
                self.mcp_known_servers.extend(item.__dict__.keys())

    async def start(self):
        await self.initialize_all_functions()

    async def wait_until_ready(self):
        if not self._init_done.is_set():
            await self._init_done.wait()

    def is_mcp_function(self, function_full_name: str) -> bool:
        module_name = function_full_name.split('.')[0]
        return module_name in self.mcp_known_servers

    def _parse_static_files(self):
        all_funcs = {}
        ast_files = getattr(cfg.system, 'scripts', [])
        for filepath in ast_files:
            if not os.path.exists(filepath) or not filepath.endswith('.py'):
                continue
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    source_code = f.read()
                tree = ast.parse(source_code)
                module_name = os.path.splitext(os.path.basename(filepath))[0]
                module_dir = os.path.dirname(os.path.abspath(filepath))
                for top_node in tree.body:
                    scan_targets = []
                    if isinstance(top_node, ast.FunctionDef) and not top_node.name.startswith('_'):
                        scan_targets.append((top_node, None))
                    elif isinstance(top_node, ast.ClassDef):
                        # Utility classes only: public static methods are task-callable (e.g. Utils).
                        public_methods = [m for m in top_node.body
                                          if isinstance(m, ast.FunctionDef) and not m.name.startswith('_')]
                        static_only = bool(public_methods) and all(
                            any(isinstance(dec, ast.Name) and dec.id == 'staticmethod' for dec in m.decorator_list)
                            for m in public_methods)
                        if static_only:
                            scan_targets.extend((m, top_node.name) for m in public_methods)
                    for node, class_name in scan_targets:
                        if class_name:
                            full_name = f"{module_name}.{class_name}.{node.name}"
                        else:
                            full_name = f"{module_name}.{node.name}"
                        raw_doc = ast.get_docstring(node)
                        doc = inspect.cleandoc(raw_doc) if raw_doc else ""
                        main_desc = doc.strip()
                        args_section = ""
                        if doc and "Args:" in doc:
                            main_desc, args_section = doc.split("Args:", 1)
                            main_desc = main_desc.strip()

                        param_docs = {}
                        if args_section:
                            matches = re.findall(r"^\s*([a-zA-Z0-9_]+)\s*:\s*(.*?)(?=\n\s*[a-zA-Z0-9_]+\s*:|\Z)", args_section, re.MULTILINE | re.DOTALL)
                            for param_name, text_raw in matches:
                                text = " ".join(text_raw.split()).strip()
                                example_match = re.search(r"\(e\.g\.,\s*(.*?)\)", text)
                                if example_match:
                                    example_val = example_match.group(1).strip("'\" ")
                                    clean_desc = re.sub(r"\s*\(e\.g\.,\s*.*?\)", "", text).strip()
                                else:
                                    example_val = f"{param_name}_value"
                                    clean_desc = text
                                param_docs[param_name] = {"description": clean_desc, "example": example_val}

                        def build_param_list(ast_args):
                            p_list = []
                            for arg in ast_args:
                                if arg.arg == 'self':
                                    continue
                                meta = param_docs.get(arg.arg, {})
                                param_data = {
                                    'name': arg.arg,
                                    'example': meta.get('example', f"{arg.arg}_value")
                                }
                                if meta.get('description'):
                                    param_data['description'] = meta['description']
                                p_list.append(param_data)
                            return p_list

                        # Positional args with a default value (e.g. location=None) are
                        # optional: they move to kwargs, only truly required params stay in args.
                        positional_args = node.args.args
                        num_defaults = len(node.args.defaults)
                        split_at = len(positional_args) - num_defaults
                        required_positional = positional_args[:split_at]
                        optional_positional = positional_args[split_at:]

                        args_list = build_param_list(required_positional)
                        kwargs_list = build_param_list(optional_positional + list(node.args.kwonlyargs))

                        all_funcs[full_name] = {
                            'description': main_desc,
                            'args': args_list,
                            'kwargs': kwargs_list,
                            'module': module_name,
                            'module_name': module_name,
                            'module_path': module_dir,
                            'path': module_dir,
                            'function_name': node.name,
                            'class_name': class_name,
                            'is_mcp_server': False
                        }
            except Exception as e:
                logger.error(f"Can't scan python script {filepath}: {e}")

        self.functions = all_funcs
        return all_funcs

    async def _fetch_tools_from_server(self, identifier, config):
        try:
            url = f"http://{config.get('host', '127.0.0.1')}:{config.get('port', '8001')}/sse"
            ctx = sse_client(url)
            async with ctx as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools_result = await session.list_tools()
                    extracted = {}
                    for tool in tools_result.tools:
                        schema = getattr(tool, 'inputSchema', {})
                        if hasattr(schema, 'model_dump'):
                            schema_dict = schema.model_dump()
                        elif hasattr(schema, 'dict'):
                            schema_dict = schema.dict()
                        elif isinstance(schema, dict):
                            schema_dict = schema
                        else:
                            schema_dict = getattr(schema, '__dict__', {})

                        properties = schema_dict.get('properties', {})
                        required_fields = schema_dict.get('required', [])
                        args = []
                        kwargs = []
                        for param_name, prop_meta in properties.items():
                            param_desc = prop_meta.get('description', '')
                            example_match = re.search(r"\(e\.g\.,\s*(.*?)\)", param_desc)
                            if example_match:
                                example_val = example_match.group(1).strip("'\" ")
                                clean_desc = re.sub(r"\s*\(e\.g\.,\s*.*?\)", "", param_desc).strip()
                            else:
                                example_val = f"{param_name}_value"
                                clean_desc = param_desc

                            arg_info = {'name': param_name, 'example': example_val}
                            if clean_desc:
                                arg_info['description'] = clean_desc

                            if param_name in required_fields:
                                args.append(arg_info)
                            else:
                                kwargs.append(arg_info)
                        extracted[f"{identifier}.{tool.name}"] = {
                            'description': tool.description or "MCP Tool",
                            'args': args,
                            'kwargs': kwargs,
                            'module': identifier,
                            'is_mcp_server': True
                        }
                    return extracted
        except Exception as e:
            logger.error(f"Extraction MCP tools failed {identifier}: {e}")
            return {}

    async def initialize_all_functions(self):
        try:
            functions = self._parse_static_files()
            logger.info(f"Static functions load : {len(functions)}.")
            mcp_servers = getattr(cfg.system, 'mcp_servers', [])
            for server_entry in mcp_servers:
                server_dict = vars(server_entry) if hasattr(server_entry, '__dict__') else server_entry
                for identifier, config_obj in server_dict.items():
                    config = vars(config_obj) if hasattr(config_obj, '__dict__') else config_obj
                    host = config.get('host', '127.0.0.1')
                    port = config.get('port', '8001')
                    sse_url = f"http://{host}:{port}/sse"
                    logger.info(f"Scan SSE MCP : {identifier} sur {sse_url}")
                    tools = await self._fetch_tools_from_server(identifier, config)
                    if tools:
                        functions.update(tools)
                        logger.info(f"Add {len(tools)} tools from {identifier}")
                    else:
                        logger.warning(f"No tools found from {identifier} or server unreachable.")
            with self.function_docs_path.open("w", encoding="utf-8") as f:
                json.dump({'functions': functions}, f, indent=4, ensure_ascii=False)
            self.functions_cache = functions
            self.ready.set()
            logger.info(f"End initialize_all_functions : {len(functions)} functions recorded.")
        except Exception as e:
            logger.error(f"Crash in initialize_all_functions : {e}", exc_info=True)

    async def refresh_docs(self):
        def json_serial(obj):
            if isinstance(obj, set):
                return list(obj)
            raise TypeError(f"Error refresh_docs : {type(obj)}")

        async with self.lock:
            if self.function_docs_path.is_file():
                with self.function_docs_path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                    functions = data.get("functions", {})
            else:
                functions = self._parse_static_files()
            for ident, data in self.sessions.items():
                tools = await data["session"].list_tools()
                for tool in tools.tools:
                    schema = getattr(tool, 'inputSchema', None) or {}
                    props = schema.get('properties', {}) or {}
                    required = set(schema.get('required', []) or [])

                    args, kwargs = [], []
                    for pname, pinfo in props.items():
                        entry = {'name': pname}
                        if isinstance(pinfo, dict) and pinfo.get('description'):
                            entry['description'] = pinfo['description']
                        if pname in required:
                            args.append(entry)
                        else:
                            kwargs.append(entry)

                    functions[f"{ident}.{tool.name}"] = {
                        'description': tool.description,
                        'module': ident,
                        'is_mcp_server': True,
                        'args': args,
                        'kwargs': kwargs
                    }
            with self.function_docs_path.open("w", encoding="utf-8") as f:
                json.dump({"functions": functions}, f, indent=4, default=json_serial)
            self.functions_cache = functions

    async def ensure_connection(self, identifier):
        current_loop = asyncio.get_running_loop()
        if not hasattr(self, 'lock') or getattr(self.lock, '_loop', None) != current_loop:
            self.lock = asyncio.Lock()

        if identifier in self.sessions:
            try:
                await self.sessions[identifier]["session"].list_tools()
                return True
            except:
                self.sessions.pop(identifier, None)
        servers = getattr(cfg.system, 'mcp_servers', [])
        conf = next((vars(s)[identifier] for s in servers if identifier in vars(s)), None)
        if not conf: return False
        try:
            host = getattr(conf, 'host', '127.0.0.1')
            port = getattr(conf, 'port', '8001')
            url = f"http://{host}:{port}/sse"
            ctx = sse_client(url)
            read, write = await ctx.__aenter__()
            session = await ClientSession(read, write).__aenter__()
            await session.initialize()
            self.sessions[identifier] = {"session": session, "client_ctx": ctx, "config": conf}
            await self.refresh_docs() 
            return True
        except Exception as e:
            logger.error(f"Connection failed {identifier}: {e}")
            return False

    async def call_tool(self, tool_path, arguments):
        if not self.ready.is_set():
            logger.warning("MCPManager not ready, waiting...")
            await self.ready.wait()

        ident = tool_path.split('.')[0]
        tool_name = tool_path.split('.')[-1]
        is_connected = await self.ensure_connection(ident)
        if not is_connected:
            raise ConnectionError(f"MCP Server'{ident}' unreachable.")
        return await self.sessions[ident]["session"].call_tool(tool_name, arguments=arguments)

    def load_functions(self):
        functions = self.functions_cache.copy()
        try:
            with self.function_docs_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            functions.update(data.get("functions", {}))
        except FileNotFoundError:
            pass
        except (json.JSONDecodeError, OSError):
            pass
        return functions

def read_json(file_path: Path | str):
    file_path = Path(file_path)
    if not file_path.exists():
        logger.info(f"File {file_path} not found, creating with an empty array")
        return []
    try:
        with file_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        logger.info(f"File read : {file_path}")
        return data
    except json.JSONDecodeError as e:
        logger.error(f"Error : The file {file_path} is not a valid JSON. Error : {e}")
        return []


def save_json(file_path: Path | str, data):
    file_path = Path(file_path)
    try:
        with file_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        logger.info(f"Data saved in : {file_path}")
    except Exception as e:
        logger.error(f"Error during save : {e}")
        sys.exit(1)

class scheduler:
    """Scheduler Service Plugin
    
    Role: Manages task scheduling, execution, and removal using APScheduler integration.
    
    Methods:
        __init__(self) : Initialize the scheduler.
        _load_functions(self) : Load functions from function_docs.json.
        _check_task_exists(self, task_id) : Check if a task with the given ID already exists.
        _next_execution(self, task_id) : Get the next execution time of a task.
        _execute_task_wrapper(self, task) : Execute a task based on its status.
        _create_cron_trigger(self, cron_params) : Create a CronTrigger from cron parameters.
        _create_date_trigger(self, date_str) : Create a DateTrigger from date string.
        add_task(self, task) : Add a task to the scheduler.
        modify_task(self, task) : Modify an existing task.
        remove_task(self, task_id, save) : Remove a task from the scheduler.
        reschedule(self, task_id, new_cron_params, end_date) : Reschedule a task with new cron parameters and end date.
        reset_reschedule(self, task_id) : Reset a rescheduled task to its original cron parameters.
        _handle_reschedule(self, task) : Handle rescheduling logic for a task.
        add_skip(self, task_id, number) : Add a number to the skip_next list of a task.
        remove_skip(self, task_id, number) : Remove a number from the skip_next list of a task.
        _handle_skip_next(self, task) : Handle skip_next logic for a task.
        _migrate_task(self, task) : Normalize a task to the subtasks (complex task) format.
        _execute_complex_task(self, task) : Execute subtasks sequentially with cumulative delays.
        _run_single_task(self, entry) : Dispatch one function entry (static script or MCP).
        get_themes(self) : List built-in and user themes.
        add_theme(self, label, color) : Create a user theme and persist it.
        delete_theme(self, theme_id) : Delete a user theme and clear it from tasks.
        shutdown(self) : Shutdown the scheduler.
    """
    def __init__(self, mcp_manager):
        self.local_tz = datetime.now().astimezone().tzinfo
        self.scheduler = BackgroundScheduler()
        self.scheduler.start()
        self.loop = None
        self.tasks_json_path = cfg.config_dir / 'tasks.json'
        self.tasks = read_json(self.tasks_json_path)
        self.themes_json_path = cfg.config_dir / 'themes.json'
        self.themes = read_json(self.themes_json_path)
        if not isinstance(self.themes, list):
            self.themes = []
        self.functions = {}
        self.manager = mcp_manager
        if not self.manager.functions_cache:
            logger.info("Wainting end of self.functions_cache...")
            try:
                loop = asyncio.get_event_loop()
                loop.run_until_complete(self.manager.ready.wait())
            except Exception as e:
                logger.error(f"Error waiting self.functions_cache: {e}")

        self._load_functions()
        if not isinstance(self.tasks, list):
            self.tasks = []
        self._load_existing_tasks()
        self.config_file = 'config.json'
        self.days_to_show = self._load_config().get('days_to_show', 7)
        self._init_internal_jobs()

    def set_event_loop(self, loop):
        self.loop = loop

    def _handle_task_success(self, task: dict, result: Any):
        logger.info(f"Task {task.get('id')} executed: {result}")

    def _handle_task_failure(self, task: dict, error_msg: str):
        logger.error(f"Task {task.get('id')} failed: {error_msg}")

    def _init_internal_jobs(self):
        try:
            self.scheduler.add_job(
                self._decrement_all_skips,
                trigger=CronTrigger(hour=23, minute=59, timezone=self.local_tz),
                id='internal_daily_skip_decrement',
                replace_existing=True
            )
            logger.info("Internal skip decrement job initialized at 23:59")
        except Exception as e:
            logger.error(f"Error during internal skip decrement job initialization: {e}")

    def _load_config(self) -> dict:
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except:
                return {}
        return {}

    def save_config(self, days_to_show: int):
        self.days_to_show = days_to_show
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump({'days_to_show': days_to_show}, f, indent=4)
        except Exception as e:
            logger.error(f"Error during configuration save: {e}")

    def _load_functions(self):
        if not self.manager.functions_cache:
            try:
                loop = asyncio.get_event_loop()
                loop.run_until_complete(self.manager.wait_until_ready())
            except: pass
        self.functions = self.manager.load_functions()

    def _check_task_exists(self, task_id: str) -> bool:
        return self.scheduler.get_job(task_id) is not None

    def pause_task(self, task_id: str) -> bool:
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return False
            task = job.args[0] if job.args else {}
            task['status'] = 'pause'
            for t in self.tasks:
                if t.get('id') == task_id:
                    t['status'] = 'pause'
                    break
            job.modify(args=[task])
            save_json(self.tasks_json_path, self.tasks)
            logger.info(f"Task paused : {task_id}")
            return True
        except Exception as e:
            logger.error(f"Error during pause of task {task_id}: {e}")
            return False

    def resume_task(self, task_id: str) -> bool:
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return False
            task = job.args[0] if job.args else {}
            task['status'] = 'active'
            for t in self.tasks:
                if t.get('id') == task_id:
                    t['status'] = 'active'
                    break
            job.modify(args=[task])
            save_json(self.tasks_json_path, self.tasks)
            logger.info(f"Task resumed : {task_id}")
            return True
        except Exception as e:
            logger.error(f"Error during resume of task {task_id}: {e}")
            return False
      
    def reschedule(self, task_id: str, new_cron_params: Dict[str, str], end_date: str):
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return
            task = job.args[0] if job.args else {}
            if task.get('state') != 'rescheduled':
                original_cron_params = task.get('cron', {})
                task['cron_original'] = copy.deepcopy(original_cron_params)
                task['state'] = 'rescheduled'
            else:
                task['cron'] = {}

            task['cron'].clear()
            task['cron'].update(new_cron_params)
            task['end_date'] = end_date
            self.modify_task(task)
            logger.info(f"Task {task_id} rescheduled until {end_date}")
            self._check_and_reset_expired_reschedule(task_id, task)
        except Exception as e:
            logger.error(f"Error during reschedule of task {task_id}: {e}")

    def reset_reschedule(self, task_id: str):
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return

            task = job.args[0] if job.args else {}
            original_cron_params = task.get('cron_original', {})
            if not original_cron_params:
                logger.error(f"No original cron parameters found for task {task_id}")
                return

            task['cron'] = original_cron_params
            task['cron_original'] = {}
            task['state'] = 'active'
            task.pop('end_date', None)
            self.modify_task(task)
            logger.info(f"Task {task_id} reschedule reset")
        except Exception as e:
            logger.error(f"Error during reschedule reset of task {task_id}: {e}")

    def _next_execution(self, task_id: str) -> Optional[str]:
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return None
            next_run_time = job.next_run_time
            if next_run_time:
                return next_run_time.isoformat()
            return None
        except Exception as e:
            logger.error(f"Error during retrieval of next execution for task {task_id}: {e}")
            return None

    def _handle_reschedule(self, task: Dict[str, Any]):
        end_date_str = task.get('end_date', "")
        if not end_date_str:
            return
        try:
            end_date = datetime.fromisoformat(end_date_str)
            next_execution = self._next_execution(task.get('id'))
            if next_execution:
                next_execution_date = datetime.fromisoformat(next_execution)
                if next_execution_date >= end_date:
                    self.reset_reschedule(task.get('id'))
        except ValueError as e:
            logger.error(f"Invalid date format for end_date: {e}")
        except Exception as e:
            logger.error(f"Error during reschedule handling for task {task.get('id')}: {e}")

    async def _execute_mcp_task_via_sse(self, task: dict):
        function_full_name = task.get("function")
        args = dict(task.get("kwargs") or {})
        if task.get("args") and not args:
            meta_args = (self.functions.get(function_full_name, {}) or {}).get("args", [])
            for idx, val in enumerate(task["args"]):
                if idx < len(meta_args):
                    args[meta_args[idx]["name"]] = val
        try:
            await asyncio.wait_for(self.manager.ready.wait(), timeout=180.0)
            result = await self.manager.call_tool(function_full_name, args)
            self._handle_task_success(task, result)
        except asyncio.TimeoutError:
            logger.error(f"Timeout: MCPManager unreachable {function_full_name}")
            self._handle_task_failure(task, "MCPManager timeout")
        except Exception as e:
            logger.error(f"Execution error: {e}")
            self._handle_task_failure(task, str(e))

    def _execute_task_wrapper_simple(self, task: dict):
        function_full_name = task.get("function")
        func_meta = self.functions.get(function_full_name)
        if not func_meta or func_meta.get("is_mcp_server") or not func_meta.get("module_path"):
            return
        if not self._execute_in_process(func_meta, task):
            self._execute_in_subprocess(func_meta, task)

    # Project-shipped scripts are importable in-process (no subprocess re-init log noise); external ones keep isolation.
    def _execute_in_process(self, func_meta: dict, task: dict) -> bool:
        project_root = Path(__file__).resolve().parent
        script_dir = Path(func_meta["module_path"]).resolve()
        module_name = func_meta["module_name"]
        if script_dir == (project_root / "common").resolve():
            in_process_module = f"common.{module_name}"
        elif script_dir == project_root:
            in_process_module = module_name
        else:
            return False
        try:
            module = importlib.import_module(in_process_module)
        except Exception:
            return False
        function_full_name = task.get("function")
        function_name = func_meta["function_name"]
        class_name = func_meta.get("class_name")
        try:
            target = getattr(module, class_name) if class_name else module
            logger.info(f"Executing job {task.get('id')} ({function_full_name}) in-process...")
            result = getattr(target, function_name)(*(task.get("args", [])), **(task.get("kwargs", {})))
            logger.info(f"{function_full_name} executed successfully.")
            self._handle_task_success(task, result)
        except Exception as e:
            logger.error(f"Error during in-process execution of {function_full_name}: {e}", exc_info=True)
            self._handle_task_failure(task, str(e))
        return True

    def _execute_in_subprocess(self, func_meta: dict, task: dict):
        function_full_name = task.get("function")
        args = task.get("args", [])
        kwargs = task.get("kwargs", {})
        task_id = task.get("id")
        module_path = func_meta["module_path"]
        module_name = func_meta["module_name"]
        function_name = func_meta["function_name"]
        class_name = func_meta.get("class_name")
        if class_name:
            func_ref = f"getattr(getattr({module_name}, '{class_name}'), '{function_name}')"
        else:
            func_ref = f"getattr({module_name}, '{function_name}')"
        script_code = f"""
import sys
import os
import json
import logging
logger = logging.getLogger(__name__)

if '{module_path}':
    sys.path.insert(0, '{module_path}')
    os.chdir('{module_path}')

import {module_name}
func = {func_ref}
func(*{args}, **{kwargs})
"""
        try:
            logger.info(f"Executing job {task_id} ({function_full_name}) via isolated subprocess...")
            process = subprocess.run(
                [sys.executable, "-c", script_code],
                cwd=module_path if module_path else os.getcwd(),
                capture_output=True,
                text=True,
                check=True
            )
            logger.info(f"{function_full_name} executed successfully.")
            if process.stdout:
                logger.debug(f"Subprocess stdout: {process.stdout}")
            self._handle_task_success(task, process.stdout)
            return
        except subprocess.CalledProcessError as e:
            logger.error(f"Error during isolated execution of {function_full_name}:")
            self._handle_task_failure(task, e.stderr)
            return

    def _create_cron_trigger(self, cron_params: Dict[str, str]) -> CronTrigger:
        try:
            cron_trigger_params = {
                'year': cron_params.get('year', '*'),
                'month': cron_params.get('month', '*'),
                'day': cron_params.get('day', '*'),
                'week': cron_params.get('week', '*'),
                'day_of_week': cron_params.get('day_of_week', '*'),
                'hour': cron_params.get('hour', '0'),
                'minute': cron_params.get('minute', '0'),
                'second': cron_params.get('second', '0'),
                'timezone': self.local_tz
            }
            return CronTrigger(**cron_trigger_params)
        except Exception as e:
            logger.error(f"Invalid cron parameters: {e}")
            raise

    def _execute_task_wrapper(self, task: dict):
        if task.get('status') == 'pause' or 0 in task.get('skip_next'):
            logger.info(f"Task {task.get('id')} skipped or paused.")
            return
        logger.info(f"Task {task.get('id')} will be executed")

        def run_async_task(coro):
            return asyncio.run(coro)

        try:
            if hasattr(self, 'manager') and not self.manager.ready.is_set():
                run_async_task(self.manager.ready.wait())

            if task.get('subtasks'):
                self._execute_complex_task(task)
            else:
                self._run_single_task(task)
            self._cleanup_task(task)
            logger.info(f"Task {task.get('id')} executed")
        except Exception as e:
            logger.error(f"Execution error: {e}", exc_info=True)

    def _run_single_task(self, entry: Dict[str, Any]):
        function_full_name = entry.get("function", "")
        if function_full_name in self.functions and not self.functions[function_full_name].get("is_mcp_server"):
            self._execute_task_wrapper_simple(entry)
        else:
            logger.info(f"Call {function_full_name} from MCP server...")

            def run_async_task(coro):
                return asyncio.run(coro)

            run_async_task(self._execute_mcp_task_via_sse(entry))

    def _execute_complex_task(self, task: Dict[str, Any]):
        task_id = task.get('id')
        subtasks = task.get('subtasks') or []
        logger.info(f"Complex task {task_id} starting: {len(subtasks)} subtask(s)")
        for idx, subtask in enumerate(subtasks):
            function_full_name = subtask.get('function') or task.get('function', '')
            if not function_full_name:
                logger.warning(f"Complex task {task_id} subtask #{idx} has no function, skipped")
                continue
            delay_minutes = float(subtask.get('delay_minutes') or 0)
            if idx > 0 and delay_minutes > 0:
                logger.info(f"Complex task {task_id} subtask #{idx} waiting {delay_minutes} minute(s) after previous subtask")
                time.sleep(delay_minutes * 60)
            entry = copy.deepcopy(subtask)
            entry['function'] = function_full_name
            entry.setdefault('args', [])
            entry.setdefault('kwargs', {})
            entry['id'] = f"{task_id}#{idx}"
            logger.info(f"Complex task {task_id} executing subtask #{idx}: {function_full_name}")
            self._run_single_task(entry)
        logger.info(f"Complex task {task_id} chain completed")

    def _migrate_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        if not task.get('subtasks') and task.get('function'):
            task['subtasks'] = [{
                'function': task.get('function', ''),
                'args': task.get('args') or [],
                'kwargs': task.get('kwargs') or {},
                'delay_minutes': 0,
                'description': ''
            }]
        if 'theme' not in task:
            if str(task.get('hidden') or '').strip().lower() == 'yes':
                task['theme'] = 'hide'
            else:
                task['theme'] = ''
        return task

    def _cleanup_task(self, task: dict):
        task_id = task.get('id')
        if not task_id:
            return
        self._check_and_reset_expired_reschedule(task_id, task)
        if task.get('trigger_type') == 'date':
            self.remove_task(task_id)

    def execute_instant_task(self, task_data: Dict[str, Any]):
        task = {
            "id": task_data.get("id") or f"instant_{int(datetime.now(timezone.utc).timestamp())}",
            "function": task_data.get("target_function"),
            "args": task_data.get("args", []),
            "kwargs": task_data.get("kwargs", {}),
            "status": "active"
        }
        if not isinstance(task["kwargs"], dict):
            task["kwargs"] = {}
        if not isinstance(task["args"], list):
            task["args"] = [task["args"]] if task["args"] else []
            
        function_full_name = task.get("function", "")
        logger.info(f"Instant execution requested for function: {function_full_name}")
        if function_full_name not in self.functions or self.functions[function_full_name].get("is_mcp_server"):
            if task["args"] and not task["kwargs"]:
                func_meta = self.functions.get(function_full_name, {}) or {}
                meta_args = func_meta.get("args", [])
                for idx, val in enumerate(task["args"]):
                    if idx < len(meta_args):
                        task["kwargs"][meta_args[idx]["name"]] = val
                task["args"] = []

        def run_async_task(coro):
            return asyncio.run(coro)

        if function_full_name in self.functions and not self.functions[function_full_name].get("is_mcp_server"):
            self._execute_task_wrapper_simple(task)
        else:
            run_async_task(self._execute_mcp_task_via_sse(task))

    def _create_date_trigger(self, date_str: str) -> DateTrigger:
        try:
            if 'T' in date_str:
                date_part, time_part = date_str.split('T')
                time_segments = time_part.split(':')
                padded_time = ':'.join(seg.zfill(2) for seg in time_segments)
                date_str = f"{date_part}T{padded_time}"
            run_date = datetime.fromisoformat(date_str)
            return DateTrigger(run_date=run_date, timezone=self.local_tz)
        except ValueError as e:
            logger.error(f"Invalid date format: {e}")
            raise

    def add_task(self, task: Dict[str, Any], on_load: bool = False):
        self._migrate_task(task)
        task_id = task.get('id')
        trigger_type = task.get('trigger_type')
        function_full_name = task.get('function')
        task_args = task.get('args', [])
        task_kwargs = task.get('kwargs', {})

        if self._check_task_exists(task_id):
            logger.error(f"A task with ID {task_id} already exists in the scheduler.")
            raise ValueError(f"Task with ID {task_id} already exists in scheduler")
        if not on_load and any(t.get('id') == task_id for t in self.tasks):
            logger.error(f"A task with ID {task_id} already exists in the tasks list.")
            raise ValueError(f"Task with ID {task_id} already exists in tasks list")
        try:
            if trigger_type == 'cron':
                cron_params = task.get('cron', {})
                trigger = self._create_cron_trigger(cron_params)
            elif trigger_type == 'date':
                run_date = task.get('run_date')
                trigger = self._create_date_trigger(run_date)
                now_localized = datetime.now(trigger.run_date.tzinfo)
                if trigger.run_date < now_localized:
                    err_msg = f"Cannot create task {task_id}: the execution date {run_date} is already in the past."
                    logger.error(err_msg)
                    raise ValueError(err_msg)
            else:
                logger.error(f"Unsupported trigger type : {trigger_type}")
                raise ValueError(f"Unsupported trigger type: {trigger_type}")

            self.scheduler.add_job(
                self._execute_task_wrapper,
                trigger=trigger,
                id=task_id,
                args=[task],
                replace_existing=True
            )
            if not on_load:
                self.tasks.append(task)
                save_json(self.tasks_json_path, self.tasks)
            logger.info(f"Task added : {task_id} targeting {function_full_name}")
        except Exception as e:
            logger.error(f"Error during task addition for {task_id}: {e}")
            raise

    def modify_task(self, task: Dict[str, Any]):
        try:
            task_id = task.get('id')
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return
            self.remove_task(task_id, save=False)
            self.add_task(task)
            logger.info(f"Task modified : {task_id}")
        except Exception as e:
            logger.error(f"Error during task modification for {task_id}: {e}")

    def remove_task(self, task_id: str, save: bool = True):
        try:
            self.scheduler.remove_job(task_id)
            logger.info(f"Job {task_id} removed from scheduler")
        except JobLookupError:
            logger.warning(f"Job {task_id} not in scheduler (already fired), cleaning JSON only")
        except Exception as e:
            logger.error(f"Error removing job {task_id} from scheduler: {e}")

        removed = False
        for i, t in enumerate(self.tasks):
            if t.get('id') == task_id:
                del self.tasks[i]
                removed = True
                break
        if removed and save:
            save_json(self.tasks_json_path, self.tasks)
        if removed:
            logger.info(f"Task removed from JSON: {task_id}")

    def _decrement_all_skips(self):
        logger.info("Execution of global skip decrement job")
        modified = False
        for task in self.tasks:
            skip_table = task.get('skip_next', [])
            if skip_table:
                updated_table = [num - 1 for num in skip_table if num > 0]
                task['skip_next'] = updated_table
                modified = True
                task_id = task.get('id')
                job = self.scheduler.get_job(task_id)
                if job:
                    try:
                        job_task = job.args[0] if job.args else {}
                        job_task['skip_next'] = updated_table
                        job.modify(args=[job_task])
                    except Exception as e:
                        logger.error(f"Error during scheduler job update for {task_id}: {e}")
        if modified:
            save_json(self.tasks_json_path, self.tasks)
            logger.info("Data saved after global skip decrement")

    def add_skip(self, task_id: str, number: int):
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return
            task = next((t for t in self.tasks if t.get('id') == task_id), None)
            if task is None:
                logger.error(f"Task {task_id} not found in self.tasks list")
                return
            if 'skip_next' not in task:
                task['skip_next'] = []
            skip_table = task['skip_next']
            if number in skip_table:
                skip_table.remove(number)
                logger.info(f"Number {number} removed from skip_next for task {task_id}")
            else:
                skip_table.append(number)
                logger.info(f"Number {number} added to skip_next for task {task_id}")
            job.modify(args=[task])
            save_json(self.tasks_json_path, self.tasks)
        except Exception as e:
            logger.error(f"Error during skip modification for task {task_id}: {e}")

    def remove_skip(self, task_id: str, number: int):
        try:
            job = self.scheduler.get_job(task_id)
            if job is None:
                logger.error(f"Task not found : {task_id}")
                return
            task = job.args[0] if job.args else {}
            skip_table = task.get('skip_next', [])
            if number in skip_table:
                skip_table.remove(number)
                task['skip_next'] = skip_table
                job.modify(args=[task])
                save_json(self.tasks_json_path, self.tasks)
                logger.info(f"Number {number} removed from skip_next for task {task_id}")
            else:
                logger.error(f"Number {number} not found in skip_next for task {task_id}")
        except Exception as e:
            logger.error(f"Error during skip removal for task {task_id}: {e}")

    def _handle_skip_next(self, task: Dict[str, Any]) -> bool:
        skip_table = task.get('skip_next', [])
        if 0 in skip_table:
            logger.info(f"Task skipped (0 detected, execution blocked) : {task.get('id')}")
            return True
        return False

    def _check_and_reset_expired_reschedule(self, task_id: str, task: Dict[str, Any]):
        if task.get('state') == 'rescheduled' and task.get('end_date'):
            try:
                end_date_str = task.get('end_date')
                end_date = datetime.fromisoformat(end_date_str)
                if end_date.tzinfo is None:
                    end_date = end_date.replace(tzinfo=datetime.now().astimezone().tzinfo)
                job = self.scheduler.get_job(task_id)
                if job:
                    next_run_time = job.next_run_time
                    now = datetime.now().astimezone() if end_date.tzinfo else datetime.now()
                    if next_run_time is None or next_run_time >= end_date or now >= end_date:
                        logger.info(f"Rescheduled task {task_id} already expired, resetting")
                        self.reset_reschedule(task_id)
                        return True
            except Exception as e:
                logger.error(f"Error during expiration check for {task_id}: {e}")
        return False

    def _load_existing_tasks(self):
        migrated = False
        for task in self.tasks:
            if not task.get('subtasks') and task.get('function'):
                self._migrate_task(task)
                migrated = True
        if migrated:
            save_json(self.tasks_json_path, self.tasks)
            logger.info("Legacy tasks migrated to complex-task (subtasks) format")

        tasks_to_remove = []
        for task in self.tasks:
            try:
                task_id = task.get('id')
                if task_id and not self._check_task_exists(task_id):
                    if task.get('trigger_type') == 'date':
                        run_date_str = task.get('run_date')
                        if run_date_str:
                            run_date = datetime.fromisoformat(run_date_str)
                            now = datetime.now().astimezone() if run_date.tzinfo else datetime.now()
                            if run_date < now:
                                logger.info(f"One-shot task {task_id} has a past execution date ({run_date_str}), cleaning up.")
                                tasks_to_remove.append(task_id)
                                continue
                    self.add_task(task, on_load=True)
                    self._check_and_reset_expired_reschedule(task_id, task)
                    logger.info(f"Task loaded from tasks.json : {task_id}")
            except Exception as e:
                logger.error(f"Error during loading of task {task.get('id')} from tasks.json: {e}")
        if tasks_to_remove:
            self.tasks = [t for t in self.tasks if t.get('id') not in tasks_to_remove]
            save_json(self.tasks_json_path, self.tasks)

    def get_themes(self):
        themes = [{'id': tid, 'label': meta['label'], 'color': meta['color'], 'builtin': True}
                  for tid, meta in BUILTIN_THEMES.items()]
        for theme in self.themes:
            themes.append({'id': theme.get('id'), 'label': theme.get('label', theme.get('id')),
                           'color': theme.get('color', '#8b949e'), 'builtin': False})
        return themes

    def add_theme(self, label: str, color: str) -> Dict[str, Any]:
        label = (label or '').strip()
        color = (color or '').strip().lower()
        if not label or not HEX_COLOR_RE.match(color):
            raise ValueError('A theme needs a non-empty label and a #rrggbb color')
        theme_id = re.sub(r'[^a-z0-9]+', '_', label.lower()).strip('_')
        if not theme_id or theme_id in BUILTIN_THEMES or any(t.get('id') == theme_id for t in self.themes):
            raise ValueError(f'Theme id "{theme_id}" is reserved or already exists')
        theme = {'id': theme_id, 'label': label, 'color': color}
        self.themes.append(theme)
        save_json(self.themes_json_path, self.themes)
        logger.info(f'Theme added : {theme_id}')
        return theme

    def delete_theme(self, theme_id: str) -> int:
        if theme_id in BUILTIN_THEMES:
            raise ValueError(f'Cannot delete built-in theme {theme_id}')
        remaining = [t for t in self.themes if t.get('id') != theme_id]
        if len(remaining) == len(self.themes):
            raise KeyError(f'Theme {theme_id} not found')
        self.themes = remaining
        save_json(self.themes_json_path, self.themes)
        sanitized = 0
        for task in self.tasks:
            if task.get('theme') == theme_id:
                task['theme'] = ''
                sanitized += 1
        if sanitized:
            save_json(self.tasks_json_path, self.tasks)
        logger.info(f'Theme {theme_id} deleted, {sanitized} task(s) sanitized')
        return sanitized
