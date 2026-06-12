"""Deepgram nova-3: raw audio POST to /v1/listen."""

from __future__ import annotations

from viska.core.engines.cloud.base import CloudSTTEngine, RequestOutcome


class DeepgramEngine(CloudSTTEngine):
    id = "deepgram"
    provider = "deepgram"
    name = "Deepgram"
    base_url = "https://api.deepgram.com"
    default_model = "nova-3"

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        params: dict[str, str] = {"model": self.model, "smart_format": "true"}
        if language:
            params["language"] = language
        else:
            params["detect_language"] = "true"
        response = self.client.post(
            f"{self.base_url}/v1/listen",
            params=params,
            headers={
                "Authorization": f"Token {self._key}",
                "Content-Type": "audio/wav",
            },
            content=wav,
        )
        self._raise_for_status(response)
        payload = response.json()
        try:
            text = payload["results"]["channels"][0]["alternatives"][0]["transcript"]
        except (KeyError, IndexError, TypeError):
            text = ""
        return RequestOutcome(text=str(text))

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/v1/projects",
                headers={"Authorization": f"Token {self._key}"},
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)
