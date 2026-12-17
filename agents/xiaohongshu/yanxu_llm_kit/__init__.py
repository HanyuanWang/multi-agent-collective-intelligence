"""Shared operator-supplied LLM configuration for the YanXu agents.

Secrets are encrypted with Windows DPAPI and never returned to the browser.
Every agent keeps its own vault directory, so configuration is per agent.
"""
from .provider import ProviderConfig, ProviderError, OpenAICompatibleProvider, create_provider
from .settings import ProviderSettings, public_config
from .settings_api import settings_router
from .extract_api import build_router, ExtractionRunner

__all__ = [
    "ProviderConfig", "ProviderError", "OpenAICompatibleProvider", "create_provider",
    "ProviderSettings", "public_config", "settings_router", "build_router", "ExtractionRunner",
]
