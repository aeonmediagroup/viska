"""OpenAI-compatible chat proofreaders (OpenAI + OpenRouter), SSE streaming."""

from __future__ import annotations

import json

import httpx

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadError,
    ProofreadProvider,
    ProofreadResult,
    incomplete_answer_error,
)


def _error_message(error: object) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or "the provider reported an error")
    return str(error)


class OpenAICompatProofreader(ProofreadProvider):
    base_url = "https://api.openai.com/v1"

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": self._max_output_tokens(text),
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            **self._extra_body(),
        }
        pieces: list[str] = []
        tokens_in = tokens_out = 0
        cost_uusd: int | None = None
        finished = False
        finish_reason = ""
        with self.client.stream(
            "POST",
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._key}"},
            json=body,
        ) as response:
            if response.status_code >= 400:
                response.read()
                self._raise_for_status(response)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload_text = line[len("data:"):].strip()
                if payload_text == "[DONE]":
                    finished = True
                    break
                try:
                    payload = json.loads(payload_text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(payload, dict):
                    continue
                if payload.get("error"):
                    raise ProofreadError(f"{self.name}: {_error_message(payload['error'])}")
                choices = payload.get("choices") or []
                if choices:
                    reason = choices[0].get("finish_reason")
                    if reason:
                        finished = True
                        finish_reason = str(reason)
                    piece = (choices[0].get("delta") or {}).get("content") or ""
                    if piece:
                        pieces.append(piece)
                        if on_chunk is not None:
                            on_chunk("".join(pieces))
                usage = payload.get("usage")
                if usage:
                    tokens_in = int(usage.get("prompt_tokens") or 0)
                    tokens_out = int(usage.get("completion_tokens") or 0)
                    if usage.get("cost") is not None:  # OpenRouter exact cost
                        cost_uusd = round(float(usage["cost"]) * 1_000_000)
        if not finished or finish_reason in ("length", "error"):
            raise incomplete_answer_error(self.name, cut_off=finish_reason == "length")
        result_text = "".join(pieces).strip()
        if not result_text:
            raise ProofreadError(f"{self.name}: empty response")
        return ProofreadResult(result_text, tokens_in, tokens_out, cost_uusd)

    def _extra_body(self) -> dict[str, object]:
        """Provider-specific request fields; empty for plain OpenAI."""
        return {}

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/models",
                headers={"Authorization": f"Bearer {self._key}"},
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)


class OpenAIProofreader(OpenAICompatProofreader):
    id = "openai"
    name = "OpenAI"
    base_url = "https://api.openai.com/v1"
    default_model = "gpt-5.4-nano"


class OpenRouterProofreader(OpenAICompatProofreader):
    id = "openrouter"
    name = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1"
    default_model = "moonshotai/kimi-k3"

    def __init__(
        self,
        api_key: str = "",
        model: str | None = None,
        transport: httpx.BaseTransport | None = None,
        only_provider: str = "",
    ) -> None:
        super().__init__(api_key=api_key, model=model, transport=transport)
        # A provider slug or endpoint tag ("river", "nebius/fp4"); "" = any provider.
        self.only_provider = only_provider.strip()
        # Proofreading needs no chain of thought: it only adds delay, cost and cut-off
        # answers. Models that cannot switch it off get the least of it instead.
        self._reasoning: dict[str, object] = {"enabled": False}

    def _extra_body(self) -> dict[str, object]:
        # Dictated text must only reach providers that do not retain data.
        routing: dict[str, object] = {"zdr": True}
        if self.only_provider:
            routing["only"] = [self.only_provider]
            routing["allow_fallbacks"] = False
        return {"provider": routing, "reasoning": dict(self._reasoning)}

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        try:
            return super()._request(system, text, on_chunk)
        except _ReasoningRequired:
            if self._reasoning.get("enabled") is not False:
                raise
            self._reasoning = {"effort": "low", "exclude": True}
            return super()._request(system, text, on_chunk)

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code == 400 and _reasoning_required(response):
            raise _ReasoningRequired(f"{self.name}: {self.model} cannot run without reasoning")
        if response.status_code in (400, 404) and _no_zdr_endpoint(response):
            if self.only_provider:
                raise ProofreadError(
                    f"{self.name} has no zero-data-retention endpoint for "
                    f"{self.model} at {self.only_provider}",
                    hint="Check the provider name, or leave it empty to let OpenRouter "
                    "choose. See https://getviska.app/proofreading/",
                )
            raise ProofreadError(
                f"{self.name} has no zero-data-retention provider for {self.model}",
                hint="Choose another model. See https://getviska.app/proofreading/",
            )
        super()._raise_for_status(response)


class _ReasoningRequired(ProofreadError):
    """The model refuses requests with reasoning switched off; retried with a little."""


def _reasoning_required(response: httpx.Response) -> bool:
    try:
        message = _error_message(response.json().get("error"))
        raw = str((response.json().get("error") or {}).get("metadata", {}).get("raw", ""))
    except Exception:
        message, raw = response.text, ""
    lowered = f"{message} {raw}".lower()
    return "reasoning" in lowered and any(
        phrase in lowered for phrase in ("mandatory", "cannot be disabled", "not supported")
    )


def _no_zdr_endpoint(response: httpx.Response) -> bool:
    """True for OpenRouter's "No endpoints found matching your data policy" answer.

    A fixed provider that does not serve the model (or is misspelt) is answered with
    "No allowed providers are available for the selected model" instead.
    """
    try:
        message = _error_message(response.json().get("error"))
    except Exception:
        message = response.text
    lowered = message.lower()
    return (
        "no endpoints found" in lowered
        or "data policy" in lowered
        or "no allowed providers" in lowered
    )
