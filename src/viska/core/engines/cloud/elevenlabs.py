"""ElevenLabs Scribe: multipart POST with the xi-api-key header."""

from __future__ import annotations

from viska.core.engines.cloud.base import CloudSTTEngine, RequestOutcome


class ElevenLabsEngine(CloudSTTEngine):
    id = "elevenlabs"
    provider = "elevenlabs"
    name = "ElevenLabs"
    base_url = "https://api.elevenlabs.io"
    default_model = "scribe_v2"

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        data = {"model_id": self.model}
        if language:
            data["language_code"] = language
        response = self.client.post(
            f"{self.base_url}/v1/speech-to-text",
            headers={"xi-api-key": self._key},
            files={"file": ("audio.wav", wav, "audio/wav")},
            data=data,
        )
        self._raise_for_status(response)
        return RequestOutcome(text=str(response.json().get("text", "")))

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/v1/user", headers={"xi-api-key": self._key}
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)
