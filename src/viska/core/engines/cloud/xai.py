"""xAI speech-to-text via the dedicated /v1/stt endpoint.

docs.x.ai documents the endpoint without a model parameter (verified
2026-06-12); the model label below exists only for usage tracking.
Response-shape assumptions get their integration check at VM bring-up.
"""

from __future__ import annotations

from viska.core.engines.cloud.base import CloudSTTEngine, RequestOutcome


class XaiEngine(CloudSTTEngine):
    id = "xai"
    provider = "xai"
    name = "xAI"
    base_url = "https://api.x.ai"
    default_model = "grok-stt"

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        data: dict[str, str] = {}
        if language:
            data["language"] = language
        response = self.client.post(
            f"{self.base_url}/v1/stt",
            headers={"Authorization": f"Bearer {self._key}"},
            files={"file": ("audio.wav", wav, "audio/wav")},
            data=data,
        )
        self._raise_for_status(response)
        payload = response.json()
        text = payload.get("text") or payload.get("transcript") or ""
        return RequestOutcome(text=str(text))

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/v1/models",
                headers={"Authorization": f"Bearer {self._key}"},
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)
