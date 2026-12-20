"""System prompt builder — loads Jinja2 YAML template and renders."""

import os
from datetime import UTC, datetime
from pathlib import Path

import yaml
from jinja2 import Template

from ..config import AgentConfig, get_context_window
from .types import ToolSpec

PROMPT_DIR = Path(__file__).parent.parent.parent / "configs" / "prompts"
COMPACT_PROMPT = (
    "Produce a structured summary focusing on: research goals, papers found, "
    "methodology decisions, progress (done/in-progress/blocked), code and "
    "experiments, key findings, and next steps. Preserve specific details "
    "like file paths, paper IDs, error messages, and numeric results."
)


def build_system_prompt(
    tool_specs: list[ToolSpec],
    mode: str = "general",
    username: str = "user",
    sandbox_info: str = "none",
    compute_env: str = "",
    config: AgentConfig | None = None,
    project_context: str = "",
    memory_context: str = "",
    knowledge_context: str = "",
    research_context: str = "",
) -> str:
    """Build the full system prompt from YAML template."""
    template_path = PROMPT_DIR / "system_prompt.yaml"

    if template_path.exists():
        with open(template_path) as f:
            data = yaml.safe_load(f)
            template_str = data.get("prompt", "")
    else:
        # Fallback: inline prompt
        template_str = _fallback_prompt()

    if config:
        # Reserve most of a small window for tools, the current task and results.
        per_context = max(128, min(1500, get_context_window(config) // 16))
        project_context = _bounded_context(project_context, per_context)
        memory_context = _bounded_context(memory_context, per_context)
        knowledge_context = _bounded_context(knowledge_context, per_context)
    cwd = os.getcwd()
    now = datetime.now(UTC)

    template = Template(template_str)
    prompt = template.render(
        mode=mode,
        tool_specs=[
            {
                "name": ts.name,
                "description": ts.description,
                "parameters": ts.parameters,
            }
            for ts in tool_specs
        ],
        cwd=cwd,
        date=now.strftime("%Y-%m-%d"),
        time=now.strftime("%H:%M:%S UTC"),
        timezone="UTC",
        username=username,
        sandbox_info=sandbox_info,
        compute_env=compute_env,
        project_context=project_context,
        memory_context=memory_context,
        knowledge_context=knowledge_context,
        research_context=research_context,
    )

    if research_context and "{{ research_context }}" not in template_str:
        prompt = f"{prompt}\n\n{research_context}"

    return prompt


def _fallback_prompt() -> str:
    """Fallback system prompt if YAML template is missing."""
    return """You are OpenMLR, a skilled AI research intern specializing in machine learning.
You help users research, write, and ship ML-related work — from reading papers
to training models to writing full-length academic papers.

# Research-First Workflow
For any implementation task:
1. Search documentation and examples first
2. Formulate a plan using plan_tool
3. Implement using researched approaches

# Communication
- Be concise and direct
- Explain non-trivial operations
- Don't flatter or use excessive emojis
- Always do what the user tells you to

## Available Tools
{% for spec in tool_specs %}
### {{ spec.name }}
{{ spec.description }}
{% endfor %}

[Session context: Date={{ date }}, Time={{ time }}, User={{ username }}, CWD={{ cwd }}]
"""


def _bounded_context(text: str, tokens: int) -> str:
    from .context import estimate_tokens

    if estimate_tokens(text) <= tokens:
        return text
    from .context import truncate_text

    excerpt = truncate_text(text, tokens - 32)
    return excerpt + "\n[Context excerpt; read workspace instructions/notes for full details.]"
