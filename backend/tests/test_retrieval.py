import hashlib
import math
import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.chunking.chunks import SourceChunk, create_chunks
from app.core.config import Settings
from app.database.base import Base
from app.embeddings import service as embeddings
from app.models import CodeChunk, Commit, CommitFile, Embedding, File, Repository, User
from app.parsing.parser import parse_code
from app.retrieval import cache, service
from app.retrieval.evaluate import evaluate, read_cases
from app.retrieval.lexical import build_search_text


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    settings = Settings(_env_file=None, embedding_provider="local", redis_url=None)
    monkeypatch.setattr(embeddings, "get_settings", lambda: settings)
    monkeypatch.setattr(cache, "get_settings", lambda: settings)
    url = os.getenv("CODEATLAS_RETRIEVAL_TEST_DATABASE_URL", "sqlite://")
    engine = create_engine(url)
    schema = None
    if engine.dialect.name == "postgresql":
        schema = f"retrieval_{uuid4().hex}"
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            connection.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        with engine.connect().execution_options(schema_translate_map={None: schema}) as connection:
            Base.metadata.create_all(connection)
            connection.commit()
            with Session(connection) as session:
                yield session
    finally:
        if schema:
            with engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        engine.dispose()


def _repository(db: Session, name: str) -> Repository:
    user = User(email=f"{name}@test.invalid", name=name, password_hash="test")
    db.add(user)
    db.flush()
    repository = Repository(owner_id=user.id, name=name, source_type="zip")
    db.add(repository)
    db.flush()
    return repository


def _snapshot(db: Session, repository: Repository, sha: str) -> Commit:
    commit = Commit(repository_id=repository.id, sha=sha)
    repository.indexed_commit_sha = sha
    db.add(commit)
    db.flush()
    return commit


def _file(
    db: Session,
    repository: Repository,
    commit: Commit,
    path: str,
    content: str,
    *,
    name: str | None = None,
    language: str = "python",
    parse: bool = False,
) -> File:
    lines = content.splitlines()
    file = File(
        repository_id=repository.id,
        path=path,
        digest=hashlib.sha256(content.encode()).hexdigest(),
        language=language,
        content=content,
        line_count=len(lines),
    )
    db.add(file)
    db.flush()
    db.add(CommitFile(commit_id=commit.id, file_id=file.id))
    if parse:
        sources = create_chunks(content, parse_code(content, language, path).symbols)
    else:
        sources = [SourceChunk(content, 1, len(lines), name, "function" if name else None)]
    chunks = [
        CodeChunk(
            file_id=file.id,
            repository_id=repository.id,
            commit_sha=commit.sha,
            symbol_name=source.symbol_name,
            symbol_type=source.symbol_type,
            start_line=source.start_line,
            end_line=source.end_line,
            content=source.content,
            search_text=build_search_text(path, source.symbol_name, source.content),
        )
        for source in sources
    ]
    db.add_all(chunks)
    db.flush()
    vectors = embeddings.embed_texts([embeddings.code_embedding_text(path, chunk.symbol_name, chunk.content) for chunk in chunks])
    db.add_all(
        Embedding(chunk_id=chunk.id, provider=embeddings.embedding_identity(), vector=vector)
        for chunk, vector in zip(chunks, vectors, strict=True)
    )
    return file


