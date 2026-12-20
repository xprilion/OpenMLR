"""Per-turn credentials for source tools; async tasks inherit the current context."""

import os
from contextlib import contextmanager
from contextvars import ContextVar

_settings: ContextVar[dict | None] = ContextVar("provider_settings", default=None)
KEYS = {
    "BRAVE_API_KEY": "brave_api_key",
    "GITHUB_TOKEN": "github_token",
    "HF_TOKEN": "hf_token",
    "OPENALEX_API_KEY": "openalex_api_key",
    "SEMANTIC_SCHOLAR_API_KEY": "semantic_scholar_api_key",
    "PAPERCLIP_API_KEY": "paperclip_api_key",
}


def provider_env(key: str, default=None):
    settings = _settings.get() or {}
    name = KEYS.get(key)
    return settings[name] if name in settings else os.environ.get(key, default)


@contextmanager
def provider_context(settings: dict):
    token = _settings.set(settings)
    try:
        yield
    finally:
        _settings.reset(token)
