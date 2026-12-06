from dataclasses import replace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.agents.contracts import Claim, SourceAnchor, Usage
from app.agents.local import local_draft
from app.agents.providers import Completion
from app.agents.router import route
from app.agents.verification import ground_claims, render_claims
from app.database.base import Base
from app.models import Commit, CommitFile, File, Repository, User
from app.retrieval.service import Evidence
from app.workflows import repository as workflow

SHA = "abcd1234" * 5
PATH = "service.py"
FILE = "# Repository fixture\n\ndef is_available():\n    return True\n"
EVIDENCE = Evidence("chunk1", PATH, "python", "is_available", "function", 3, 4, SHA, "def is_available():\n    return True", 1.0)


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Explain the architecture of this project", "understand"),
        ("Find the is_available function", "search"),
        ("What happens when the user logs in?", "analyze"),
        ("Find potential bugs in the payment module", "review"),
        ("Generate unit tests for this class", "test"),
    ],
)
def test_keyword_supervisor_routes(question, intent):
    assert route(question) == intent
    assert route(question, "test") == "test"


def test_citation_must_match_original_file_and_pinned_commit():
    claim = Claim(text="Returns true", sources=[SourceAnchor(source=1, quote="return True")])
    assert ground_claims([claim], [EVIDENCE], {PATH: FILE}, "different") == []
    assert ground_claims([claim], [replace(EVIDENCE, start_line=2)], {PATH: FILE}, SHA) == []
    assert ground_claims([claim], [EVIDENCE], {PATH: FILE.replace("True", "False")}, SHA) == []
    text, citations = render_claims(ground_claims([claim], [EVIDENCE], {PATH: FILE}, SHA))
    assert text.endswith("[1]")
    assert citations[0].start_line == citations[0].end_line == 4
    assert citations[0].commit_sha == SHA


def test_renderer_preserves_indexing_expressions_in_test_code():
    claim = Claim(text="Supported [92]\n\n```python\nassert actual[1] == [3]\n```", sources=[SourceAnchor(source=1, quote="return True")])
    text, _ = render_claims(ground_claims([claim], [EVIDENCE], {PATH: FILE}, SHA))
    assert "[92]" not in text
    assert "assert actual[1] == [3]" in text


def test_local_python_and_java_tests_are_grounded():
    python_draft = local_draft("test", [EVIDENCE])
    assert "assert is_available() == True" in python_draft.claims[0].text
    java = Evidence(
        "java", "TestTarget.java", "java", "port", "method", 1, 3, SHA,
        "class TestTarget {\n    public static int port() { return 8080; }\n}", 1.0,
    )
    java_draft = local_draft("test", [java])
    assert "assertEquals(8080, TestTarget.port());" in java_draft.claims[0].text


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        user = User(email="agents@example.test", name="Agent Tests", password_hash="fixture")
        session.add(user)
        session.flush()
        repo = Repository(owner_id=user.id, name="Agent fixture", source_type="zip", indexed_commit_sha=SHA)
        session.add(repo)
        session.flush()
        commit = Commit(repository_id=repo.id, sha=SHA)
        file = File(repository_id=repo.id, path=PATH, digest="fixture", language="python", content=FILE, line_count=4)
        session.add_all([commit, file])
        session.flush()
        session.add(CommitFile(commit_id=commit.id, file_id=file.id))
        session.commit()
        yield session, repo.id
    engine.dispose()


async def test_langgraph_retries_unverified_draft_and_records_llm_usage(db, monkeypatch):
    session, repository_id = db
    calls = []

    class MockProvider:
        name = "openai"

        async def complete(self, instruction, payload):
            calls.append(payload)
            replies = [
                '{"claims":[{"text":"Returns false.","sources":[{"source":1,"quote":"return False"}]}],"research_query":"availability"}',
                '{"claims":[{"text":"Returns true.","sources":[{"source":1,"quote":"return True"}]}]}',
                '{"supported":[1]}',
            ]
            return Completion(replies[len(calls) - 1], Usage(10, 5))

    monkeypatch.setattr(workflow, "get_provider", MockProvider)
    monkeypatch.setattr(workflow, "retrieve", lambda *args, **kwargs: [EVIDENCE])
    result = await workflow.answer_question(session, repository_id, SHA, "Where is availability checked?")
    assert result.provider == "openai"
    assert result.verified
    assert "Returns false" not in result.answer
    assert result.citations[0].start_line == 4
    assert [stage["name"] for stage in result.stages].count("code_search") == 2
    assert result.usage == Usage(30, 15)


async def test_verifier_discards_unsupported_remote_claims(db, monkeypatch):
    session, repository_id = db

    class MockProvider:
        name = "gemini"

        async def complete(self, instruction, payload):
            if "claims" in payload:
                return Completion('{"supported":[]}', Usage())
            return Completion('{"claims":[{"text":"Updates a payment.","sources":[{"source":1,"quote":"return True"}]}]}', Usage())

    monkeypatch.setattr(workflow, "get_provider", MockProvider)
    monkeypatch.setattr(workflow, "retrieve", lambda *args, **kwargs: [EVIDENCE])
    result = await workflow.answer_question(session, repository_id, SHA, "How does the payment flow work?")
    assert not result.verified
    assert not result.citations
    assert "Updates a payment" not in result.answer


def test_circular_import_is_confirmed_through_static_relationships():
    from app.agents.dependencies import Relationship, _find_cycle

    first = Relationship("a.py", "b.py", "b", "import", 1)
    second = Relationship("b.py", "c.py", "c", "import", 2)
    third = Relationship("c.py", "b.py", "b", "import", 1)
    assert _find_cycle([first, second]) == []
    assert _find_cycle([first, second, third]) == [second, third]


