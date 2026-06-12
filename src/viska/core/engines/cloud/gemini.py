"""Gemini: token-priced transcription via generateContent with inline audio."""

from __future__ import annotations

import base64

from viska.core.engines.cloud.base import CloudSTTEngine, RequestOutcome

_PROMPT = (
    "Transcribe this audio recording verbatim. Output only the transcribed "
    "text, in the language spoken, with no commentary."
)


class GeminiEngine(CloudSTTEngine):
    id = "gemini"
    provider = "gemini"
    name = "Gemini"
    base_url = "https://generativelanguage.googleapis.com"
    default_model = "gemini-2.5-flash-lite"

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        prompt = _PROMPT if not language else f"{_PROMPT} The language is '{language}'."
        response = self.client.post(
            f"{self.base_url}/v1beta/models/{self.model}:generateContent",
            params={"key": self._key},
            json={
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {
                                "inline_data": {
                                    "mime_type": "audio/wav",
                                    "data": base64.b64encode(wav).decode(),
                                }
                            },
                        ]
                    }
                ]
            },
        )
        self._raise_for_status(response)
        payload = response.json()
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            text = " ".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError):
            text = ""
        meta = payload.get("usageMetadata") or {}
        return RequestOutcome(
            text=text.strip(),
            tokens_in=int(meta.get("promptTokenCount") or 0),
            tokens_out=int(meta.get("candidatesTokenCount") or 0),
        )

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/v1beta/models", params={"key": self._key}
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)
