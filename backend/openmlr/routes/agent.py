"""Agent routes — conversations, messages, SSE, undo, compact."""

import asyncio
import logging
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("openmlr.routes")

from ..agent.types import AgentEvent
from ..db import operations as ops
from ..db.engine import get_db
from ..db.models import User
from ..dependencies import get_current_user
from ..models import ApprovalRequest, ConversationCreate, MessageSend, ModelSwitch

router = APIRouter(prefix="/api", tags=["agent"])

# Default conversation title — used as sentinel to detect untitled conversations
_DEFAULT_TITLE = "New conversation"

# Regex for stripping control characters from mention values (prompt injection defense)
_MENTION_SANITIZE_RE = re.compile(r"[`\x00-\x1f]")


def _sm(request: Request):
    return request.app.state.session_manager


def _bus(request: Request):
    return request.app.state.event_bus


# ── SSE Events ───────────────────────────────────────────


@router.get("/events")
async def events(
    request: Request,
    token: str | None = None,
    conv_id: str | None = None,
    project_id: str | None = None,
    last_event_id: int | None = None,
):
    """SSE event stream with channel scoping and replay buffer support."""
    if token:
        from ..auth.security import decode_access_token

        payload = decode_access_token(token)
        if not payload:
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=401, content={"error": "Invalid token"})

    # Check for Last-Event-ID header if query param not provided
    if last_event_id is None:
        header_last_id = request.headers.get("Last-Event-ID")
        if header_last_id and header_last_id.isdigit():
            last_event_id = int(header_last_id)

    event_bus = _bus(request)
    queue = event_bus.subscribe(
        conv_id=conv_id,
        project_id=project_id,
        last_event_id=last_event_id,
    )
    logger.info("SSE client connected (subscribers: %d)", event_bus.subscriber_count)

    from ..services.event_bus import sse_generator

    async def _wrapped_stream():
        try:
            async for chunk in sse_generator(queue):
                yield chunk
        finally:
            event_bus.unsubscribe(queue)
            logger.info("SSE client disconnected (subscribers: %d)", event_bus.subscriber_count)

    return StreamingResponse(
        _wrapped_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # disable nginx buffering if behind proxy
        },
    )


@router.get("/events/stats")
async def events_stats(request: Request):
    """Return runtime event bus metrics and buffer status."""
    event_bus = _bus(request)
    return event_bus.get_metrics()


@router.get("/events/test")
async def events_test(request: Request):
    """Test SSE endpoint — sends 3 events then closes. Use to verify SSE works."""
    import json

    async def _test_stream():
        for i in range(3):
            yield f"data: {json.dumps({'event_type': 'test', 'data': {'n': i}})}\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(
        _test_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Conversations ────────────────────────────────────────


@router.get("/conversations")
async def list_conversations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Clean up orphan conversations (no project) on every list call.
    # This handles the migration from pre-project-required era.
    await ops.delete_orphan_conversations(db, user.id)
    convs = await ops.get_conversations(db, user.id)
    return {"conversations": [_conv_dict(c) for c in convs]}


@router.get("/conversations/search")
async def search_conversations(
    q: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    project_uuid: str | None = None,
    limit: int = 20,
):
    """Full-text search across conversation messages."""
    if not q or not q.strip():
        return {"results": []}

    project_id = None
    if project_uuid:
        project = await ops.get_project_by_uuid(db, project_uuid, user.id)
        if project:
            project_id = project.id

    try:
        results = await ops.search_conversations(
            db, user.id, q.strip(), project_id=project_id, limit=min(limit, 50)
        )
        return {"results": results}
    except Exception as e:
        logger.warning(f"Conversation search failed: {e}")
        return {"results": [], "error": str(e)}


