"""
FastAPI server for Paper2Slides
"""

import sys
import uuid
import asyncio
import logging
import json
import hashlib
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import List, Optional

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Add parent directory to path to import paper2slides modules
SCRIPT_DIR = Path(__file__).parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT))

# Ensure .env is loaded for both fast and RAG modes
load_dotenv(dotenv_path=PROJECT_ROOT / "paper2slides" / ".env", override=False)

# Import paper2slides functions
from paper2slides.core import (
    run_pipeline,
    get_base_dir,
    get_config_dir,
    get_config_name,
    detect_start_stage,
)
from paper2slides.utils.path_utils import get_project_name
from paper2slides.generator.ppt_master.wrapper import generate_editable_ppt

from paper2slides.utils import setup_logging
from api.auth import account_console_url
from api.auth import claims_to_user
from api.auth import exchange_oidc_code
from api.auth import get_oidc_discovery
from api.auth import issue_session_cookie
from api.auth import load_oidc_settings
from api.auth import load_session_secret
from api.auth import load_session_ttl_s
from api.auth import verify_oidc_token
from api.auth import verify_session_cookie
from api.session_access import has_session_access
from api.session_access import read_session_metadata
from api.session_access import write_session_metadata

# Configuration - use project root directories
UPLOAD_DIR = PROJECT_ROOT / "sources" / "uploads"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)
OIDC = load_oidc_settings()
SESSION_COOKIE_NAME = "paper2slides_session"
SESSION_SECRET = load_session_secret()
SESSION_TTL_S = load_session_ttl_s()

app = FastAPI(title="Paper2Slides API", version="1.0.0")

# Configure logging for paper2slides
setup_logging(level=logging.INFO)


# Global state for tracking running sessions
class SessionManager:
    def __init__(self):
        self.running_session = None
        self.cancelled_sessions = set()  # Track cancelled session IDs
        self.queue = deque()
        self.queued_sessions = set()
        self.lock = asyncio.Lock()

    async def start_session(self, session_id: str) -> bool:
        """Try to start a new session. Returns False if another session is already running"""
        async with self.lock:
            if self.running_session is not None:
                return False
            self.running_session = session_id
            # Remove from cancelled set when starting (for regeneration cases)
            self.cancelled_sessions.discard(session_id)
            return True

    async def end_session(self, session_id: str):
        """End a session"""
        async with self.lock:
            if self.running_session == session_id:
                self.running_session = None
            # Keep cancelled flag for a bit, clean up later if needed

    async def cancel_session(self, session_id: str) -> bool:
        """Cancel a running session. Returns True if session was running"""
        async with self.lock:
            if self.running_session == session_id:
                self.cancelled_sessions.add(session_id)
                logger.info(f"Session {session_id[:8]} marked for cancellation")
                return True
            return False

    async def get_state(self, session_id: str) -> Optional[dict]:
        """Get the current state for a session."""
        try:
            session_dir = _require_session_dir(session_id)
            states = []

            # Find all state.json files in this session directory
            for path in session_dir.rglob("state.json"):
                with open(path, "r", encoding="utf-8") as f:
                    state = json.load(f)
                    states.append((_state_timestamp(state, path), state))

            if not states:
                return None

            # Return the most recently updated state
            states.sort(key=lambda x: x[0] or datetime.min, reverse=True)
            return states[0][1]
        except Exception as e:
            logger.error(f"Error reading session state: {e}")
            return None

    def is_cancelled(self, session_id: str) -> bool:
        """Check if a session has been cancelled"""
        return session_id in self.cancelled_sessions

    def get_running_session(self) -> Optional[str]:
        """Get the currently running session ID"""
        return self.running_session

    async def enqueue_job(self, job: dict) -> bool:
        """Queue a job to run after the current session finishes."""
        async with self.lock:
            session_id = job.get("session_id")
            if not session_id or session_id in self.queued_sessions:
                return False
            self.queue.append(job)
            self.queued_sessions.add(session_id)
            return True

    async def reserve_next_job(self) -> Optional[dict]:
        """Reserve the next queued job and mark it as running."""
        async with self.lock:
            if self.running_session is not None or not self.queue:
                return None
            job = self.queue.popleft()
            session_id = job.get("session_id")
            if session_id:
                self.queued_sessions.discard(session_id)
                self.running_session = session_id
            return job

    async def is_queued(self, session_id: str) -> bool:
        async with self.lock:
            return session_id in self.queued_sessions

    async def get_queue_position(self, session_id: str) -> Optional[int]:
        async with self.lock:
            for idx, job in enumerate(self.queue, start=1):
                if job.get("session_id") == session_id:
                    return idx
        return None


def _state_timestamp(state: dict, path: Path) -> Optional[datetime]:
    """Pick a comparable timestamp for a state.json file."""
    ts_str = state.get("updated_at") or state.get("created_at")
    if ts_str:
        try:
            return datetime.fromisoformat(ts_str)
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except Exception:
        return None


