"""Cloud STT engines — used only on explicit user opt-in (privacy rule).

The registry maps provider ids to engine classes; the settings UI and
the engine selector build from it.
"""

from viska.core.engines.cloud.compat import GroqEngine, OpenAIEngine, OpenRouterEngine
from viska.core.engines.cloud.deepgram import DeepgramEngine
from viska.core.engines.cloud.elevenlabs import ElevenLabsEngine
from viska.core.engines.cloud.gemini import GeminiEngine
from viska.core.engines.cloud.mistral import MistralEngine
from viska.core.engines.cloud.xai import XaiEngine

CLOUD_ENGINES = {
    cls.provider: cls
    for cls in (
        GroqEngine,
        OpenAIEngine,
        OpenRouterEngine,
        DeepgramEngine,
        ElevenLabsEngine,
        MistralEngine,
        XaiEngine,
        GeminiEngine,
    )
}

__all__ = ["CLOUD_ENGINES"]