@router.post("/conversations")
async def create_conversation(
    body: ConversationCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Conversations must belong to a project
    project_id = None
    if body.project_uuid:
        project = await ops.get_project_by_uuid(db, body.project_uuid, user.id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        project_id = project.id

    conv = await ops.create_conversation(
        db,
        user.id,
        title=body.title,
        model=body.model,
        mode=body.mode,
        project_id=project_id,
    )
    _sm(request).current_conversation_id = conv.id
    return {"conversation": _conv_dict(conv)}


@router.get("/conversations/{uuid}")
async def get_conversation(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conv = await _get_conv_or_404(db, uuid, user.id)
    msgs = await ops.get_messages(db, conv.id)

    # Re-generate title if still the default and has messages
    if conv.title == _DEFAULT_TITLE and msgs:
        msg_dicts = [_msg_dict(m) for m in msgs]
        _task = asyncio.create_task(
            _auto_title(_sm(request), _bus(request), db, conv.id, conv.uuid, msg_dicts)
        )

    # Fetch persisted tasks and resources
    tasks = await ops.get_conversation_tasks(db, conv.id)
    resources = await ops.get_conversation_resources(db, conv.id)

    return {
        "conversation": _conv_dict(conv),
        "messages": [_msg_dict(m) for m in msgs],
        "tasks": [{"title": t.title, "status": t.status} for t in tasks],
        "resources": [
            {"title": r.title, "url": r.url or "", "type": r.type, "id": r.resource_id}
            for r in resources
        ],
    }


@router.delete("/conversations/{uuid}")
async def delete_conversation(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conv = await _get_conv_or_404(db, uuid, user.id)

    # Cancel any running background jobs for this conversation
    try:
        from ..services.job_manager import get_job_manager

        job_manager = get_job_manager()
        active_jobs = await job_manager.get_active_jobs(db, conv.id)
        for job_info in active_jobs:
            await job_manager.cancel_job(db, job_info["job_id"])
    except Exception:
        pass

    # Cancel in-process session (cancels agent loop, pending questions, sandbox)
    await _sm(request).remove_session(conv.id)

    # Broadcast interrupted so frontend stops any spinners for this conversation
    await _bus(request).broadcast(
        AgentEvent(event_type="interrupted", data={"conversation_uuid": conv.uuid})
    )

    await ops.delete_conversation(db, conv.id)
    return {"ok": True}


@router.post("/conversations/{uuid}/switch")
async def switch_conversation(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conv = await _get_conv_or_404(db, uuid, user.id)
    sm = _sm(request)
    msg_dicts = await _load_messages(db, conv.id)

    # Get user's default model if conversation has none
    user_agent_settings = await ops.get_user_agent_settings(db, user.id)
    effective_model = conv.model or user_agent_settings.get("default_model")

    active = await sm.get_or_create_session(
        conv.id,
        conv.uuid,
        model=effective_model,
        mode=conv.mode or "general",
        existing_messages=msg_dicts,
        username=user.display_name or user.username,
        user_id=user.id,
        db=db,
    )
    sm.current_conversation_id = conv.id

    await _bus(request).broadcast(
        AgentEvent(event_type="model_info", data={"model": active.session.config.model_name})
    )
    return {"ok": True}


# ── Per-Conversation Compute ─────────────────────────────


@router.get("/conversations/{uuid}/compute")
async def get_conversation_compute(
    uuid: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the active compute node for a conversation."""
    conv = await _get_conv_or_404(db, uuid, user.id)

    # Check conversation override first
    if conv.extra and conv.extra.get("compute_node_id"):
        node = await ops.get_compute_node_by_id(db, conv.extra["compute_node_id"], user.id)
        if node:
            return {
                "node": {
                    "id": node.id,
                    "name": node.name,
                    "type": node.type,
                },
                "source": "conversation",
            }

    # Fall back to user's default
    default_node = await ops.get_default_compute_node(db, user.id)
    if default_node:
        return {
            "node": {
                "id": default_node.id,
                "name": default_node.name,
                "type": default_node.type,
            },
            "source": "default",
        }

    return {"node": None, "source": None}


@router.post("/conversations/{uuid}/compute")
async def set_conversation_compute(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bind a compute node to a conversation."""
    body = await request.json()
    node_id = body.get("node_id")

    conv = await _get_conv_or_404(db, uuid, user.id)

    if node_id is None:
        # Clear override
        extra = conv.extra or {}
        extra.pop("compute_node_id", None)
        extra.pop("compute_node_name", None)
        await ops.update_conversation_extra(db, conv.id, extra)
        return {"ok": True, "node": None}

    # Validate node exists and belongs to user
    node = await ops.get_compute_node_by_id(db, node_id, user.id)
    if not node:
        raise HTTPException(status_code=404, detail="Compute node not found")

    extra = conv.extra or {}
    extra["compute_node_id"] = node.id
    extra["compute_node_name"] = node.name
    await ops.update_conversation_extra(db, conv.id, extra)

    # Update active session if it exists — must rebuild tool_router
    # since sandbox tools capture sandbox_manager in closures
    sm = _sm(request)
    active = sm.get_session(conv.id)
    if active:
        from ..compute import WorkspaceManager
        from ..sandbox.manager import SandboxManager
        from ..tools.registry import create_tool_router

        workspace_manager = WorkspaceManager()
        sandbox_manager = SandboxManager(
            workspace_manager=workspace_manager,
            conversation_uuid=conv.uuid,
        )
        await sandbox_manager.create(node.type, node.config)
        # Destroy old sandbox
        try:
            await active.sandbox_manager.destroy()
        except Exception:
            pass
        active.sandbox_manager = sandbox_manager
        # Rebuild tool router with new sandbox_manager
        active.tool_router = create_tool_router(sandbox_manager)
        active.tool_router.set_context(user_id=user.id, db=db)

    return {
        "ok": True,
        "node": {
            "id": node.id,
            "name": node.name,
            "type": node.type,
        },
    }


@router.delete("/conversations/{uuid}/compute")
async def clear_conversation_compute(
    uuid: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Clear the compute override for a conversation (falls back to default)."""
    conv = await _get_conv_or_404(db, uuid, user.id)

    extra = conv.extra or {}
    extra.pop("compute_node_id", None)
    extra.pop("compute_node_name", None)
    await ops.update_conversation_extra(db, conv.id, extra)

    return {"ok": True}


# ── Messaging ────────────────────────────────────────────


# In-memory set of recently seen request IDs (with TTL-based eviction)
_recent_request_ids: dict[str, float] = {}
_REQUEST_ID_TTL = 30.0  # seconds


def _check_and_record_request_id(request_id: str | None) -> bool:
    """Return True if this request_id is a duplicate. Records new IDs."""
    import time

    if not request_id:
        return False  # No idempotency key — allow through

    now = time.monotonic()

    # Evict expired entries (keep the dict small)
    expired = [k for k, t in _recent_request_ids.items() if now - t > _REQUEST_ID_TTL]
    for k in expired:
        _recent_request_ids.pop(k, None)

    if request_id in _recent_request_ids:
        return True  # Duplicate

    _recent_request_ids[request_id] = now
    return False


@router.post("/message")
async def send_message(
    body: MessageSend,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from ..services.job_manager import USE_BACKGROUND_JOBS, get_job_manager

    # Reject duplicate requests (idempotency guard)
    if _check_and_record_request_id(body.request_id):
        return {"ok": True, "duplicate": True}

    sm = _sm(request)
    event_bus = _bus(request)
    job_manager = get_job_manager()

    # Load user's agent settings (default_model, research_model, etc.)
    user_agent_settings = await ops.get_user_agent_settings(db, user.id)
    user_default_model = user_agent_settings.get("default_model")

    if not sm.current_conversation_id:
        raise HTTPException(
            status_code=400,
            detail="No active conversation. Create a conversation first.",
        )

    conv = await ops.get_conversation_by_id(db, sm.current_conversation_id)
    if not conv:
        raise HTTPException(status_code=400, detail="No active conversation")

    # If conversation has no model, use user's default
    effective_model = conv.model or user_default_model

    # Enrich message with @ mention reference hints
    enriched_message = _enrich_with_mentions(body.message, body.mentions)

    # Title generation after 3rd user message (if not already titled)
    user_count = (conv.user_message_count or 0) + 1

    # If background jobs are enabled, use Celery
    if USE_BACKGROUND_JOBS:
        job = await job_manager.create_job(
            db=db,
            conversation_id=conv.id,
            user_id=user.id,
            message=enriched_message,
            mode=body.mode,
            model=effective_model,
            uuid=conv.uuid,
        )

        # Title generation (still async in web process for now)
        if user_count == 3 and conv.title == _DEFAULT_TITLE:
            msg_dicts = await _load_messages(db, conv.id)
            _task = asyncio.create_task(
                _auto_title(sm, event_bus, db, conv.id, conv.uuid, msg_dicts)
            )

        return {"ok": True, "job_id": job.job_id if job else None, "background": True}

    # Synchronous processing (original flow)
    # Persist original message to DB (without enrichment clutter)
    await ops.add_message(db, conv.id, "user", body.message)
    await ops.increment_user_message_count(db, conv.id)

    # Only load history when creating a NEW session.
    # Exclude the user message we just saved — _run_agent will add it to context.
    session_is_new = sm.get_session(conv.id) is None
    if session_is_new:
        all_msgs = await _load_messages(db, conv.id)
        # Remove the last user message (the one we just saved) — loop adds it
        history = all_msgs[:-1] if all_msgs and all_msgs[-1].get("role") == "user" else all_msgs
    else:
        history = None

    active = await sm.get_or_create_session(
        conv.id,
        conv.uuid,
        model=effective_model,
        mode=conv.mode or "general",
        existing_messages=history,
        username=user.display_name or user.username,
        user_id=user.id,
        db=db,
    )

    # Wire DB persistence once per session
    if not active._persist_wired:
        _wire_persistence(active, db, conv.id)
        active._persist_wired = True

    _task = asyncio.create_task(sm.process_message(conv.id, enriched_message, mode=body.mode))

    if user_count == 3 and conv.title == _DEFAULT_TITLE:
        msg_dicts = await _load_messages(db, conv.id)
        _task = asyncio.create_task(_auto_title(sm, event_bus, db, conv.id, conv.uuid, msg_dicts))

    return {"ok": True, "background": False}


# ── Agent controls ───────────────────────────────────────


@router.get("/jobs/{job_id}")
async def get_job_status(
    job_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the status of a background job."""
    from ..services.job_manager import get_job_manager

    job_manager = get_job_manager()
    status = await job_manager.get_job_status(db, job_id)
    if not status:
        raise HTTPException(status_code=404, detail="Job not found")
    return status


@router.get("/conversations/{uuid}/jobs")
async def get_conversation_jobs(
    uuid: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get all active jobs for a conversation."""
    from ..services.job_manager import get_job_manager

    conv = await _get_conv_or_404(db, uuid, user.id)
    job_manager = get_job_manager()
    jobs = await job_manager.get_active_jobs(db, conv.id)
    return {"jobs": jobs}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a queued job."""
    from ..services.job_manager import get_job_manager

    job_manager = get_job_manager()
    success = await job_manager.cancel_job(db, job_id)
    if not success:
        raise HTTPException(
            status_code=400, detail="Cannot cancel job (may be running or completed)"
        )
    return {"ok": True}


@router.get("/reports/{report_id}")
async def get_report(
    report_id: str,
    user: User = Depends(get_current_user),
):
    """Get a completion report by ID."""
    from ..tools.plan import get_report_content

    content = await get_report_content(report_id)
    if not content:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"report_id": report_id, "content": content}


@router.post("/answers")
async def submit_answers(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Submit answers to structured questions from ask_user tool."""
    body = await request.json()
    answers = body.get("answers", {})  # {question_id: selected_label}

    # Try in-process session first (inline mode)
    active = _sm(request).get_current_session()
    if active and hasattr(active.session, "pending_answers") and active.session.pending_answers:
        if not active.session.pending_answers.done():
            active.session.pending_answers.set_result(answers)
            return {"ok": True}

    # Publish to Redis for background job workers
    try:
        from ..services.redis_pubsub import publish_answers

        sm = _sm(request)
        if sm.current_conversation_id:
            await publish_answers(sm.current_conversation_id, answers)
    except Exception as e:
        logger.warning(f"Failed to relay answers via Redis: {e}")

    return {"ok": True}


@router.post("/interrupt")
async def interrupt(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel the current agent turn (in-process and background workers)."""
    sm = _sm(request)

    # 1. Cancel the in-process session (works for inline / non-Celery mode)
    active = sm.get_current_session()
    if active:
        active.session.cancel()

    # 2. For background Celery workers: relay interrupt via Redis + revoke task
    conv_id = sm.current_conversation_id
    if conv_id:
        from ..services.redis_pubsub import publish_interrupt

        await publish_interrupt(conv_id)

        # Also try to revoke active Celery tasks for this conversation
        try:
            from ..services.job_manager import USE_BACKGROUND_JOBS, get_job_manager

            if USE_BACKGROUND_JOBS:
                job_manager = get_job_manager()
                active_jobs = await job_manager.get_active_jobs(db, conv_id)
                for job_info in active_jobs:
                    jid = job_info["job_id"]
                    # Revoke with SIGTERM so the worker process is interrupted
                    if job_manager.celery_app:
                        job_manager.celery_app.control.revoke(jid, terminate=True, signal="SIGTERM")
                        logger.info(f"Revoked Celery task {jid} for conversation {conv_id}")
                    # Mark the job as cancelled in DB
                    await ops.update_job_status(db, jid, "cancelled")
        except Exception as e:
            logger.warning(f"Failed to revoke background jobs: {e}")

    await _bus(request).broadcast(AgentEvent(event_type="interrupted"))
    return {"ok": True}


@router.post("/approval")
async def submit_approval(
    body: ApprovalRequest,
    request: Request,
    user: User = Depends(get_current_user),
):
    active = _sm(request).get_current_session()
    if active and active.session.pending_approval:
        from ..agent.loop import _handle_approval

        _task = asyncio.create_task(
            _handle_approval(active.session, active.tool_router, body.approvals)
        )
    return {"ok": True}


@router.post("/todo-approval")
async def submit_todo_approval(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
):
    """Submit approval/rejection for proposed TODO list changes."""
    body = await request.json()
    approved = body.get("approved", False)
    tasks = body.get("tasks")  # optional modified task list

    result = {"approved": approved, "tasks": tasks}

    # Try in-process session first (inline mode)
    active = _sm(request).get_current_session()
    if (
        active
        and hasattr(active.session, "pending_todo_approval")
        and active.session.pending_todo_approval
        and not active.session.pending_todo_approval.done()
    ):
        active.session.pending_todo_approval.set_result(result)
        return {"ok": True}

    # Publish to Redis for background job workers
    try:
        from ..services.redis_pubsub import publish_todo_approval

        sm = _sm(request)
        if sm.current_conversation_id:
            await publish_todo_approval(sm.current_conversation_id, result)
    except Exception as e:
        logger.warning(f"Failed to relay todo approval via Redis: {e}")

    return {"ok": True}


@router.post("/undo")
async def undo(request: Request, user: User = Depends(get_current_user)):
    active = _sm(request).get_current_session()
    if active:
        from ..agent.loop import _undo

        await _undo(active.session)
    return {"ok": True}


@router.post("/compact")
async def compact(request: Request, user: User = Depends(get_current_user)):
    active = _sm(request).get_current_session()
    if active:
        from ..agent.loop import _compact

        await _compact(active.session)
    return {"ok": True}


@router.post("/model")
async def switch_model(
    body: ModelSwitch,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    active = _sm(request).get_current_session()
    if active:
        active.session.update_model(body.model)
        await ops.update_conversation_model(db, active.conversation_id, body.model)

    # Persist as the user's sticky default model
    await ops.set_user_setting(db, user.id, "agent", "default_model", body.model)

    # Update recent models list (max 10, deduplicated, most recent first)
    agent_settings = await ops.get_user_agent_settings(db, user.id)
    recent = agent_settings.get("recent_models", [])
    if not isinstance(recent, list):
        recent = []
    # Remove existing entry and prepend
    recent = [m for m in recent if m != body.model]
    recent.insert(0, body.model)
    recent = recent[:10]
    await ops.set_user_setting(db, user.id, "agent", "recent_models", recent)

    await _bus(request).broadcast(AgentEvent(event_type="model_info", data={"model": body.model}))
    return {"ok": True}


# ── Helpers ──────────────────────────────────────────────


async def _get_conv_or_404(db, uuid: str, user_id: int):
    conv = await ops.get_conversation_by_uuid(db, uuid)
    if not conv or conv.user_id != user_id:
        raise HTTPException(status_code=404, detail="Not found")
    return conv


async def _load_messages(db, conv_id: int) -> list[dict]:
    msgs = await ops.get_messages(db, conv_id)
    from ..agent.context import restore_history

    return restore_history(msgs)


def _conv_dict(c) -> dict:
    return {
        "id": c.id,
        "uuid": c.uuid,
        "title": c.title,
        "model": c.model,
        "mode": c.mode,
        "user_message_count": c.user_message_count,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _sanitize_mention_value(v: str) -> str:
    """Strip control characters and cap length to prevent prompt injection."""
    v = v[:256]
    return _MENTION_SANITIZE_RE.sub("", v)


def _enrich_with_mentions(message: str, mentions: list | None) -> str:
    """Prepend resource-reference hints for @ mentions.

    Mentions are lightweight pointers — the agent is expected to use its
    tools (``read``, ``inspect_files``, MCP tools) to interact with them.
    """
    if not mentions:
        return message

    refs: list[str] = []
    for m in mentions:
        safe_value = _sanitize_mention_value(m.value)
        if m.type == "file":
            path = safe_value.rstrip("/")
            if m.value.endswith("/"):
                refs.append(
                    f"- Directory {path}/ — list its contents with read or use "
                    f"inspect_files to inspect relevant files."
                )
            else:
                refs.append(f"- File {path} — use read to inspect this file.")
        elif m.type == "server":
            refs.append(f"- MCP Server {safe_value} — use tools provided by this server.")

    if not refs:
        return message

    hint = (
        "[The user referenced these resources — use the appropriate tools "
        "to interact with them before responding:]\n" + "\n".join(refs)
    )
    return hint + "\n\n" + message


def _msg_dict(m) -> dict:
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "metadata": m.meta,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _wire_persistence(active, db, conv_id: int):
    async def _persist(event: AgentEvent):
        try:
            if (
                event.event_type == "assistant_message"
                and event.data
                and (event.data.get("content") or event.data.get("tool_calls"))
            ):
                await ops.add_message(
                    db,
                    conv_id,
                    "assistant",
                    event.data.get("content", ""),
                    {"tool_calls": event.data.get("tool_calls", [])},
                )
            elif event.event_type == "tool_output" and event.data:
                await ops.add_message(
                    db,
                    conv_id,
                    "tool",
                    event.data.get("output", ""),
                    {
                        "tool": event.data.get("tool"),
                        "tool_call_id": event.data.get("tool_call_id"),
                        "success": event.data.get("success"),
                    },
                )
        except Exception:
            logger.exception("Failed to persist message to DB (event_type=%s)", event.event_type)

    active.session.on_event(_persist)


async def _auto_title(sm, event_bus, db, conv_id, uuid, messages):
    """Generate a title for the conversation using LLM."""
    from ..agent.llm import LLMProvider
    from ..config import apply_user_settings, load_config

    try:
        # Try session-based generation first
        title = await sm.generate_title(conv_id, messages)

        # Fallback: generate without session using cheap model
        if not title and messages:
            conv = await ops.get_conversation_by_id(db, conv_id)
            config = load_config()
            if conv:
                if conv.model:
                    config.model_name = conv.model
                apply_user_settings(config, await ops.get_all_settings(db, conv.user_id))
            title = await LLMProvider.generate_title(messages, config)

        if title:
            # Re-check the current title to avoid overwriting a title
            # that was already set by another trigger (e.g. page refresh).
            current_conv = await ops.get_conversation_by_id(db, conv_id)
            if current_conv and current_conv.title != _DEFAULT_TITLE:
                logger.debug(f"Skipping title update for conv {conv_id}: already titled")
                return

            await ops.update_conversation_title(db, conv_id, title)
            await event_bus.broadcast(
                AgentEvent(event_type="conversation_updated", data={"uuid": uuid, "title": title})
            )
            logger.debug(f"Generated title for conv {conv_id}: {title}")
    except Exception as e:
        logger.warning(f"Failed to generate title for conv {conv_id}: {e}")