def _hash_file(path: Path) -> str:
    """Return SHA-256 hex digest for a file."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _get_supported_extensions() -> set:
    """Return supported document extensions for uploads."""
    try:
        from paper2slides.rag.config import BatchConfig

        extensions = {ext.lower() for ext in BatchConfig().supported_file_extensions}
    except Exception:
        # Fallback to a conservative default if config import fails
        extensions = {".pdf", ".md", ".txt"}
    # Accept common markdown extension used by the UI
    extensions.add(".markdown")
    return extensions


def _filter_supported_uploads(files: List[dict]) -> List[dict]:
    """Filter uploaded file metadata to only supported document types."""
    supported_exts = _get_supported_extensions()
    return [
        f for f in files if Path(f.get("filename", "")).suffix.lower() in supported_exts
    ]


def _list_supported_session_files(session_dir: Path) -> List[Path]:
    """List supported document files in a session directory."""
    supported_exts = _get_supported_extensions()
    return sorted(
        [
            p
            for p in session_dir.iterdir()
            if p.is_file() and p.suffix.lower() in supported_exts
        ],
        key=lambda p: p.name,
    )


def _build_output_url(
    session_id: str, relative_path: str, *, download: bool = False
) -> str:
    """Build a preview or download URL for an output asset."""
    base_path = "/api/download" if download else "/api/outputs"
    return f"{base_path}/{session_id}/{relative_path}"


def _attach_output_links(
    response_data: dict,
    session_id: str,
    output_type: str,
    pdf_file: Optional[dict],
    image_files: List[dict],
) -> None:
    """Attach preview/download links for the completed output."""
    if pdf_file:
        preview_url = _build_output_url(session_id, pdf_file["relative_path"])
        download_url = _build_output_url(
            session_id, pdf_file["relative_path"], download=True
        )
        if output_type == "slides":
            response_data["ppt_url"] = preview_url
            response_data["ppt_download_url"] = download_url
        elif output_type == "poster":
            response_data["poster_url"] = preview_url
            response_data["poster_download_url"] = download_url
        return

    if image_files and output_type == "poster":
        preview_url = _build_output_url(session_id, image_files[0]["relative_path"])
        download_url = _build_output_url(
            session_id, image_files[0]["relative_path"], download=True
        )
        response_data["poster_url"] = preview_url
        response_data["poster_download_url"] = download_url


def _find_latest_state_for_session(base_dirs: List[Path], session_id: str):
    """Find the latest state.json matching a session_id across base dirs."""
    best_state = None
    best_path = None
    best_time = None

    for base_dir in base_dirs:
        if not base_dir.exists():
            continue
        for state_file_path in base_dir.rglob("state.json"):
            if not state_file_path.is_file():
                continue
            try:
                with open(state_file_path, "r") as f:
                    current_state = json.load(f)
            except Exception:
                continue

            if current_state.get("session_id") != session_id:
                continue

            ts = _state_timestamp(current_state, state_file_path)
            if ts is None:
                if best_state is None:
                    best_state = current_state
                    best_path = state_file_path
                continue

            if best_time is None or ts > best_time:
                best_time = ts
                best_state = current_state
                best_path = state_file_path

    return best_state, best_path


session_manager = SessionManager()


def _auth_enabled() -> bool:
    return OIDC is not None


def _schedule_detached_pipeline_task(coro, *, task_name: str):
    """Schedule long-running pipeline work outside the request lifecycle."""
    task = asyncio.create_task(coro)

    if not hasattr(app.state, "pipeline_tasks"):
        app.state.pipeline_tasks = set()

    app.state.pipeline_tasks.add(task)

    def _finalize(done_task):
        app.state.pipeline_tasks.discard(done_task)
        try:
            done_task.result()
        except asyncio.CancelledError:
            logger.info(f"Detached pipeline task cancelled: {task_name}")
        except (
            Exception
        ) as exc:  # pragma: no cover - run_pipeline_background handles its own errors
            logger.error(
                f"Detached pipeline task failed: {task_name}: {exc}", exc_info=True
            )

    task.add_done_callback(_finalize)
    return task


def _get_request_user(request: Request) -> Optional[dict]:
    if not _auth_enabled():
        return None
    token = str(request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if not token:
        return None
    return verify_session_cookie(SESSION_SECRET, token)


def get_current_user(request: Request) -> Optional[dict]:
    if not _auth_enabled():
        return None
    user = _get_request_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _set_session_cookie(response: Response, user: dict) -> None:
    token = issue_session_cookie(SESSION_SECRET, user, ttl_s=SESSION_TTL_S)
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        httponly=True,
        samesite="lax",
        secure=True,
        max_age=SESSION_TTL_S,
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")


def _require_session_dir(session_id: str) -> Path:
    session_dir = UPLOAD_DIR / session_id
    if not session_dir.exists() or not session_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return session_dir


def _require_session_access(session_id: str, user: Optional[dict]) -> Path:
    session_dir = _require_session_dir(session_id)
    if not _auth_enabled():
        return session_dir
    metadata = read_session_metadata(session_dir)
    if not has_session_access(metadata, user):
        raise HTTPException(status_code=403, detail="Access denied")
    return session_dir


def _user_can_access_session(session_id: Optional[str], user: Optional[dict]) -> bool:
    if not session_id:
        return False
    session_dir = UPLOAD_DIR / session_id
    if not session_dir.exists() or not session_dir.is_dir():
        return bool(user and str(user.get("role") or "") == "admin")
    if not _auth_enabled():
        return True
    metadata = read_session_metadata(session_dir)
    return has_session_access(metadata, user)


# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
        "https://paper2slides.k-biofoundrycopilot.duckdns.org",
        "https://k-biofoundrycopilot.duckdns.org",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatResponse(BaseModel):
    message: str
    slides: Optional[List[dict]] = None
    ppt_url: Optional[str] = None
    ppt_download_url: Optional[str] = None
    poster_url: Optional[str] = None
    poster_download_url: Optional[str] = None
    session_id: Optional[str] = None
    uploaded_files: Optional[List[dict]] = None


class OIDCExchangeRequest(BaseModel):
    code: str
    redirect_uri: str
    code_verifier: Optional[str] = None


@app.post("/api/sessions/{session_id}/export-pptx")
async def export_pptx(
    session_id: str, request: Request, background_tasks: BackgroundTasks
):
    user = get_current_user(request)
    if not _user_can_access_session(session_id, user):
        raise HTTPException(
            status_code=403, detail="Not authorized to access this session"
        )

    try:
        # Try to find the project name to narrow down the search
        session_dir = UPLOAD_DIR / session_id
        base_dirs = [OUTPUT_DIR]
        if session_dir.exists():
            doc_files = _list_supported_session_files(session_dir)
            if doc_files:
                if len(doc_files) > 1:
                    project_name = f"session_{session_id[:8]}"
                else:
                    project_name = get_project_name(str(doc_files[0]))

                from paper2slides.core.paths import get_base_dir

                base_dirs = [
                    Path(get_base_dir(str(OUTPUT_DIR), project_name, "paper")),
                    Path(get_base_dir(str(OUTPUT_DIR), project_name, "general")),
                ]

        state, state_path = _find_latest_state_for_session(base_dirs, session_id)

        if not state or not state_path:
            raise HTTPException(status_code=404, detail="Session state not found")

        plan = state.get("plan")
        if not plan:
            plan_path = state_path.parent / "checkpoint_plan.json"
            if plan_path.exists():
                try:
                    with open(plan_path, "r", encoding="utf-8") as f:
                        plan_data = json.load(f)
                        plan = plan_data.get("plan")
                except Exception as e:
                    logger.exception(f"Error reading checkpoint_plan.json: {e}")
            else:
                logger.error(f"checkpoint_plan.json does NOT exist at {plan_path}")

        if not plan:
            logger.error(
                f"Dumping state dict to see what we actually have: {state.keys()}"
            )
            raise HTTPException(
                status_code=400, detail="No content plan found for this session"
            )

        slides = plan.get("slides") or plan.get("sections", [])
        if not slides:
            raise HTTPException(
                status_code=400, detail="No slides found in the content plan"
            )

        pptx_path = generate_editable_ppt(session_id, slides)
        if not pptx_path:
            raise HTTPException(status_code=500, detail="Failed to generate PPTX")

        # Generate relative path from OUTPUT_DIR so the download endpoint can resolve it
        pptx_rel_path = str(
            Path(pptx_path).resolve().relative_to(OUTPUT_DIR.resolve())
        )
        download_url = _build_output_url(session_id, pptx_rel_path, download=True)

        return {"status": "success", "ppt_download_url": download_url}

    except Exception as e:
        logger.error(f"Error exporting PPTX: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/")
async def root():
    return {"message": "Paper2Slides API Server", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.get("/api/auth/oidc/config")
async def auth_oidc_config():
    if not _auth_enabled():
        return {"ok": True, "enabled": False}
    try:
        discovery = get_oidc_discovery(OIDC)
        authorization_endpoint = str(discovery.get("authorization_endpoint") or "")
        end_session_endpoint = str(discovery.get("end_session_endpoint") or "")
    except Exception:
        authorization_endpoint = ""
        end_session_endpoint = ""
    return {
        "ok": True,
        "enabled": True,
        "issuer": OIDC.issuer,
        "client_id": OIDC.client_id,
        "scopes": OIDC.scopes,
        "provider_name": OIDC.provider_name,
        "authorization_endpoint": authorization_endpoint,
        "end_session_endpoint": end_session_endpoint,
        "account_url": account_console_url(OIDC),
    }


@app.post("/api/auth/oidc/exchange")
async def auth_oidc_exchange(body: OIDCExchangeRequest):
    if not _auth_enabled():
        raise HTTPException(status_code=400, detail="OIDC disabled")
    token_data = exchange_oidc_code(
        OIDC,
        code=body.code,
        redirect_uri=body.redirect_uri,
        code_verifier=body.code_verifier,
    )
    raw_token = str(
        token_data.get("id_token") or token_data.get("access_token") or ""
    ).strip()
    if not raw_token:
        raise HTTPException(
            status_code=400, detail="OIDC token exchange returned no token"
        )
    claims = verify_oidc_token(raw_token, OIDC)
    user = claims_to_user(claims, client_id=OIDC.client_id)
    response = JSONResponse({"ok": True, "user": user})
    _set_session_cookie(response, user)
    return response


@app.get("/api/auth/me")
async def auth_me(request: Request):
    if not _auth_enabled():
        return {"ok": True, "enabled": False, "user": None}
    user = _get_request_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"ok": True, "enabled": True, "user": user}


@app.post("/api/auth/logout")
async def auth_logout():
    response = JSONResponse({"ok": True})
    _clear_session_cookie(response)
    return response


@app.get("/api/session/running")
async def get_running_session(user: Optional[dict] = Depends(get_current_user)):
    """Check if there is a session currently running"""
    running_session = session_manager.get_running_session()
    if _auth_enabled() and not _user_can_access_session(running_session, user):
        running_session = None
    return {
        "has_running_session": running_session is not None,
        "running_session_id": running_session[:8] if running_session else None,
    }


@app.get("/api/session/lookup")
async def lookup_session(
    filename: str,
    size: Optional[int] = None,
    hash: Optional[str] = None,
    user: Optional[dict] = Depends(get_current_user),
):
    """Find the most recent session containing the given uploaded file."""
    try:
        matches = []
        for session_dir in UPLOAD_DIR.iterdir():
            if not session_dir.is_dir():
                continue
            if _auth_enabled():
                metadata = read_session_metadata(session_dir)
                if not has_session_access(metadata, user):
                    continue
            candidate = session_dir / filename
            if not candidate.exists() or not candidate.is_file():
                continue
            if size is not None and candidate.stat().st_size != size:
                continue
            if hash is not None:
                try:
                    if _hash_file(candidate) != hash:
                        continue
                except Exception:
                    continue
            matches.append(candidate)

        if not matches:
            raise HTTPException(status_code=404, detail="No matching upload found")

        matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        best = matches[0]
        session_id = best.parent.name
        result_hash = hash or _hash_file(best)

        return {
            "session_id": session_id,
            "filename": best.name,
            "size": best.stat().st_size,
            "hash": result_hash,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error looking up session for {filename}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/cancel/{session_id}")
async def cancel_session(
    session_id: str, user: Optional[dict] = Depends(get_current_user)
):
    """Cancel a running session"""
    try:
        _require_session_access(session_id, user)
        cancelled = await session_manager.cancel_session(session_id)
        if cancelled:
            return {
                "message": f"Session {session_id[:8]} cancellation requested",
                "cancelled": True,
            }
        else:
            return {
                "message": f"Session {session_id[:8]} is not running",
                "cancelled": False,
            }
    except Exception as e:
        logger.error(f"Error cancelling session {session_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/chat", response_model=ChatResponse)
async def chat(
    background_tasks: BackgroundTasks,
    user: Optional[dict] = Depends(get_current_user),
    message: str = Form(""),
    content: str = Form("paper"),  # 'paper' or 'general'
    output_type: str = Form("slides"),  # 'slides' or 'poster'
    style: str = Form("doraemon"),  # 'academic', 'doraemon', or custom description
    length: Optional[str] = Form(None),  # 'short', 'medium', 'long' (for slides)
    density: Optional[str] = Form(None),  # 'sparse', 'medium', 'dense' (for poster)
    fast_mode: Optional[str] = Form(
        None
    ),  # 'true' or 'false' - fast mode for paper content
    session_id: Optional[str] = Form(None),  # Existing session ID to reuse files
    files: List[UploadFile] = File([]),
):
    """
    Main chat endpoint that receives files and instructions

    Args:
        message: User's text message
        content: 'paper' or 'general'
        output_type: 'slides' or 'poster'
        style: 'academic', 'doraemon', or custom description
        length: 'short', 'medium', 'long' (for slides)
        density: 'sparse', 'medium', 'dense' (for poster)
        fast_mode: 'true' or 'false' - fast mode for paper content (no RAG indexing)
        session_id: Optional existing session ID to reuse files (for regeneration)
        files: List of uploaded files (PDF, MD, etc.)

    Returns:
        Response with session ID - actual generation happens in background
    """
    try:
        # Check if another session is already running
        running_session = session_manager.get_running_session()

        # Check if reusing existing session
        reusing_session = False
        queue_job = False
        skip_background = False
        if session_id and not files:
            # Reuse existing session
            session_dir = _require_session_access(session_id, user)
            if session_dir.exists():
                reusing_session = True
                print(f"Reusing existing session: {session_id[:8]}")

                if running_session:
                    if running_session == session_id:
                        skip_background = True  # Already running, just keep polling
                    else:
                        queue_job = True
            else:
                raise HTTPException(
                    status_code=404, detail=f"Session {session_id} not found"
                )
        else:
            # Generate new session ID
            session_id = str(uuid.uuid4())
            session_dir = UPLOAD_DIR / session_id
            session_dir.mkdir(exist_ok=True)
            if _auth_enabled() and user is not None:
                write_session_metadata(
                    session_dir,
                    owner_sub=str(user.get("sub") or ""),
                    owner_email=str(user.get("email") or ""),
                    owner_username=str(user.get("username") or ""),
                    owner_name=str(user.get("name") or ""),
                )

            if running_session:
                queue_job = True

        # Save uploaded files or load existing files
        saved_files = []
        if reusing_session:
            # Load existing files from session directory
            for file_path in session_dir.iterdir():
                if file_path.is_file():
                    saved_files.append(
                        {
                            "filename": file_path.name,
                            "path": str(file_path),
                            "size": file_path.stat().st_size,
                            "hash": _hash_file(file_path),
                        }
                    )
            print(f"Loaded {len(saved_files)} existing file(s) from session")
        else:
            # Save newly uploaded files
            for file in files:
                if file.filename:
                    file_path = session_dir / file.filename
                    CHUNK_SIZE = 1024 * 1024  # 1MB chunks
                    hasher = hashlib.sha256()
                    with open(file_path, "wb") as buffer:
                        while chunk := file.file.read(CHUNK_SIZE):
                            buffer.write(chunk)
                            hasher.update(chunk)
                    saved_files.append(
                        {
                            "filename": file.filename,
                            "path": str(file_path),
                            "size": file_path.stat().st_size,
                            "hash": hasher.hexdigest(),
                        }
                    )
                    print(f"Saved file: {file_path}")

        # Parse fast_mode from string to boolean
        fast_mode_bool = fast_mode and fast_mode.lower() == "true"

        # Log received request
        print(f"\n{'=' * 60}")
        print(f"New Request (Session: {session_id[:8]})")
        print(f"Files: {len(saved_files)} file(s)")
        for f in saved_files:
            print(f"  - {f['filename']} ({f['size']} bytes)")
        print(f"Config: {output_type} | {style} | {content}")
        if length:
            print(f"  Length: {length}")
        if density:
            print(f"  Density: {density}")
        if content == "paper" and fast_mode_bool:
            print(f"  Fast Mode: enabled")
        print(f"{'=' * 60}\n")

        # Prepare initial response with session_id and uploaded files
        response_data = {
            "message": f"Processing {len(saved_files)} file(s)...",
            "session_id": session_id,
            "uploaded_files": [
                {
                    "name": f["filename"],
                    "size": f["size"],
                    "url": f"/api/uploads/{session_id}/{f['filename']}",
                    "hash": f.get("hash"),
                }
                for f in saved_files
            ],
            "slides": [],
            "ppt_url": None,
            "poster_url": None,
        }

        # Start the pipeline in background or enqueue if busy
        if skip_background:
            response_data["message"] = (
                "Session is already running. Continuing to monitor progress..."
            )
            return JSONResponse(content=response_data)

        if queue_job:
            enqueued = await session_manager.enqueue_job(
                {
                    "session_id": session_id,
                    "message": message,
                    "files": saved_files,
                    "content": content,
                    "output_type": output_type,
                    "style": style,
                    "length": length,
                    "density": density,
                    "fast_mode": fast_mode_bool,
                    "session_manager": session_manager,
                    "skip_start_check": True,
                }
            )
            position = await session_manager.get_queue_position(session_id)
            if enqueued:
                response_data["message"] = (
                    f"Another session is running. Your request is queued"
                    + (f" (position {position})." if position else ".")
                )
            else:
                response_data["message"] = (
                    "Your request is already queued. Continuing to monitor progress..."
                )
            return JSONResponse(content=response_data)

        _schedule_detached_pipeline_task(
            run_pipeline_background(
                session_id,
                message,
                saved_files,
                content,
                output_type,
                style,
                length,
                density,
                fast_mode_bool,
                session_manager,  # Pass session manager to check for cancellation
            ),
            task_name=f"session {session_id[:8]}",
        )

        # Return immediately so frontend can start polling
        return JSONResponse(content=response_data)

    except Exception as e:
        print(f"Error processing request: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error processing request: {str(e)}"
        )


async def generate_slides_with_pipeline(
    session_id: str,
    message: str,
    files: List[dict],
    content: str,
    output_type: str,
    style: str,
    length: Optional[str] = None,
    density: Optional[str] = None,
    fast_mode: bool = False,
    session_manager: SessionManager = None,
) -> dict:
    """
    Run the actual Paper2Slides pipeline

    Args:
        session_id: Unique session ID for this upload
        message: User message
        files: List of saved file info
        content: 'paper' or 'general'
        output_type: 'slides' or 'poster'
        style: 'academic', 'doraemon', or custom description
        length: 'short', 'medium', 'long' (for slides)
        density: 'sparse', 'medium', 'dense' (for poster)
        fast_mode: Fast mode for paper content (no RAG indexing)

    Returns:
        Dictionary with slides info and output paths
    """
    # Find supported document files (PDF, MD, etc.)
    doc_files = _filter_supported_uploads(files)
    if not doc_files:
        raise ValueError("No supported document file found in uploaded files")

    # Parse style and message
    # Priority: message > style parameter
    PREDEFINED_STYLES = {"academic", "doraemon"}

    if message and message.strip():
        # If user provided message, use it as custom style description
        style_type = "custom"
        custom_style = message.strip()
    elif style.lower() in PREDEFINED_STYLES:
        # Use predefined style
        style_type = style.lower()
        custom_style = None
    else:
        # Use style parameter as custom description
        style_type = "custom"
        custom_style = style

    # Handle multiple documents: all paths in a list
    doc_paths = [f["path"] for f in doc_files]

    # Determine paths (using session-based directory for multiple documents)
    if len(doc_paths) > 1:
        # Multiple docs: use session_id as the identifier
        project_name = f"session_{session_id[:8]}"
        # Use session directory as input_path for multiple files
        input_path = str(Path(doc_paths[0]).parent)
        print(f"Processing {len(doc_paths)} documents as a single project")
    else:
        # Single doc: use file name
        project_name = get_project_name(doc_paths[0])
        # Use the single document path as input_path
        input_path = doc_paths[0]

    # Build config matching main.py format
    config = {
        "input_path": input_path,  # Required by RAG stage
        "source_paths": doc_paths,  # Support multiple documents
        "pdf_paths": doc_paths,  # Backward-compatible key (may include non-PDFs)
        "content_type": content,
        "output_type": output_type,
        "style": style_type,
        "custom_style": custom_style,
        "slides_length": length or "medium",
        "poster_density": density or "medium",
        "fast_mode": fast_mode
        if content == "paper"
        else False,  # Fast mode only for paper content
    }

    base_dir = get_base_dir(str(OUTPUT_DIR), project_name, content)
    config_dir = get_config_dir(base_dir, config)

    print(f"\nPipeline Configuration:")
    print(f"  Project: {project_name}")
    print(f"  Documents: {len(doc_paths)}")
    for i, path in enumerate(doc_paths, 1):
        print(f"    [{i}] {Path(path).name}")
    if message and message.strip():
        print(f"  Message: {message}")
    print(f"  Output: {base_dir}")
    print(f"  Config: {config_dir.name}")

    # Detect start stage first
    from_stage = detect_start_stage(base_dir, config_dir, config)
    print(f"Starting from stage: {from_stage}")

    # Create initial state BEFORE starting pipeline
    from paper2slides.core.state import create_state, save_state, STAGES

    initial_state = create_state(config)

    # Add session_id to state for tracking
    initial_state["session_id"] = session_id

    # Mark stages before from_stage as completed (they are being reused)
    start_idx = STAGES.index(from_stage)
    for i in range(start_idx):
        initial_state["stages"][STAGES[i]] = "completed"

    save_state(config_dir, initial_state)
    print(f"  Initial state saved (starting from {from_stage})")

    # Run the pipeline (base_dir already handles document grouping)
    # Pass session_manager to enable cancellation checks
    await run_pipeline(
        base_dir, config_dir, config, from_stage, session_id, session_manager
    )

    # Find generated output
    output_files = []
    if config_dir.exists():
        # Find latest timestamped directory
        timestamp_dirs = sorted(
            [d for d in config_dir.iterdir() if d.is_dir()], reverse=True
        )
        if timestamp_dirs:
            latest_output = timestamp_dirs[0]
            # Collect generated files
            for file_path in latest_output.iterdir():
                if file_path.is_file():
                    output_files.append(
                        {
                            "filename": file_path.name,
                            "path": str(file_path),
                            "relative_path": str(file_path.relative_to(OUTPUT_DIR)),
                        }
                    )

    return {
        "output_dir": str(config_dir),
        "output_files": output_files,
        "num_files": len(output_files),
    }


def _update_state_on_error(
    session_id: str,
    error_msg: str,
    files: List[dict],
    content: str,
    output_type: str,
    style: str,
    length: Optional[str],
    density: Optional[str],
    fast_mode: bool,
):
    """Update state.json when background pipeline fails"""
    from paper2slides.core.state import load_state, save_state
    import json

    # Find supported document files
    doc_files = _filter_supported_uploads(files)
    if not doc_files:
        return

    doc_paths = [f["path"] for f in doc_files]
    if len(doc_paths) > 1:
        project_name = f"session_{session_id[:8]}"
    else:
        project_name = get_project_name(doc_paths[0])

    # Determine which stage failed by checking state file
    base_dir = get_base_dir(str(OUTPUT_DIR), project_name, content)

    # Build config to find config_dir
    PREDEFINED_STYLES = {"academic", "doraemon"}
    style_type = style.lower() if style.lower() in PREDEFINED_STYLES else "custom"

    config = {
        "output_type": output_type,
        "style": style_type,
        "slides_length": length or "medium",
        "poster_density": density or "medium",
        "fast_mode": fast_mode if content == "paper" else False,
    }

    config_dir = get_config_dir(base_dir, config)

    # Load and update state
    state = load_state(config_dir)
    if state:
        # Find the running stage and mark it as failed
        for stage_name, stage_status in state.get("stages", {}).items():
            if stage_status == "running":
                state["stages"][stage_name] = "failed"
                break
        state["error"] = error_msg
        save_state(config_dir, state)
        logger.info(f"Updated state.json with error for session {session_id[:8]}")


async def run_pipeline_background(
    session_id: str,
    message: str,
    files: List[dict],
    content: str,
    output_type: str,
    style: str,
    length: Optional[str],
    density: Optional[str],
    fast_mode: bool = False,
    session_manager: SessionManager = None,
    skip_start_check: bool = False,
):
    """
    Run pipeline in background and store results
    """
    try:
        # Try to start the session (unless already reserved by queue)
        if not skip_start_check:
            can_start = await session_manager.start_session(session_id)
            if not can_start:
                logger.warning(
                    f"Cannot start session {session_id[:8]} - another session is already running. Queuing."
                )
                await session_manager.enqueue_job(
                    {
                        "session_id": session_id,
                        "message": message,
                        "files": files,
                        "content": content,
                        "output_type": output_type,
                        "style": style,
                        "length": length,
                        "density": density,
                        "fast_mode": fast_mode,
                        "session_manager": session_manager,
                        "skip_start_check": True,
                    }
                )
                return

        logger.info(f"Starting background pipeline for session {session_id[:8]}")
        result = await generate_slides_with_pipeline(
            session_id,
            message,
            files,
            content,
            output_type,
            style,
            length,
            density,
            fast_mode,
            session_manager,
        )

        # Check if cancelled after completion
        if session_manager and session_manager.is_cancelled(session_id):
            logger.info(f"Session {session_id[:8]} was cancelled")
            raise Exception("Generation cancelled by user")

        logger.info(f"Background pipeline completed for session {session_id[:8]}")

        # Store result in a simple cache (in production, use Redis or database)
        if not hasattr(app.state, "results"):
            app.state.results = {}
        app.state.results[session_id] = result

    except Exception as e:
        logger.error(
            f"Background pipeline failed for session {session_id[:8]}: {e}",
            exc_info=True,
        )
        # Store error in state
        if not hasattr(app.state, "results"):
            app.state.results = {}
        app.state.results[session_id] = {"error": str(e)}

        # Also update the state.json file to reflect the failure
        try:
            _update_state_on_error(
                session_id,
                str(e),
                files,
                content,
                output_type,
                style,
                length,
                density,
                fast_mode,
            )
        except Exception as state_err:
            logger.error(f"Failed to update state file: {state_err}")
    finally:
        # Always end the session when done (success or failure)
        await session_manager.end_session(session_id)
        logger.info(f"Session {session_id[:8]} ended")

        # Start next queued job if any
        next_job = await session_manager.reserve_next_job()
        if next_job:
            _schedule_detached_pipeline_task(
                run_pipeline_background(**next_job),
                task_name=f"queued session {str(next_job.get('session_id') or '')[:8]}",
            )


@app.get("/api/status/{session_id}")
async def get_status(session_id: str, user: Optional[dict] = Depends(get_current_user)):
    """Get processing status for a session"""
    try:
        _require_session_access(session_id, user)
        if await session_manager.is_queued(session_id):
            position = await session_manager.get_queue_position(session_id)
            return {
                "session_id": session_id,
                "status": "queued",
                "stages": {
                    "rag": "pending",
                    "summary": "pending",
                    "plan": "pending",
                    "generate": "pending",
                },
                "queue_position": position,
            }

        # Find the output directory for this session
        session_dir = UPLOAD_DIR / session_id
        session_dir_exists = session_dir.exists()

        from paper2slides.core.paths import get_base_dir

        # Check both paper and general content types
        state_data = None

        if session_dir_exists:
            # Get supported document files from session
            doc_files = _list_supported_session_files(session_dir)
            if not doc_files:
                return {
                    "session_id": session_id,
                    "status": "failed",
                    "stages": {
                        "rag": "failed",
                        "summary": "failed",
                        "plan": "failed",
                        "generate": "failed",
                    },
                    "error": "No supported document files found. Please upload PDF or Markdown.",
                }

            # Determine project name and paths
            if len(doc_files) > 1:
                project_name = f"session_{session_id[:8]}"
            else:
                project_name = get_project_name(str(doc_files[0]))

            base_dirs = [
                Path(get_base_dir(str(OUTPUT_DIR), project_name, content_type))
                for content_type in ["paper", "general"]
            ]
            state_data, _ = _find_latest_state_for_session(base_dirs, session_id)
        else:
            # Fallback: scan outputs for matching session_id
            state_data, _ = _find_latest_state_for_session([OUTPUT_DIR], session_id)

        if not state_data:
            if session_manager.get_running_session() == session_id:
                return {
                    "session_id": session_id,
                    "status": "running",
                    "stages": {
                        "rag": "pending",
                        "summary": "pending",
                        "plan": "pending",
                        "generate": "pending",
                    },
                }
            if not session_dir_exists:
                raise HTTPException(
                    status_code=404, detail=f"Session {session_id} not found"
                )
            return {
                "session_id": session_id,
                "status": "pending",
                "stages": {
                    "rag": "pending",
                    "summary": "pending",
                    "plan": "pending",
                    "generate": "pending",
                },
            }

        # Determine overall status
        stages = state_data.get("stages", {})
        error_msg = state_data.get("error")

        if not session_dir_exists and any(
            status == "running" for status in stages.values()
        ):
            error_msg = error_msg or "Session files not found. Please re-upload."
            stages = {k: ("failed" if v == "running" else v) for k, v in stages.items()}
        if any(status == "failed" for status in stages.values()):
            overall_status = "failed"
        elif all(status == "completed" for status in stages.values()):
            overall_status = "completed"
        elif any(status == "running" for status in stages.values()):
            overall_status = "running"
        else:
            overall_status = "pending"

        return {
            "session_id": session_id,
            "status": overall_status,
            "stages": stages,
            "error": error_msg,
            "updated_at": state_data.get("updated_at"),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error getting status for session {session_id}: {e}", exc_info=True
        )
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/result/{session_id}")
async def get_result(session_id: str, user: Optional[dict] = Depends(get_current_user)):
    """Get the final result for a completed session"""
    try:
        _require_session_access(session_id, user)
        # Check if result is in cache
        if hasattr(app.state, "results") and session_id in app.state.results:
            result = app.state.results[session_id]

            if "error" in result:
                raise HTTPException(status_code=500, detail=result["error"])

            # Prepare response with output files
            output_files = result.get("output_files", [])

            # Find PDF file in output
            pdf_file = next(
                (f for f in output_files if f["filename"].endswith(".pdf")), None
            )
            # Find image files
            image_files = [
                f
                for f in output_files
                if f["filename"].endswith((".png", ".jpg", ".jpeg", ".webp"))
            ]

            # Get output_type from state
            session_dir = UPLOAD_DIR / session_id
            if not session_dir.exists():
                raise HTTPException(
                    status_code=404, detail=f"Session {session_id} not found"
                )
            doc_files = _list_supported_session_files(session_dir)
            if not doc_files:
                raise HTTPException(
                    status_code=400,
                    detail="No supported document files found for this session",
                )
            if len(doc_files) > 1:
                project_name = f"session_{session_id[:8]}"
            else:
                project_name = get_project_name(str(doc_files[0]))

            # Try to get output type from latest state for this session
            from paper2slides.core.paths import get_base_dir

            output_type = "slides"  # default
            base_dirs = [
                Path(get_base_dir(str(OUTPUT_DIR), project_name, content_type))
                for content_type in ["paper", "general"]
            ]
            state_data, _ = _find_latest_state_for_session(base_dirs, session_id)
            if state_data:
                output_type = state_data.get("config", {}).get("output_type", "slides")

            response_data = {
                "session_id": session_id,
                "slides": [
                    {
                        "title": f"Slide {i + 1}",
                        "image_url": f"/api/outputs/{session_id}/{img['relative_path']}",
                    }
                    for i, img in enumerate(image_files)
                ],
            }

            _attach_output_links(
                response_data, session_id, output_type, pdf_file, image_files
            )

            return JSONResponse(content=response_data)

        # Not in cache: try to reconstruct from output directory
        session_dir = UPLOAD_DIR / session_id
        if not session_dir.exists():
            raise HTTPException(
                status_code=404, detail=f"Session {session_id} not found"
            )

        doc_files = _list_supported_session_files(session_dir)
        if not doc_files:
            raise HTTPException(
                status_code=400,
                detail="No supported document files found for this session",
            )

        if len(doc_files) > 1:
            project_name = f"session_{session_id[:8]}"
        else:
            project_name = get_project_name(str(doc_files[0]))

        from paper2slides.core.paths import get_base_dir

        base_dirs = [
            Path(get_base_dir(str(OUTPUT_DIR), project_name, content_type))
            for content_type in ["paper", "general"]
        ]
        state_data, state_path = _find_latest_state_for_session(base_dirs, session_id)
        config_dir = state_path.parent if state_path else None

        if not config_dir or not config_dir.exists():
            return JSONResponse(
                status_code=202,
                content={"message": "Result not ready yet", "session_id": session_id},
            )

        # Find latest timestamped directory
        timestamp_dirs = sorted(
            [d for d in config_dir.iterdir() if d.is_dir()], reverse=True
        )
        if not timestamp_dirs:
            return JSONResponse(
                status_code=202,
                content={"message": "Result not ready yet", "session_id": session_id},
            )

        latest_output = timestamp_dirs[0]
        output_files = []
        for file_path in latest_output.iterdir():
            if file_path.is_file():
                try:
                    relative_path = str(file_path.relative_to(OUTPUT_DIR))
                except Exception:
                    continue
                output_files.append(
                    {
                        "filename": file_path.name,
                        "path": str(file_path),
                        "relative_path": relative_path,
                    }
                )

        if not output_files:
            return JSONResponse(
                status_code=202,
                content={"message": "Result not ready yet", "session_id": session_id},
            )

        output_type = (
            state_data.get("config", {}).get("output_type", "slides")
            if state_data
            else "slides"
        )
        pdf_file = next(
            (f for f in output_files if f["filename"].endswith(".pdf")), None
        )
        image_files = [
            f
            for f in output_files
            if f["filename"].endswith((".png", ".jpg", ".jpeg", ".webp"))
        ]

        response_data = {
            "session_id": session_id,
            "slides": [
                {
                    "title": f"Slide {i + 1}",
                    "image_url": f"/api/outputs/{session_id}/{img['relative_path']}",
                }
                for i, img in enumerate(image_files)
            ],
        }

        _attach_output_links(
            response_data, session_id, output_type, pdf_file, image_files
        )

        return JSONResponse(content=response_data)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error getting result for session {session_id}: {e}", exc_info=True
        )
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/uploads/{session_id}/{filename:path}")
async def get_uploaded_file(
    session_id: str, filename: str, user: Optional[dict] = Depends(get_current_user)
):
    session_dir = _require_session_access(session_id, user)
    file_path = (session_dir / filename).resolve()
    if not str(file_path).startswith(str(session_dir.resolve())):
        raise HTTPException(status_code=403, detail="Access denied")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path=str(file_path), filename=file_path.name)


@app.get("/api/outputs/{session_id}/{filepath:path}")
async def get_output_file(
    session_id: str, filepath: str, user: Optional[dict] = Depends(get_current_user)
):
    _require_session_access(session_id, user)
    file_path = (OUTPUT_DIR / filepath).resolve()
    if not str(file_path).startswith(str(OUTPUT_DIR.resolve())):
        raise HTTPException(status_code=403, detail="Access denied")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        content_disposition_type="inline",
    )


@app.get("/api/download/{session_id}/{filepath:path}")
async def download_file(
    session_id: str, filepath: str, user: Optional[dict] = Depends(get_current_user)
):
    _require_session_access(session_id, user)
    file_path = (OUTPUT_DIR / filepath).resolve()
    if not str(file_path).startswith(str(OUTPUT_DIR.resolve())):
        raise HTTPException(status_code=403, detail="Access denied")
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="application/octet-stream",
    )


if __name__ == "__main__":
    import uvicorn
    import sys

    # Allow port to be specified via command line argument
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001

    print("Starting Paper2Slides API server...")
    print(f"Upload directory: {UPLOAD_DIR.absolute()}")
    print(f"Output directory: {OUTPUT_DIR.absolute()}")
    print(f"Server running on http://0.0.0.0:{port}")

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        timeout_keep_alive=300,
        limit_concurrency=10,
        limit_max_requests=1000,
    )
