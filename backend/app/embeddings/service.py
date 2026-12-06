import hashlib
import logging
import math
import time
from collections import Counter
from collections.abc import Sequence
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.retrieval.lexical import code_terms

DIMENSIONS = 768
_BATCH_SIZE = 32
_PROVIDER_BYTES = {"local": 12000, "openai": 7800, "gemini": 1950}
_LOGGER = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    """An embedding request failed without exposing its credentials or input."""


def _model(settings: Settings) -> str:
    if settings.embedding_provider == "openai":
        return settings.openai_embedding_model
    if settings.embedding_provider == "gemini":
        return settings.gemini_embedding_model.removeprefix("models/")
    return "code-hash-v1"


def embedding_identity() -> str:
    settings = get_settings()
    return f"{settings.embedding_provider}:{_model(settings)}:{DIMENSIONS}"


def code_embedding_text(path: str, symbol_name: str | None, content: str) -> str:
    return f"File: {path}\nSymbol: {symbol_name or ''}\n{content}"


def _clip(text: str, size: int) -> str:
    return text.encode("utf-8")[:size].decode("utf-8", errors="ignore") or " "


def _local_vector(text: str) -> list[float]:
    tokens = code_terms(text)
    features = Counter(tokens)
    features.update(f"{first}\t{second}" for first, second in zip(tokens, tokens[1:]))
    vector = [0.0] * DIMENSIONS
    for term, count in features.items():
        digest = hashlib.blake2b(term.encode(), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % DIMENSIONS
        weight = 1 + math.log(count)
        if "\t" in term:
            weight *= 0.35
        vector[bucket] += weight if digest[4] & 1 else -weight
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude:
        return [value / magnitude for value in vector]
    # Cosine distance requires a nonzero vector. A reserved, rare token represents blank content.
    vector[-1] = 1.0
    return vector


def _secret(value: SecretStr | None, provider: str) -> str:
    if not value:
        raise EmbeddingError(f"Configure the {provider} API key before using its embeddings")
    return value.get_secret_value()


def _post(client: httpx.Client, url: str, headers: dict[str, str], payload: dict[str, Any]) -> Any:
    for attempt in range(2):
        try:
            response = client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt == 0:
                continue
            raise EmbeddingError("Embedding provider connection failed") from None
        if attempt == 0 and (response.status_code == 429 or response.status_code >= 500):
            time.sleep(0.2)
            continue
        if not response.is_success:
            raise EmbeddingError(f"Embedding provider returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise EmbeddingError("Embedding provider returned invalid JSON") from None
    raise EmbeddingError("Embedding provider request failed")


def _remote_batch(
    client: httpx.Client,
    settings: Settings,
    texts: list[str],
    purpose: Literal["document", "query"],
) -> list[list[float]]:
    model = _model(settings)
    try:
        if settings.embedding_provider == "openai":
            result = _post(
                client,
                "https://api.openai.com/v1/embeddings",
                {"Authorization": f"Bearer {_secret(settings.openai_api_key, 'OpenAI')}"},
                {"model": model, "input": texts, "dimensions": DIMENSIONS},
            )
            records = sorted(result["data"], key=lambda record: record["index"])
            if [record["index"] for record in records] != list(range(len(texts))):
                raise EmbeddingError("Embedding provider returned invalid batch indices")
            vectors = [record["embedding"] for record in records]
        else:
            result = _post(
                client,
                f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:batchEmbedContents",
                {"x-goog-api-key": _secret(settings.gemini_api_key, "Gemini")},
                {
                    "requests": [
                        {
                            "model": f"models/{model}",
                            "content": {"parts": [{"text": text}]},
                            "taskType": "RETRIEVAL_QUERY" if purpose == "query" else "RETRIEVAL_DOCUMENT",
                            "outputDimensionality": DIMENSIONS,
                        }
                        for text in texts
                    ]
                },
            )
            vectors = [record["values"] for record in result["embeddings"]]
        if len(vectors) != len(texts):
            raise EmbeddingError("Embedding provider returned an incomplete batch")
        validated = []
        for vector in vectors:
            if len(vector) != DIMENSIONS:
                raise EmbeddingError("Embedding provider returned the wrong vector dimension")
            numeric = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in numeric) or not any(numeric):
                raise EmbeddingError("Embedding provider returned an invalid vector")
            validated.append(numeric)
        return validated
    except (KeyError, TypeError, ValueError, OverflowError):
        raise EmbeddingError("Embedding provider returned malformed vectors") from None


def embed_texts(
    texts: Sequence[str], *, purpose: Literal["document", "query"] = "document"
) -> list[list[float]]:
    if not texts:
        return []
    settings = get_settings()
    provider = settings.embedding_provider
    if provider not in _PROVIDER_BYTES:
        raise EmbeddingError(f"Unknown embedding provider: {provider}")
    prepared = [_clip(text, _PROVIDER_BYTES[provider]) for text in texts]
    if provider == "local":
        return [_local_vector(text) for text in prepared]

    started = time.perf_counter()
    vectors = []
    with httpx.Client(timeout=settings.embedding_timeout_seconds) as client:
        for index in range(0, len(prepared), _BATCH_SIZE):
            vectors.extend(_remote_batch(client, settings, prepared[index : index + _BATCH_SIZE], purpose))
    _LOGGER.info(
        "embedding_completed",
        extra={"provider": provider, "inputs": len(texts), "latency_ms": round((time.perf_counter() - started) * 1000)},
    )
    return vectors
