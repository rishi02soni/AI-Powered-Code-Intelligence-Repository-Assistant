import json
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.agents.contracts import Usage
from app.core.config import get_settings


class ProviderError(Exception):
    """A completion service could not return a usable response."""


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage


class CompletionProvider(Protocol):
    name: str

    async def complete(self, instruction: str, payload: dict[str, object]) -> Completion: ...


@dataclass(frozen=True)
class RemoteProvider:
    name: str
    api_key: str = field(repr=False)
    model: str
    timeout_seconds: float

    async def complete(self, instruction: str, payload: dict[str, object]) -> Completion:
        request_text = json.dumps(payload, ensure_ascii=False)
        if self.name == "openai":
            url = "https://api.openai.com/v1/chat/completions"
            headers = {"Authorization": f"Bearer {self.api_key}"}
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": request_text},
                ],
                "response_format": {"type": "json_object"},
                "max_completion_tokens": 2500,
            }
        else:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            headers = {"x-goog-api-key": self.api_key}
            body = {
                "systemInstruction": {"parts": [{"text": instruction}]},
                "contents": [{"role": "user", "parts": [{"text": request_text}]}],
                "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 2500},
            }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=body)
                response.raise_for_status()
                result = response.json()
            if self.name == "openai":
                usage = result.get("usage", {})
                text = result["choices"][0]["message"]["content"]
                tokens = Usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
            else:
                usage = result.get("usageMetadata", {})
                parts = result["candidates"][0]["content"]["parts"]
                text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
                tokens = Usage(usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))
            if not isinstance(text, str) or not text.strip():
                raise ProviderError("The AI provider returned an empty response.")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, IndexError, KeyError):
            raise ProviderError("The AI provider could not complete the request.") from None
        return Completion(text, tokens)


def get_provider() -> CompletionProvider | None:
    settings = get_settings()
    if settings.ai_provider == "local":
        return None
    if settings.ai_provider == "openai":
        if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
            raise ProviderError("OpenAI is selected without an API key.")
        return RemoteProvider(
            "openai", settings.openai_api_key.get_secret_value(), settings.openai_chat_model, settings.llm_timeout_seconds
        )
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value():
        raise ProviderError("Gemini is selected without an API key.")
    return RemoteProvider(
        "gemini", settings.gemini_api_key.get_secret_value(), settings.gemini_chat_model, settings.llm_timeout_seconds
    )