def test_local_mocks_and_validates_adapter_approval():
    import ast

    source = """def charge(adapter: Gateway, *, value: int) -> str:
    response = adapter.request(cents=value)
    if not response.approved:
        raise Declined("declined")
    return response.reference"""
    evidence = Evidence("gateway", "payments.py", "python", "charge", "function", 1, 5, SHA, source, 1.0)

    draft = local_draft("test", [evidence])

    answer, citations = render_claims(ground_claims(draft.claims, [evidence], {"payments.py": source}, SHA))
    code = answer.split("```python\n", 1)[1].split("```", 1)[0]
    ast.parse(code)
    assert "adapter.request.assert_called_once_with(cents=42)" in code
    assert "pytest.raises(Declined)" in code
    assert citations[0].start_line == 2
    assert citations[0].end_line == 5


def test_sse_persists_authorized_conversation_and_agent_run(db, monkeypatch):
    import json

    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.api.chat import router
    from app.database.session import get_db
    from app.models import AgentExecution, UsageMetric
    from app.security.auth import current_user

    session, repository_id = db
    owner_id = session.scalar(select(User.id))
    app = FastAPI()
    app.include_router(router, prefix="/api")

    def override_db():
        with Session(session.get_bind()) as request_session:
            yield request_session

    def override_user(request: Request):
        return User(id=request.headers.get("X-Owner-ID", owner_id))

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[current_user] = override_user
    monkeypatch.setattr(workflow, "get_provider", lambda: None)
    monkeypatch.setattr(workflow, "retrieve", lambda *args, **kwargs: [EVIDENCE])

    with TestClient(app) as client:
        response = client.post("/api/chat", json={
            "repository_id": repository_id, "question": "Find the availability check.", "stream": True,
        })
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = {}
        for block in response.text.strip().split("\n\n"):
            if block.startswith("event:"):
                kind, data = block.splitlines()
                events.setdefault(kind.removeprefix("event: "), []).append(json.loads(data.removeprefix("data: ")))
        assert events["meta"][0]["commit_sha"] == SHA
        answer = events["done"][0]
        assert "".join(chunk["text"] for chunk in events["delta"]) == answer["answer"]
        assert answer["provider"] == "local"
        assert answer["citations"][0]["path"] == PATH

        conversation_id = answer["conversation_id"]
        history = client.get(f"/api/conversations/{conversation_id}")
        assert history.status_code == 200
        assert [message["role"] for message in history.json()["messages"]] == ["user", "assistant"]
        assert client.get(f"/api/conversations/{conversation_id}", headers={"X-Owner-ID": "someone-else"}).status_code == 404
        denied = client.post(
            "/api/chat",
            headers={"X-Owner-ID": "someone-else"},
            json={"repository_id": repository_id, "question": "Show source"},
        )
        assert denied.status_code == 404

    execution = session.scalar(select(AgentExecution).where(AgentExecution.repository_id == repository_id))
    assert execution.status == "completed"
    assert execution.stages[-1]["name"] == "verification"
    metric = session.scalar(select(UsageMetric).where(UsageMetric.repository_id == repository_id))
    assert metric.details["provider"] == "local"


def test_local_database_answer_prioritizes_initializer_over_docs():
    docs = Evidence("docs", "README.md", "markdown", None, None, 1, 1, SHA, "Database usage is explained elsewhere.", 10.0)
    engine = Evidence(
        "engine", "db.py", "python", None, None, 1, 3, SHA,
        "from sqlalchemy import create_engine\n\nengine = create_engine(settings.database_url)", 1.0,
    )

    draft = local_draft("search", [docs, engine], "Where is the database connection initialized?")
    answer, citations = render_claims(ground_claims(draft.claims, [docs, engine], {"db.py": engine.content}, SHA))

    assert "initializes `engine` with `create_engine`" in answer
    assert [(citation.path, citation.start_line) for citation in citations] == [("db.py", 3)]


async def test_openai_transport_uses_credential_header_and_records_tokens(monkeypatch):
    import json

    import httpx

    from app.agents import providers

    def response(request: httpx.Request):
        assert request.url.host == "api.openai.com"
        assert request.headers["Authorization"] == "Bearer unit-test-token"
        body = json.loads(request.content)
        assert "unit-test-token" not in str(body)
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"claims":[]}'}}],
            "usage": {"prompt_tokens": 64, "completion_tokens": 8},
        })

    client = httpx.AsyncClient
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(response), **kwargs))

    provider = providers.RemoteProvider("openai", "unit-test-token", "test-model", 1)
    assert "unit-test-token" not in repr(provider)
    assert (await provider.complete("Use the source", {"source": "value = 1"})).usage == Usage(64, 8)


def test_local_analysis_cites_call_named_by_question():
    source = (
        "def create_order(db, quantities):\n"
        "    validate(quantities)\n"
        "    prices = reserve_stock(db, quantities)\n"
        "    return total(prices)\n"
    )
    evidence = replace(EVIDENCE, content=source, start_line=1, symbol_name="create_order")
    draft = local_draft("analyze", [evidence], "How does create_order reserve stock?")
    answer, citations = render_claims(ground_claims(draft.claims, [evidence], {PATH: source}, SHA))

    assert "calls `reserve_stock`" in answer
    assert [(citation.path, citation.start_line) for citation in citations] == [(PATH, 3)]
