"""FastAPI scheduler service: REST routes, Basic auth, STT upload and browser UI serving."""

import asyncio
import functools
import ipaddress
import json
import logging
import os
import secrets
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

logger = logging.getLogger(__name__)
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from common.conf_manager import cfg, Utils
from common.llm_client import llm
from scheduler import MCPManager, scheduler

STT_HTTP_PORT = 9501
STT_DIR = "/tmp/audio"
os.makedirs(STT_DIR, exist_ok=True)
STT_MAX_BYTES = 25 * 1024 * 1024

def _start_stt_file_server():
    handler = functools.partial(SimpleHTTPRequestHandler, directory=STT_DIR)
    httpd = ThreadingHTTPServer(("0.0.0.0", STT_HTTP_PORT), handler)
    httpd.serve_forever()

threading.Thread(target=_start_stt_file_server, daemon=True).start()
main_loop = None

app = FastAPI(
    title="Scheduler API",
    description="API to manage scheduled tasks",
    version="1.0.0"
)
app.mount("/stt_files", StaticFiles(directory=STT_DIR), name="stt_files")


security = HTTPBasic(auto_error=False)

def check_credentials(request: Request, credentials: Optional[HTTPBasicCredentials] = Depends(security)):
    try:
        client_ip = ipaddress.ip_address(request.client.host)
        local_subnet = ipaddress.ip_network("192.168.0.0/16")
        if client_ip.is_loopback or client_ip in local_subnet:
            return cfg.system.user
    except ValueError:
        pass
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    correct_username = secrets.compare_digest(credentials.username, cfg.system.user)
    correct_password = secrets.compare_digest(credentials.password, cfg.system.password)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username

manager = None
current_scheduler = None
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

SERVER_IP = Utils.get_server_ip()

class SubTask(BaseModel):
    """One function call inside a complex task, with an optional delay after the previous subtask."""
    function: str
    args: Optional[List[Any]] = []
    kwargs: Optional[Dict[str, Any]] = {}
    delay_minutes: Optional[float] = 0
    description: Optional[str] = ""

class Task(BaseModel):
    """Scheduled task: trigger config, ordered subtasks, execution state and UI theme."""
    id: str
    function: Optional[str] = ""
    trigger_type: str
    description: Optional[str] = ""
    cron: Optional[Dict[str, str]] = None
    run_date: Optional[str] = None
    args: Optional[List[Any]] = []
    kwargs: Optional[Dict[str, Any]] = {}
    subtasks: Optional[List[SubTask]] = None
    status: Optional[str] = "ok"
    state: Optional[str] = "active"
    skip_next: Optional[List[int]] = []
    end_date: Optional[str] = None
    hidden: Optional[str] = None
    theme: Optional[str] = ""

class ConfigResponse(BaseModel):
    """Current scheduler configuration returned to clients."""
    days_to_show: int
    show_hidden: Optional[bool] = False

class ConfigRequest(BaseModel):
    """Configuration update accepted from clients."""
    days_to_show: int
    show_hidden: Optional[bool] = False

class TaskResponse(BaseModel):
    """Standardized response for task operations."""
    success: bool
    message: str
    task_id: Optional[str] = None
    next_execution: Optional[str] = None

class TaskListResponse(BaseModel):
    """Complete list of configured tasks."""
    tasks: List[Dict[str, Any]]

class RescheduleRequest(BaseModel):
    """New scheduling parameters for an existing task."""
    new_cron_params: Dict[str, str]
    end_date: str

class SkipRequest(BaseModel):
    """Number of upcoming executions to skip."""
    number: int

class ThemeRequest(BaseModel):
    """New user theme: display label and #rrggbb border color."""
    label: str
    color: str

class ThemeResponse(BaseModel):
    """Standardized response for theme operations."""
    success: bool
    message: str
    theme: Optional[Dict[str, Any]] = None
    sanitized_tasks: Optional[int] = None

@app.get("/", tags=["General"])
def read_root(username: str = Depends(check_credentials)):
    return {"message": "Scheduler API is running", "status": "ok"}

