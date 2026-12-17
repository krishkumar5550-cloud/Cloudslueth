from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import Settings


class ProviderUnavailableError(Exception):
    """Raised when the configured LLM provider is missing credentials, unreachable, or fails."""


class InvalidLLMOutputError(Exception):
    """Raised when the LLM returns malformed or schema-invalid output."""


@dataclass(frozen=True)
class ToolCallRequest:
    call_id: str
    tool_name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMTurnResult:
    tool_calls: list[ToolCallRequest]
    final_content: str | None = None


class LLMProvider(Protocol):
    """Protocol for pluggable LLM providers supporting tool-calling."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    def complete_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMTurnResult: ...


class OpenAICompatibleLLMProvider:
    """HTTP client for OpenAI-compatible chat completions with tool-calling and bounded retries."""

    def __init__(self, settings: Settings) -> None:
        self._provider_name = settings.llm_provider
        self._base_url = settings.llm_base_url.rstrip("/")
        self._model_name = settings.llm_model
        self._api_key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
        self._timeout = settings.llm_timeout_seconds
        self._max_retries = max(0, settings.llm_max_retries)

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    def complete_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMTurnResult:
        if not self._api_key or self._provider_name == "disabled":
            raise ProviderUnavailableError(
                "AI investigation provider is not configured (missing LLM_API_KEY)."
            )

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model_name,
            "messages": messages,
            "temperature": 0.1,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        last_error: str = "Unknown provider error"
        for attempt in range(self._max_retries + 1):
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, headers=headers, json=payload)

                if response.status_code in (401, 403):
                    raise ProviderUnavailableError(
                        "AI provider authentication failed. Check backend LLM_API_KEY configuration."
                    )
                if response.status_code >= 500 or response.status_code == 429:
                    last_error = f"AI provider returned HTTP {response.status_code}."
                    if attempt < self._max_retries:
                        time.sleep(min(2.0 ** attempt, 4.0))
                        continue
                    raise ProviderUnavailableError(last_error)

                if response.status_code >= 400:
                    raise ProviderUnavailableError(
                        f"AI provider rejected request with HTTP {response.status_code}."
                    )

                body = response.json()
                choice = body["choices"][0]["message"]
                raw_calls = choice.get("tool_calls") or []
                parsed_calls: list[ToolCallRequest] = []
                for idx, tc in enumerate(raw_calls):
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments", "{}")
                    args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    parsed_calls.append(
                        ToolCallRequest(
                            call_id=str(tc.get("id") or f"call_{idx}"),
                            tool_name=str(fn.get("name", "")),
                            arguments=args_dict,
                        )
                    )
                return LLMTurnResult(
                    tool_calls=parsed_calls,
                    final_content=choice.get("content"),
                )
            except ProviderUnavailableError:
                raise
            except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPError) as exc:
                last_error = f"AI provider request failed: {type(exc).__name__}"
                if attempt < self._max_retries:
                    time.sleep(min(2.0 ** attempt, 4.0))
                    continue
                raise ProviderUnavailableError(last_error) from exc
            except (KeyError, IndexError, ValueError, TypeError) as exc:
                raise InvalidLLMOutputError(f"Malformed AI provider response: {exc}") from exc

        raise ProviderUnavailableError(last_error)