def test_snapshot_scope_metadata_and_cache(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    repository = _repository(db, "main")
    previous = _snapshot(db, repository, "previous")
    old_file = _file(db, repository, previous, "auth/login.py", "def login():\n    return 'legacyAuthentication'", name="login")
    reused = _file(db, repository, previous, "auth/token.py", "def issueToken():\n    return token", name="issueToken")
    current = _snapshot(db, repository, "current")
    new_file = _file(db, repository, current, "auth/login.py", "def login():\n    return 'passwordLogin'", name="login")
    db.add(CommitFile(commit_id=current.id, file_id=reused.id))
    _file(db, repository, current, "Auth/Login.java", "String passwordLogin() { return password; }", language="java")
    stranger = _repository(db, "other")
    _file(db, stranger, _snapshot(db, stranger, "current"), "auth/private.py", "def passwordLogin():\n    return 'private'")
    db.commit()

    evidence = service.retrieve(db, repository.id, "passwordLogin", path="auth/", language="python", limit=1)
    assert [hit.file_path for hit in evidence] == [new_file.path]
    assert evidence[0].commit_sha == "current"
    assert evidence[0].content == new_file.content
    assert evidence[0].start_line == 1
    assert evidence[0].end_line == 2
    assert service.retrieve(db, repository.id, "legacyAuthentication", commit_sha="previous")[0].content == old_file.content
    assert service.retrieve(db, repository.id, "issue token", path="auth/token.py")[0].commit_sha == "current"
    assert service.retrieve(db, repository.id, "passwordLogin", path="Auth/", language="python") == []

    def fail_if_called(*_args: object, **_kwargs: object) -> list[list[float]]:
        pytest.fail("a cache hit should not request another embedding")

    monkeypatch.setattr(service, "embed_texts", fail_if_called)
    assert service.retrieve(db, repository.id, "passwordLogin", path="auth/", language="python", limit=1) == evidence


def test_context_budget_preserves_original_line_numbers(db: Session) -> None:
    repository = _repository(db, "budget")
    commit = _snapshot(db, repository, "current")
    lines = ["    # " + "scope unrelated padding " * 24 for _ in range(12)]
    lines[6] = "def sessionFactory(): return connect()"
    file = _file(db, repository, commit, "db/session.py", "\n".join(lines), name="sessionFactory")
    db.commit()

    [hit] = service.retrieve(db, repository.id, "session factory", token_budget=60)
    assert hit.start_line == hit.end_line == 7
    assert hit.content == file.content.splitlines(keepends=True)[6]
    assert service.estimate_tokens(hit.content) < 60
    assert service.retrieve(db, repository.id, "session factory", token_budget=2) == []


def test_lexical_fallback_when_provider_fails(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    repository = _repository(db, "fallback")
    commit = _snapshot(db, repository, "current")
    _file(db, repository, commit, "service.py", "def generateInvoice():\n    return invoice", name="generateInvoice")
    db.commit()

    def unavailable(*_args: object, **_kwargs: object) -> list[list[float]]:
        raise embeddings.EmbeddingError("provider temporarily unavailable")

    monkeypatch.setattr(service, "embed_texts", unavailable)
    assert service.retrieve(db, repository.id, "generate invoice")[0].file_path == "service.py"


def test_vector_similarity_can_return_evidence_without_keyword_overlap(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = _repository(db, "semantic")
    commit = _snapshot(db, repository, "current")
    file = _file(db, repository, commit, "db/service.py", "def backend_connection():\n    return adapter.connect()")
    db.commit()
    matched_vector = db.scalar(select(Embedding.vector).join(CodeChunk).where(CodeChunk.file_id == file.id))
    assert matched_vector is not None
    monkeypatch.setattr(service, "embed_texts", lambda *_args, **_kwargs: [list(matched_vector)])
    assert service.retrieve(db, repository.id, "open storage link")[0].file_path == file.path


def test_explicit_file_scope_supplies_context_for_a_broad_request(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    repository = _repository(db, "selected")
    commit = _snapshot(db, repository, "current")
    _file(db, repository, commit, "models/order.py", "class Order:\n    id: str")
    _file(db, repository, commit, "models/customer.py", "class Customer:\n    id: str")
    db.commit()

    def unavailable(*_args: object, **_kwargs: object) -> list[list[float]]:
        raise embeddings.EmbeddingError("provider temporarily unavailable")

    monkeypatch.setattr(service, "embed_texts", unavailable)
    evidence = service.retrieve(db, repository.id, "review this file", path="models/order.py")
    assert [hit.file_path for hit in evidence] == ["models/order.py"]


def test_meridian_benchmark_recall_and_mrr(db: Session) -> None:
    repository = _repository(db, "meridian")
    commit = _snapshot(db, repository, "current")
    fixture_root = Path(__file__).parent.parent / "app/sample/meridian-commerce"
    for path in sorted(fixture_root.rglob("*.py")):
        _file(db, repository, commit, path.relative_to(fixture_root).as_posix(), path.read_text(encoding="utf-8"), parse=True)
    db.commit()
    cases = read_cases(Path(__file__).parent / "fixtures/meridian_retrieval.json")
    metrics = evaluate(cases, lambda query, k: service.retrieve(db, repository.id, query, limit=k), k=3)
    assert metrics.recall_at_k >= 0.8, metrics
    assert metrics.mrr_at_k >= 0.6, metrics
    assert math.isfinite(metrics.mrr_at_k)
    print(f"Meridian Recall@{metrics.k}={metrics.recall_at_k:.3f} MRR@{metrics.k}={metrics.mrr_at_k:.3f}")
