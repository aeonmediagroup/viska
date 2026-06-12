"""Proofreading providers: Ollama is the local default; cloud is opt-in."""

from viska.core.proofread.anthropic import AnthropicProofreader
from viska.core.proofread.ollama import OllamaProofreader
from viska.core.proofread.openai_compat import (
    OpenAIProofreader,
    OpenRouterProofreader,
)

PROOFREAD_PROVIDERS = {
    cls.id: cls
    for cls in (
        OllamaProofreader,
        OpenRouterProofreader,
        OpenAIProofreader,
        AnthropicProofreader,
    )
}

__all__ = ["PROOFREAD_PROVIDERS"]
