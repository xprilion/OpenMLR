"""Regression coverage for local research, context integrity, and manuscript quality."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openmlr.agent.context import ContextManager, restore_history
from openmlr.agent.llm import LLMProvider
from openmlr.agent.loop import run_agent_turn
from openmlr.agent.session import Session
from openmlr.agent.types import LLMResult, Message, ToolCall, ToolSpec
from openmlr.config import AgentConfig, apply_user_settings, get_context_window
from openmlr.provider_context import provider_context, provider_env
from openmlr.services.bibtex_validator import validate_bibtex
from openmlr.tools.latex_compiler import markdown_to_latex
from openmlr.tools.registry import ToolRouter, create_tool_router
from openmlr.tools.writing import check_manuscript, validate_outline


def test_local_provider_and_helper_calls_stay_on_user_server():
    config = apply_user_settings(
        AgentConfig(model_name="ollama/qwen3:8b"),
        {
            "providers": {
                "ollama_api_base": "http://localhost:11434/v1",
                "github_token": "user-token",
            },
            "agent": {"context_window": 8192},
        },
    )
    assert (
        LLMProvider._get_base_url(config.model_name, config.custom_providers)
        == "http://localhost:11434/v1"
    )
    assert LLMProvider._get_api_key(config.model_name, config.custom_providers) == "not-needed"
    assert config.title_model == config.research_model == config.model_name
    assert get_context_window(config) == 8192


async def test_title_inherits_custom_provider():
    config = apply_user_settings(
        AgentConfig(model_name="lab/small"),
        {
            "providers": {
                "custom_providers": [{"id": "lab", "api_base": "http://localhost:8000/v1"}],
            }
        },
    )
    with patch.object(
        LLMProvider,
        "generate",
        new=AsyncMock(
            return_value=LLMResult(content="Research title", tool_calls=[], finish_reason="stop")
        ),
    ) as call:
        assert (
            await LLMProvider.generate_title([{"role": "user", "content": "Research"}], config)
            == "Research title"
        )
    inherited = call.call_args.args[1]
    assert inherited.model_name == "lab/small"
    assert inherited.custom_providers == config.custom_providers


async def test_source_credentials_are_isolated_between_async_tasks(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    async def read(token):
        with provider_context({"github_token": token}):
            await asyncio.sleep(0)
            return provider_env("GITHUB_TOKEN")

    assert await asyncio.gather(read("first"), read("second")) == ["first", "second"]
    assert provider_env("GITHUB_TOKEN") is None


def test_context_accounts_for_system_tools_and_call_arguments():
    config = AgentConfig(model_name="ollama/small", context_window=4096)
    cm = ContextManager(config=config, system_prompt="Research evidence " * 250)
    cm.set_tools([{"function": {"description": "Tool schema " * 100}}])
    cm.add_message(
        Message(
            role="assistant",
            content="",
            tool_calls=[ToolCall("one", "write", {"content": "Novel results " * 2000})],
        )
    )
    assert cm.needs_compaction()
    args = cm.get_messages()[-1]["tool_calls"][0]["function"]["arguments"]
    assert isinstance(args, str)
    assert json.loads(args)["content"].startswith("Novel results")


def test_compaction_repairs_tool_results_in_protocol_order():
    cm = ContextManager(config=AgentConfig())
    cm.messages = [
        Message("assistant", "", [ToolCall("missing", "papers", {})]),
        Message("user", "Next question"),
    ]
    cm._patch_dangling_tool_calls()
    assert [m.role for m in cm.messages] == ["assistant", "tool", "user"]
    assert cm.messages[1].tool_call_id == "missing"


def test_legacy_history_has_no_orphan_tool_results():
    msgs = [
        SimpleNamespace(
            role="tool", content="Source evidence", meta={"tool": "papers", "tool_call_id": "old"}
        )
    ]
    restored = restore_history(msgs)
    assert restored[0]["role"] == "user"
    assert "Source evidence" in restored[0]["content"]


async def test_specialist_tools_are_discoverable_without_context_bloat():
    router = create_tool_router()
    router.set_mode("execute")
    initial = {t["function"]["name"] for t in router.get_tool_specs_for_llm()}
    assert "tool_catalog" in initial and "github_search_repos" not in initial
    output, ok = await router.discover_tools(query="github")
    assert ok and "github_search_repos" in output
    await router.discover_tools(names=["github_search_repos"])
    assert "github_search_repos" in {t["function"]["name"] for t in router.get_tool_specs_for_llm()}
    await router.discover_tools(names=["figures"])
    assert "github_search_repos" not in {
        t["function"]["name"] for t in router.get_tool_specs_for_llm()
    }
    router.set_mode("plan")
    assert not (await router.discover_tools(names=["bash"]))[1]


async def test_dependent_calls_execute_in_model_order(tmp_path):
    created = []

    async def create():
        await asyncio.sleep(0.01)
        created.append("created")
        return "Created", True

    async def use():
        assert created == ["created"]
        created.append("used")
        return "Used", True

    router = ToolRouter()
    router.register(ToolSpec("create", "Create", {}, handler=create))
    router.register(ToolSpec("use", "Use created work", {}, handler=use))
    session = Session(
        AgentConfig(model_name="local/small", stream=False), workspace_path=str(tmp_path)
    )
    response = LLMResult(
        content="",
        finish_reason="tool_calls",
        tool_calls=[ToolCall("1", "create", {}), ToolCall("2", "use", {})],
    )
    with patch(
        "openmlr.agent.loop.non_stream_llm_call",
        new=AsyncMock(
            side_effect=[response, LLMResult(content="Done", tool_calls=[], finish_reason="stop")]
        ),
    ):
        await run_agent_turn(session, router, "Do the work", mode="execute")
    assert created == ["created", "used"]


def test_markdown_citation_groups_are_checked():
    bib = "@misc{valid.key, title={Source}, url={https://example.org/source}}"
    result = validate_bibtex(bib, "Claims [@valid.key; @missing].")
    assert not result.valid
    assert result.missing_citations == ["missing"]


def test_placeholder_sections_are_incomplete():
    checks = check_manuscript(
        {
            "title": "Draft",
            "outline": [{"id": "results", "title": "Results"}],
            "sections": {"results": "TODO: run the experiment"},
            "bibliography": [],
        }
    )
    assert not checks["ready"]
    assert checks["sections_written"] == 0
    assert validate_outline([{"id": "a", "title": "A"}, {"id": "a", "title": "B"}])


def test_export_preserves_math_tables_and_escapes_prose():
    tex = markdown_to_latex(
        "## Results\nAccuracy is 90% for model_v1 & baseline. $x_i$ [@a; @b]\n\n| Method | Score |\n| --- | --- |\n| ours | 0.9 |",
        title="A & B",
        bib_content="@misc{a,title={A}}",
    )
    assert r"\title{A \& B}" in tex
    assert r"90\%" in tex and r"model\_v1 \& baseline" in tex
    assert "$x_i$" in tex and r"\cite{a,b}" in tex
    assert r"\begin{tabular}{ll}" in tex
    assert r"\bibliography{references}" in tex
    assert "Autonomous Research Agent" not in tex


async def test_large_results_are_saved_as_full_evidence_for_small_models(tmp_path):
    from openmlr.agent.context import estimate_tokens
    from openmlr.agent.loop_executor import bound_tool_output

    session = Session(AgentConfig(model_name="ollama/small"), workspace_path=str(tmp_path))
    full = "Measured source evidence with identifiers and details. " * 1000
    excerpt = await bound_tool_output(session, ToolCall("source", "papers", {}), full)
    assert estimate_tokens(excerpt) < 4096 // 6
    assert "Full output saved" in excerpt
    artifact = next((tmp_path / "research/tool_results").glob("*.txt"))
    assert artifact.read_text() == full


async def test_sqlite_search_is_scoped_and_handles_literal_wildcards(db_session, test_user):
    from openmlr.db import operations as ops

    conv = await ops.create_conversation(db_session, test_user.id, title="Reproducibility")
    await ops.add_message(db_session, conv.id, "user", "Review baseline_100% results")
    found = await ops.search_conversations(db_session, test_user.id, "baseline_100%")
    assert found[0]["conversation_uuid"] == conv.uuid
    assert await ops.search_conversations(db_session, test_user.id + 1, "baseline_100%") == []


async def test_repeated_truncation_stops_without_executing_partial_calls(tmp_path):
    router = ToolRouter()
    write = AsyncMock(return_value=("Written", True))
    router.register(ToolSpec("write", "Write", {}, handler=write))
    session = Session(
        AgentConfig(model_name="local/small", stream=False), workspace_path=str(tmp_path)
    )
    response = LLMResult(
        content="", tool_calls=[ToolCall("partial", "write", {})], finish_reason="length"
    )
    with patch(
        "openmlr.agent.loop.non_stream_llm_call", new=AsyncMock(return_value=response)
    ) as generate:
        await run_agent_turn(session, router, "Write a section", mode="execute")
    assert generate.await_count == 3
    write.assert_not_awaited()


def test_markdown_citation_after_percent_is_not_a_latex_comment():
    result = validate_bibtex("", "Accuracy is 90% [@missing].")
    assert result.missing_citations == ["missing"]


async def test_cached_sessions_receive_updated_provider_and_context_settings(db_session, test_user):
    from openmlr.db import operations as ops
    from openmlr.services.event_bus import EventBus
    from openmlr.services.session_manager import SessionManager

    manager = SessionManager(EventBus(), AgentConfig())
    cached = SimpleNamespace(session=Session(AgentConfig(model_name="ollama/small")))
    manager.sessions[1] = cached
    await ops.set_user_setting(db_session, test_user.id, "agent", "context_window", 8192)
    await ops.set_user_setting(
        db_session, test_user.id, "providers", "ollama_api_base", "http://localhost:11434/v1"
    )
    result = await manager.get_or_create_session(1, "fixture", user_id=test_user.id, db=db_session)
    assert result is cached
    assert cached.session.config.context_window == 8192
    assert cached.session.config.custom_providers[0]["api_base"] == "http://localhost:11434/v1"
