"""Tool execution and streaming LLM helper functions for the agent loop."""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import AgentConfig, get_context_window
from .context import estimate_tokens, truncate_text
from .llm import LLMProvider
from .ml_debugger import diagnose_ml_error
from .session import Session
from .types import AgentEvent, LLMResult, ThinkingChunk, ToolCall


async def stream_llm_call(
    session: Session,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> LLMResult | None:
    """Execute a streaming LLM call, emitting chunks to SSE."""
    content_buffer = ""
    tool_calls: list[ToolCall] = []
    usage_data = None
    finish_reason = "stop"
    thinking_started: float | None = None
    was_thinking = False

    async for chunk in LLMProvider.generate_stream(messages, session.config, tools):
        if session.is_cancelled():
            return None

        if isinstance(chunk, ThinkingChunk):
            if thinking_started is None:
                thinking_started = time.time()
            was_thinking = True
            await session.emit(
                AgentEvent(
                    event_type="thinking_chunk",
                    data={"chunk": chunk.text},
                )
            )
        elif isinstance(chunk, str):
            if was_thinking:
                duration = time.time() - thinking_started if thinking_started else 0
                await session.emit(
                    AgentEvent(
                        event_type="thinking_end",
                        data={"duration_seconds": round(duration, 1)},
                    )
                )
                was_thinking = False
            content_buffer += chunk
            await session.emit(
                AgentEvent(
                    event_type="assistant_chunk",
                    data={"chunk": chunk},
                )
            )
        elif isinstance(chunk, ToolCall):
            if was_thinking:
                duration = time.time() - thinking_started if thinking_started else 0
                await session.emit(
                    AgentEvent(
                        event_type="thinking_end",
                        data={"duration_seconds": round(duration, 1)},
                    )
                )
                was_thinking = False
            tool_calls.append(chunk)
            await session.emit(
                AgentEvent(
                    event_type="tool_call",
                    data={
                        "id": chunk.id,
                        "tool": chunk.name,
                        "arguments": json.dumps(chunk.arguments)
                        if isinstance(chunk.arguments, dict)
                        else str(chunk.arguments),
                    },
                )
            )
        elif isinstance(chunk, dict) and chunk.get("event") == "finish":
            finish_reason = chunk.get("reason", "stop")
        elif isinstance(chunk, dict) and chunk.get("event") == "usage":
            usage_data = chunk.get("usage")

    if was_thinking and thinking_started:
        duration = time.time() - thinking_started
        await session.emit(
            AgentEvent(
                event_type="thinking_end",
                data={"duration_seconds": round(duration, 1)},
            )
        )

    if content_buffer or tool_calls:
        await session.emit(AgentEvent(event_type="assistant_stream_end"))

    return LLMResult(
        content=content_buffer,
        tool_calls=tool_calls,
        finish_reason="tool_calls" if tool_calls and finish_reason != "length" else finish_reason,
        usage=usage_data,
    )


async def non_stream_llm_call(
    session: Session,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> LLMResult | None:
    """Execute a non-streaming LLM call."""
    result = await LLMProvider.generate(messages, session.config, tools)

    if result.content:
        await session.emit(
            AgentEvent(
                event_type="assistant_chunk",
                data={"chunk": result.content},
            )
        )
        await session.emit(AgentEvent(event_type="assistant_stream_end"))

    for tc in result.tool_calls:
        await session.emit(
            AgentEvent(
                event_type="tool_call",
                data={
                    "id": tc.id,
                    "tool": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            )
        )

    return result


async def execute_tool(
    session: Session,
    tool_router: Any,
    tool_call: ToolCall,
) -> tuple[str, bool]:
    """Execute a single tool call and emit lifecycle events, enriching ML errors with self-healing guidance."""
    await session.emit(
        AgentEvent(
            event_type="tool_state_change",
            data={"tool_call_id": tool_call.id, "state": "running"},
        )
    )

    try:
        output, success = await tool_router.call_tool(
            tool_call.name, tool_call.arguments, session=session
        )
        if output:
            diag = diagnose_ml_error(output)
            if diag and diag.remedy_prompt:
                output = f"{output}\n\n{diag.remedy_prompt}"
        return await bound_tool_output(session, tool_call, output), success
    except Exception as e:
        err_msg = f"Tool execution error: {str(e)}"
        diag = diagnose_ml_error(err_msg)
        if diag and diag.remedy_prompt:
            err_msg = f"{err_msg}\n\n{diag.remedy_prompt}"
        return err_msg, False
    finally:
        await session.emit(
            AgentEvent(
                event_type="tool_state_change",
                data={"tool_call_id": tool_call.id, "state": "done"},
            )
        )


async def compact_llm_call(messages: list[dict[str, Any]], config: AgentConfig) -> str:
    """Helper: make an LLM call for context compaction."""
    result = await LLMProvider.generate(messages, config)
    return result.content or ""


async def bound_tool_output(session: Session, tool_call: ToolCall, output: str) -> str:
    """Persist full evidence while keeping each tool result useful in a small context."""
    budget = min(4096, get_context_window(session.config) // 6)
    if estimate_tokens(output) <= budget:
        return output
    location = ""
    if session.workspace_path:
        name = re.sub(r"[^A-Za-z0-9_-]", "_", tool_call.name)[:50]
        relative = f"research/tool_results/{name}-{uuid4().hex[:12]}.txt"
        target = Path(session.workspace_path) / relative

        def save():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(output, encoding="utf-8")

        try:
            await asyncio.to_thread(save)
            location = (
                f" Full output saved to {relative}; use read with offset/limit for more evidence."
            )
            await session.emit(
                AgentEvent(event_type="workspace_files_changed", data={"path": relative})
            )
        except OSError:
            location = " Full output could not be saved; repeat the query with a smaller limit before relying on omitted evidence."
    else:
        location = " Repeat the query with a smaller limit to inspect omitted evidence."
    return truncate_text(output, budget - 100) + "\n[Output excerpt." + location + "]"
