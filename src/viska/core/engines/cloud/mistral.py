"""Mistral (Voxtral) — OpenAI-compatible transcription endpoint."""

from __future__ import annotations

from viska.core.engines.cloud.compat import OpenAICompatibleEngine


class MistralEngine(OpenAICompatibleEngine):
    id = "mistral"
    provider = "mistral"
    name = "Mistral"
    base_url = "https://api.mistral.ai/v1"
    default_model = "voxtral-mini-transcribe-2"