@app.get("/config", tags=["Config"], response_model=ConfigResponse)
def get_config(username: str = Depends(check_credentials)):
    return {"days_to_show": current_scheduler.days_to_show}

@app.post("/config", tags=["Config"])
def update_config(request: ConfigRequest, username: str = Depends(check_credentials)):
    try:
        current_scheduler.save_config(request.days_to_show)
        return {"success": True, "days_to_show": current_scheduler.days_to_show}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/tasks", tags=["Tasks"], response_model=TaskListResponse)
def list_tasks(username: str = Depends(check_credentials)):
    tasks = current_scheduler.tasks
    return {"tasks": tasks}

@app.post("/tasks", tags=["Tasks"], response_model=TaskResponse)
def add_task(task: Task, username: str = Depends(check_credentials)):
    try:
        if task.subtasks:
            for idx, subtask in enumerate(task.subtasks):
                if (subtask.delay_minutes or 0) < 0:
                    raise HTTPException(status_code=400, detail=f"SubTask #{idx} has a negative delay_minutes")
        task_dict = task.dict()
        current_scheduler.add_task(task_dict)
        next_execution = current_scheduler._next_execution(task.id)
        return {
            "success": True,
            "message": f"Task {task.id} added successfully",
            "task_id": task.id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error adding task: {str(e)}")

@app.put("/tasks/{task_id}", tags=["Tasks"], response_model=TaskResponse)
def modify_task(task_id: str, task: Task, username: str = Depends(check_credentials)):
    try:
        if task.id != task_id:
            raise HTTPException(status_code=400, detail="Task ID in path and body must match")
        if task.subtasks:
            for idx, subtask in enumerate(task.subtasks):
                if (subtask.delay_minutes or 0) < 0:
                    raise HTTPException(status_code=400, detail=f"SubTask #{idx} has a negative delay_minutes")
        task_dict = task.dict()
        current_scheduler.modify_task(task_dict)
        next_execution = current_scheduler._next_execution(task_id)
        return {
            "success": True,
            "message": f"Task {task_id} modified successfully",
            "task_id": task_id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error modifying task: {str(e)}")

@app.post("/tasks/{task_id}/pause", tags=["Tasks"], response_model=TaskResponse)
def pause_task(task_id: str, username: str = Depends(check_credentials)):
    try:
        success = current_scheduler.pause_task(task_id)
        if not success:
            raise HTTPException(status_code=400, detail=f"Could not pause task {task_id}")
        next_execution = current_scheduler._next_execution(task_id)
        return {
            "success": True,
            "message": f"Task {task_id} paused successfully",
            "task_id": task_id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error pausing task: {str(e)}")

@app.post("/tasks/{task_id}/resume", tags=["Tasks"], response_model=TaskResponse)
def resume_task(task_id: str, username: str = Depends(check_credentials)):
    try:
        success = current_scheduler.resume_task(task_id)
        if not success:
            raise HTTPException(status_code=400, detail=f"Could not resume task {task_id}")
        next_execution = current_scheduler._next_execution(task_id)
        return {
            "success": True,
            "message": f"Task {task_id} resumed successfully",
            "task_id": task_id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error resuming task: {str(e)}")

@app.delete("/tasks/{task_id}", tags=["Tasks"], response_model=TaskResponse)
def remove_task(task_id: str, username: str = Depends(check_credentials)):
    current_scheduler.remove_task(task_id, save=True)
    return {
        "success": True,
        "message": f"Task {task_id} removed successfully",
        "task_id": task_id
    }

@app.post("/tasks/{task_id}/reschedule", tags=["Tasks"], response_model=TaskResponse)
def reschedule_task(task_id: str, request: RescheduleRequest, username: str = Depends(check_credentials)):
    try:
        current_scheduler.reschedule(
            task_id=task_id,
            new_cron_params=request.new_cron_params,
            end_date=request.end_date
        )
        next_execution = current_scheduler._next_execution(task_id)
        return {
            "success": True,
            "message": f"Task {task_id} rescheduled successfully",
            "task_id": task_id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error rescheduling task: {str(e)}")

@app.post("/tasks/{task_id}/reset-reschedule", tags=["Tasks"], response_model=TaskResponse)
def reset_reschedule(task_id: str, username: str = Depends(check_credentials)):
    try:
        current_scheduler.reset_reschedule(task_id)
        next_execution = current_scheduler._next_execution(task_id)
        return {
            "success": True,
            "message": f"Task {task_id} reschedule reset successfully",
            "task_id": task_id,
            "next_execution": next_execution
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error resetting reschedule: {str(e)}")

@app.post("/tasks/{task_id}/skip/{number}", tags=["Tasks"], response_model=TaskResponse)
def add_skip(task_id: str, number: int, username: str = Depends(check_credentials)):
    try:
        current_scheduler.add_skip(task_id, number)
        return {
            "success": True,
            "message": f"Skip number {number} added to task {task_id}",
            "task_id": task_id
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error adding skip: {str(e)}")

@app.delete("/tasks/{task_id}/skip/{number}", tags=["Tasks"], response_model=TaskResponse)
def remove_skip(task_id: str, number: int, username: str = Depends(check_credentials)):
    try:
        current_scheduler.remove_skip(task_id, number)
        return {
            "success": True,
            "message": f"Skip number {number} removed from task {task_id}",
            "task_id": task_id
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error removing skip: {str(e)}")

@app.get("/tasks/{task_id}/next-execution", tags=["Tasks"])
def get_next_execution(task_id: str, username: str = Depends(check_credentials)):
    try:
        next_execution = current_scheduler._next_execution(task_id)
        if next_execution:
            return {
                "task_id": task_id,
                "next_execution": next_execution,
                "success": True
            }
        else:
            return {
                "task_id": task_id,
                "next_execution": None,
                "success": False,
                "message": "Task not found or no next execution scheduled"
            }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error getting next execution: {str(e)}")

@app.get("/themes", tags=["Themes"])
def list_themes(username: str = Depends(check_credentials)):
    return {"themes": current_scheduler.get_themes()}

@app.post("/themes", tags=["Themes"], response_model=ThemeResponse)
def add_theme(request: ThemeRequest, username: str = Depends(check_credentials)):
    try:
        theme = current_scheduler.add_theme(request.label, request.color)
        return {"success": True, "message": f"Theme {theme['id']} added", "theme": theme}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/themes/{theme_id}", tags=["Themes"], response_model=ThemeResponse)
def delete_theme(theme_id: str, username: str = Depends(check_credentials)):
    try:
        sanitized = current_scheduler.delete_theme(theme_id)
        return {"success": True, "message": f"Theme {theme_id} removed", "sanitized_tasks": sanitized}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.post("/shutdown", tags=["General"])
def shutdown_scheduler(username: str = Depends(check_credentials)):
    try:
        current_scheduler.shutdown()
        return {"success": True, "message": "Scheduler shutdown successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error shutting down scheduler: {str(e)}")

def _load_function_docs() -> dict:
    file_path = cfg.config_dir / "function_docs.json"
    if not file_path.is_file():
        return {"functions": {}}
    try:
        with file_path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/gui", tags=["General"])
def serve_gui(username: str = Depends(check_credentials)):
    return FileResponse("index.html")

@app.get("/functions", tags=["System"])
def get_available_functions(_: str = Depends(check_credentials)):
    return _load_function_docs()

@app.get("/function_docs.json", tags=["General"])
def serve_function_docs(_: str = Depends(check_credentials)):
    return _load_function_docs()

@app.get("/api/config", tags=["General"])
def get_ui_config(username: str = Depends(check_credentials)):
    return {"api_url": f"https://{SERVER_IP}:{cfg.common.agenda_task.port}"}

@app.get("/logs", tags=["System"])
def get_system_logs(name: str = "Default", include: str = "", exclude: str = "", username: str = Depends(check_credentials)):
    import pathlib
    if name == "Default":
        log_path = cfg.config_dir / "debug.log"
    else:
        log_files_obj = getattr(cfg.system, "logfiles", None)
        if log_files_obj is None or not hasattr(log_files_obj, name):
            raise HTTPException(status_code=400, detail="Log profile not configured")
        log_path = pathlib.Path(getattr(log_files_obj, name))

    if not log_path.exists():
        raise HTTPException(status_code=404, detail=f"Log file '{name}' not found at path")
    try:
        include_words = [w.lower() for w in include.split(" ") if w.strip()]
        exclude_words = [w.lower() for w in exclude.split(" ") if w.strip()]
        
        filtered_lines = []
        with open(log_path, "r", encoding="utf-8") as f:
            for line in f:
                line_lower = line.lower()
                if include_words and not any(word in line_lower for word in include_words):
                    continue
                if exclude_words and any(word in line_lower for word in exclude_words):
                    continue
                filtered_lines.append(line)
                
        return {"content": "".join(filtered_lines)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/logs/list", tags=["System"])
def list_log_profiles(username: str = Depends(check_credentials)):
    log_files_obj = getattr(cfg.system, "logfiles", None)
    extra_profiles = []
    if log_files_obj is not None:
        obj_dict = getattr(log_files_obj, "__dict__", {})
        extra_profiles = [str(k) for k in obj_dict.keys() if not k.startswith("_")]
    profiles = ["Default"] + extra_profiles
    return {"profiles": profiles}


async def _stt_cleanup(path: str):
    await asyncio.sleep(300)
    if os.path.exists(path):
        os.remove(path)

def _stt_transcribe(audio_url: str) -> str:
    try:
        transcribed = llm.transcribe(audio_url)
        if "error" in transcribed:
            raise RuntimeError(transcribed["error"])
        result = transcribed["content"]
        logger.info(f"Transcription result: {result}")
        fut = asyncio.run_coroutine_threadsafe(
            manager.call_tool("dllb-skill.call_ask", {"request_str": result}),
            main_loop,
        )
        res = fut.result(timeout=180)
        return f"{audio_url} -> {result}\n {res}"
    except Exception as e:
        logger.error(f"STT error: {e}")
        return f"[placeholder] audio_url = {audio_url} \nError: {e}"

@app.post("/stt", tags=["STT"])
async def speech_to_text(
    request: Request,
    audio: UploadFile = File(...),
    username: str = Depends(check_credentials),
):
    data = await audio.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio file uploaded")
    if len(data) > STT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Too large audio file uploaded (max 25MB)")

    ctype = (audio.content_type or "").lower()
    ext = ".mp4" if "mp4" in ctype else ".ogg" if "ogg" in ctype else ".webm"

    filename = f"{secrets.token_urlsafe(16)}{ext}"
    path = os.path.join(STT_DIR, filename)
    with open(path, "wb") as f:
        f.write(data)

    audio_url = f"http://{SERVER_IP}:{STT_HTTP_PORT}/{filename}"

    try:
        text = await asyncio.to_thread(_stt_transcribe, audio_url)
        return {"text": text}
    except Exception as e:
        logger.error(f"STT error: {e}")
        raise HTTPException(status_code=500, detail=f"Erreur de transcription: {e}")
    finally:
        asyncio.create_task(_stt_cleanup(path))

@app.on_event("startup")
async def _capture_loop():
    global main_loop
    main_loop = asyncio.get_running_loop()

@app.on_event("startup")
async def startup_event():
    global manager, current_scheduler, main_loop
    main_loop = asyncio.get_running_loop()
    loop = asyncio.get_running_loop()
    manager = MCPManager()
    current_scheduler = scheduler(manager)
    current_scheduler.set_event_loop(loop)
    logger.info("Starting initialization...")
    await manager.initialize_all_functions()

@app.post("/tasks/instant", tags=["Tasks"])
def add_instant_task(task_data: dict, username: str = Depends(check_credentials)):
    try:
        current_scheduler.execute_instant_task(task_data)
        return {
            "success": True,
            "message": "Instant task executed successfully",
            "task_id": "instant",
            "next_execution": None
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error executing instant task: {str(e)}")

if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0", 
        port=cfg.common.agenda_task.port,
        ssl_keyfile=cfg.system.key_pem,
        ssl_certfile=cfg.system.cert_pem,
        log_config=None
    )
