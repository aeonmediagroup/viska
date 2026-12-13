"""Proofreading providers: Ollama is the local default; cloud is opt-in.

Cloud providers with zero data retention are premiered: Ollama Cloud
(Kimi K3 by default) is the recommended cloud path.
"""

from typing import Any

from viska.core.proofread.anthropic import AnthropicProofreader
from viska.core.proofread.ollama import OllamaCloudProofreader, OllamaProofreader
from viska.core.proofread.openai_compat import (
    OpenAIProofreader,
    OpenRouterProofreader,
)

PROOFREAD_PROVIDERS = {
    cls.id: cls
    for cls in (
        OllamaProofreader,
        OllamaCloudProofreader,
        OpenRouterProofreader,
        OpenAIProofreader,
        AnthropicProofreader,
    )
}

# Cloud proofreading providers, recommended first.
CLOUD_PROOFREAD_PROVIDERS = ["ollama-cloud", "openrouter", "openai", "anthropic"]
RECOMMENDED_CLOUD_PROOFREAD_PROVIDER = "ollama-cloud"
ZERO_RETENTION_PROVIDERS = {"ollama-cloud", "openrouter"}


def provider_options(provider_id: str, openrouter_provider: str = "") -> dict[str, Any]:
    """Extra constructor arguments a provider takes from the settings."""
    if provider_id == OpenRouterProofreader.id and openrouter_provider:
        return {"only_provider": openrouter_provider}
    return {}


__all__ = [
    "provider_options",
    "PROOFREAD_PROVIDERS",
    "CLOUD_PROOFREAD_PROVIDERS",
    "RECOMMENDED_CLOUD_PROOFREAD_PROVIDER",
    "ZERO_RETENTION_PROVIDERS",
]
