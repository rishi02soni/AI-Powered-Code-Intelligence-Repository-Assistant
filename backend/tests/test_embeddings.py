import json
import math
from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.embeddings import service


def _mock_provider(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    client = httpx.Client
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))


def test_local_embedding_normalizes_and_matches_code_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "get_settings", lambda: Settings(_env_file=None, embedding_provider="local"))
    query, matching, unrelated = service.embed_texts(
        ["session factory", "class SessionFactory: pass", "ship parcel to destination zip"]
    )
    assert len(query) == service.DIMENSIONS
    assert math.isclose(sum(value * value for value in query), 1.0)
    assert sum(a * b for a, b in zip(query, matching)) > sum(a * b for a, b in zip(query, unrelated))
    assert service.embed_texts(["session factory"])[0] == query
    assert service.embed_texts([]) == []


def test_openai_batches_preserve_request_order(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.openai.com"
        assert request.headers["Authorization"] == "Bearer test-openai-key"
        payload = json.loads(request.content)
        assert payload == {"model": "text-embedding-3-small", "input": ["first", "second"], "dimensions": 768}
        return httpx.Response(
            200,
            json={"data": [{"index": 1, "embedding": [2] * 768}, {"index": 0, "embedding": [1] * 768}]},
        )

    _mock_provider(
        monkeypatch,
        Settings(_env_file=None, embedding_provider="openai", openai_api_key=SecretStr("test-openai-key")),
        handler,
    )
    assert service.embedding_identity() == "openai:text-embedding-3-small:768"
    assert service.embed_texts(["first", "second"]) == [[1.0] * 768, [2.0] * 768]


def test_gemini_queries_use_retrieval_task_and_header_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models/gemini-embedding-001:batchEmbedContents")
        assert not request.url.query
        assert request.headers["x-goog-api-key"] == "test-gemini-key"
        [record] = json.loads(request.content)["requests"]
        assert record["taskType"] == "RETRIEVAL_QUERY"
        assert record["outputDimensionality"] == 768
        return httpx.Response(200, json={"embeddings": [{"values": [0.1] * 768}]})

    _mock_provider(
        monkeypatch,
        Settings(_env_file=None, embedding_provider="gemini", gemini_api_key=SecretStr("test-gemini-key")),
        handler,
    )
    assert service.embed_texts(["database session"], purpose="query") == [[0.1] * 768]


def test_provider_failure_hides_response_body_and_bounds_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, text="private provider response")

    _mock_provider(
        monkeypatch,
        Settings(_env_file=None, embedding_provider="openai", openai_api_key=SecretStr("test-openai-key")),
        handler,
    )
    with pytest.raises(service.EmbeddingError, match="HTTP 429") as error:
        service.embed_texts(["source text"])
    assert attempts == 2
    assert "private provider response" not in str(error.value)
    assert "test-openai-key" not in str(error.value)


def test_rejects_malformed_provider_vectors(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_provider(
        monkeypatch,
        Settings(_env_file=None, embedding_provider="openai", openai_api_key=SecretStr("test-openai-key")),
        lambda _request: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1]}]}),
    )
    with pytest.raises(service.EmbeddingError, match="wrong vector dimension"):
        service.embed_texts(["verify dimensions"])
