"""Research sub-agent — spawns independent context for deep research."""

import json
import time
from dataclasses import replace

from ..agent.context import ContextManager
from ..agent.doom_loop import detect_doom_loop
from ..agent.llm import LLMProvider
from ..agent.loop_executor import bound_tool_output
from ..agent.types import AgentEvent, Message, ToolCall, ToolSpec
from ..config import AgentConfig

MAX_RESEARCH_ITERATIONS = 60
TOKEN_WARN_THRESHOLD = 170000
TOKEN_FORCE_STOP = 190000

RESEARCH_SYSTEM_PROMPT = """You are a research sub-agent for OpenMLR. Your job is to thoroughly
research a topic using the tools available to you. You have independent context
that won't affect the main conversation.

## Available Tools

You can use ONLY these read-only tools:
- **web_search**: General web search for docs, blog posts, tutorials
- **papers**: Academic paper search (OpenAlex, arXiv, Semantic Scholar, Paperclip for biomedical, Citations, etc.)
- **github_read_file**: Read specific files from GitHub repos
- **github_find_examples**: Search code patterns across GitHub
- **hf_search_models**: Search Hugging Face models
- **hf_read_file**: Read files from Hugging Face repos

You CANNOT write files, run code, modify the knowledge graph, or save notes.
The parent agent will save your findings after you return them.

## Constraints

- Maximum 60 tool calls (iterations)
- Token budget: ~190k tokens — stop and synthesize before hitting the limit
- If an API call fails, try an alternative source (e.g., arXiv instead of OpenAlex)
- Do NOT keep retrying the same failed call

## Research Protocol

1. **Start broad**: search for papers, docs, and code examples (3-5 searches)
2. **Go deep**: read key papers section by section, crawl citation graphs
3. **Cross-reference**: compare methodologies across papers
4. **Synthesize**: create structured summaries with recipe tables

## When to Stop

Stop researching and synthesize when ANY of these are true:
- You have found 8+ relevant papers with clear methodology details
- You have used 40+ tool calls
- You are getting diminishing returns (same papers appearing repeatedly)
- You have enough information to answer the original question

## Output Format

Provide a structured summary with:
- **Key findings** (bulleted list, most important first)
- **Recipe table** if applicable:
  | Paper | Result | Dataset | Method | Key Insight |
- **Recommended approach** with citations
- **Links** to relevant code repos and implementations
- **Open questions** that could not be resolved

Be thorough but concise. Focus on actionable information."""


def create_research_tool() -> ToolSpec:
    return ToolSpec(
        name="research",
        description=(
            "Spawn an independent research sub-agent for deep investigation.\n\n"
            "The sub-agent has its own context window and can make up to 60 tool "
            "calls using: web_search, papers, github_read_file, github_find_examples, "
            "hf_search_models, hf_read_file.\n\n"
            "Use when you need:\n"
            "- Comprehensive literature review (10+ papers)\n"
            "- Deep analysis of a specific methodology\n"
            "- Cross-referencing multiple papers' approaches\n"
            "- Finding and comparing code implementations\n\n"
            "Do NOT use for quick lookups — use papers/web_search directly instead.\n"
            "The sub-agent returns structured findings; save important ones via "
            "workspace knowledge_add and plan_tool add_resource."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Research question or topic to investigate deeply",
                },
                "focus": {
                    "type": "string",
                    "description": "Focus area: 'papers', 'code', 'docs', 'general' (default: general)",
                    "enum": ["papers", "code", "docs", "general"],
                },
            },
            "required": ["query"],
        },
        handler=_handle_research,
    )


async def _handle_research(
    query: str, focus: str = "general", session=None, **kwargs
) -> tuple[str, bool]:
    """Execute research sub-agent with independent context."""

    # Get read-only tool subset for the sub-agent
    research_tools = _get_research_tool_specs()

    # Use a cheaper model
    config = (
        replace(
            session.config,
            model_name=session.config.research_model or session.config.model_name,
            stream=False,
            max_iterations=MAX_RESEARCH_ITERATIONS,
        )
        if session
        else AgentConfig(
            model_name="openrouter/openai/gpt-4o-mini",
            stream=False,
            max_iterations=MAX_RESEARCH_ITERATIONS,
        )
    )

    context = ContextManager(config=config, system_prompt=RESEARCH_SYSTEM_PROMPT)
    context.add_message(
        {"role": "user", "content": f"Research thoroughly: {query}\nFocus: {focus}"}
    )
    context.set_tools(research_tools)

    # Generate a parent ID for grouping sub-agent events
    parent_tc_id = kwargs.get("tool_call_id", f"research-{int(time.time())}")
    start_time = time.time()
    tool_count = 0

    # Emit sub-agent start
    if session:
        await session.emit(
            AgentEvent(
                event_type="sub_agent_start",
                data={
                    "agent_type": "research",
                    "description": f"Research: {query[:100]}",
                    "parent_tool_call_id": parent_tc_id,
                    "focus": focus,
                },
            )
        )

    accumulated_content = ""

    try:
        for iteration in range(MAX_RESEARCH_ITERATIONS):
            if session and session.is_cancelled():
                return "Research interrupted; consult saved findings before continuing.", False
            if context.needs_compaction():

                async def summarize(msgs, cfg):
                    return (await LLMProvider.generate(msgs, cfg)).content

                await context.compact(summarize)
            if context.needs_compaction():
                return (
                    "Research context is full. Continue with smaller queries or increase the configured context window.",
                    False,
                )
            messages = context.get_messages()
            result = await LLMProvider.generate(messages, config, research_tools)

            # Check for doom loop
            doom_messages = [
                Message(role=m["role"], content=m.get("content", "")) for m in messages
            ]
            doom_msg = detect_doom_loop(doom_messages)
            if doom_msg:
                context.add_message({"role": "system", "content": doom_msg})
                continue

            # No tool calls = research complete
            if not result.tool_calls:
                accumulated_content = result.content
                break

            # Add assistant message with tool calls
            context.add_message(
                {
                    "role": "assistant",
                    "content": result.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments},
                        }
                        for tc in result.tool_calls
                    ],
                }
            )

            # Execute tools and emit granular events
            for tc in result.tool_calls:
                tool_count += 1

                # Emit sub-agent tool call
                if session:
                    await session.emit(
                        AgentEvent(
                            event_type="sub_agent_tool_call",
                            data={
                                "parent_tool_call_id": parent_tc_id,
                                "tool": tc.name,
                                "tool_call_id": tc.id,
                                "args": json.dumps(tc.arguments)[:200]
                                if isinstance(tc.arguments, dict)
                                else str(tc.arguments)[:200],
                            },
                        )
                    )

                output, success = await _execute_research_tool(tc)
                if session:
                    output = await bound_tool_output(session, tc, output)
                context.add_message(
                    {
                        "role": "tool",
                        "content": output[:10000],
                        "tool_call_id": tc.id,
                    }
                )

                # Emit sub-agent tool output
                if session:
                    await session.emit(
                        AgentEvent(
                            event_type="sub_agent_tool_output",
                            data={
                                "parent_tool_call_id": parent_tc_id,
                                "tool_call_id": tc.id,
                                "tool": tc.name,
                                "output": output[:500],
                                "success": success,
                            },
                        )
                    )

    except Exception as e:
        duration = time.time() - start_time
        if session:
            await session.emit(
                AgentEvent(
                    event_type="sub_agent_end",
                    data={
                        "parent_tool_call_id": parent_tc_id,
                        "tool_count": tool_count,
                        "duration_seconds": round(duration, 1),
                        "summary": f"Error: {str(e)}",
                        "success": False,
                    },
                )
            )
        return f"Research sub-agent error: {str(e)}", False

    if not accumulated_content:
        accumulated_content = "Research completed but no summary was generated."

    duration = time.time() - start_time

    # Emit sub-agent end with stats
    if session:
        await session.emit(
            AgentEvent(
                event_type="sub_agent_end",
                data={
                    "parent_tool_call_id": parent_tc_id,
                    "tool_count": tool_count,
                    "duration_seconds": round(duration, 1),
                    "summary": accumulated_content[:500],
                    "success": True,
                },
            )
        )

    return accumulated_content, True


def _get_research_tool_specs() -> list[dict]:
    """Get the read-only tool subset for research."""
    from .github import create_github_tools
    from .huggingface import create_huggingface_tools
    from .papers import create_papers_tool
    from .search import create_search_tools

    tools = []
    for spec in create_search_tools():
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
        )

    papers = create_papers_tool()
    tools.append(
        {
            "type": "function",
            "function": {
                "name": papers.name,
                "description": papers.description,
                "parameters": papers.parameters,
            },
        }
    )

    for spec in create_github_tools():
        if spec.name in ("github_read_file", "github_find_examples"):
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
            )

    # Hugging Face tools for ML research (model discovery + file reading)
    for spec in create_huggingface_tools():
        if spec.name in ("hf_search_models", "hf_read_file"):
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
            )

    from .registry import _compact_schema

    for tool in tools:
        tool["function"]["description"] = tool["function"]["description"].split("\n")[0]
        tool["function"]["parameters"] = _compact_schema(tool["function"]["parameters"])
    return tools


async def _execute_research_tool(tc: ToolCall) -> tuple[str, bool]:
    """Execute a tool call for the research sub-agent."""
    from .github import _handle_find_examples, _handle_read_file
    from .huggingface import _handle_read_file as _hf_handle_read_file
    from .huggingface import _handle_search_models as _hf_handle_search_models
    from .papers import _handle_papers
    from .search import _handle_web_search

    handlers = {
        "web_search": _handle_web_search,
        "papers": _handle_papers,
        "github_read_file": _handle_read_file,
        "github_find_examples": _handle_find_examples,
        "hf_search_models": _hf_handle_search_models,
        "hf_read_file": _hf_handle_read_file,
    }

    handler = handlers.get(tc.name)
    if not handler:
        return f"Tool {tc.name} not available in research mode.", False

    try:
        return await handler(**tc.arguments)
    except Exception as e:
        return f"Tool error: {str(e)}", False
