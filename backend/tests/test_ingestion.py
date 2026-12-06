import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from stat import S_IFLNK
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.chunking.chunks import create_chunks
from app.core.config import get_settings
from app.database.session import build_engine, init_db
from app.embeddings.service import EmbeddingError
from app.ingestion.archive import read_archive, validate_zip
from app.ingestion.errors import IngestionError
from app.ingestion.github import github_archive, github_repository, parse_repository_url
from app.ingestion.service import queue_index
from app.ingestion.webhooks import parse_github_push, queue_github_push, verify_github_signature
from app.models import CodeChunk, Commit, CommitFile, Embedding, File, IndexingJob, Repository, User
from app.parsing.dependencies import DependencyResolver
from app.parsing.parser import parse_code
from app.workers.queue import ClaimLost, claim_next, renew_claim
from app.workers.run import process_one


def zip_payload(files: dict[str, str]) -> bytes:
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return stream.getvalue()


@pytest.mark.parametrize("path", ["../source.py", "/source.py", "C:/source.py", "data\\source.py", "dir/../source.py"])
def test_archive_rejects_unsafe_entry_paths(path: str) -> None:
    with pytest.raises(IngestionError, match="unsafe file path"):
        validate_zip(zip_payload({path: "pass\n"}))


def test_archive_rejects_symlinks_and_file_directory_conflicts() -> None:
    stream = BytesIO()
    link = ZipInfo("demo/linked.py")
    link.create_system = 3
    link.external_attr = (S_IFLNK | 0o777) << 16
    with ZipFile(stream, "w") as archive:
        archive.writestr(link, "../private.py")
    with pytest.raises(IngestionError, match="links or special files"):
        validate_zip(stream.getvalue())
    with pytest.raises(IngestionError, match="conflicting"):
        validate_zip(zip_payload({"demo": "file", "demo/code.py": "pass\n"}))


def test_archive_hashes_indexable_files_in_canonical_order() -> None:
    files = {
        "code/start.py": "print('hello')\n",
        "code/about.md": "# About\n",
        "code/.env": "TOKEN=example",
        "code/node_modules/library/index.js": "export default 1\n",
    }
    first = read_archive(zip_payload(files), strip_root=True)
    second = read_archive(zip_payload(dict(reversed(list(files.items())))), strip_root=True)
    assert [entry.path for entry in first.files] == ["about.md", "start.py"]
    assert first.skipped == 2
    assert first.sha == second.sha


def test_python_ast_and_chunks_preserve_source_lines() -> None:
    path = "project/routes/orders.py"
    source = (
        "from ..services.orders import create_order\n\n"
        "class Order(Base):\n"
        "    def label(self):\n"
        "        return 'Order'\n\n"
        "@router.post('/orders')\n"
        "def post_order():\n"
        "    return create_order()\n"
    )
    result = parse_code(source, "python", path)
    assert result.has_syntax_tree
    assert [(s.qualified_name, s.kind, s.start_line, s.end_line) for s in result.symbols] == [
        ("Order", "database_model", 3, 5),
        ("Order.label", "method", 4, 5),
        ("post_order", "endpoint", 7, 9),
    ]
    resolver = DependencyResolver(
        ["project/services/orders.py", "project/routes/orders.py", "project/models/orders.py"]
    )
    assert ("..services.orders.create_order", "call", 9) in {
        (d.target, d.kind, d.start_line) for d in result.dependencies
    }
    assert resolver.resolve(path, "..services.orders.create_order", "call") == "project/services/orders.py"
    lines = source.splitlines(keepends=True)
    chunks = create_chunks(source, result.symbols)
    assert [(chunk.symbol_name, chunk.start_line, chunk.end_line) for chunk in chunks] == [
        (None, 1, 2), ("Order", 3, 3), ("Order.label", 4, 5), ("post_order", 7, 9),
    ]
    assert all(chunk.content == "".join(lines[chunk.start_line - 1 : chunk.end_line]) for chunk in chunks)


@pytest.mark.parametrize(
    ("language", "path", "source", "expected"),
    [
        (
            "java", "Api.java",
            "interface Runner {}\nclass Api implements Runner { @GetMapping void run() {} }",
            {"Runner": "interface", "Api": "class", "Api.run": "endpoint"},
        ),
        (
            "typescript", "api.ts",
            "import { output as write } from './service';\nconst run = () => write();\n",
            {"run": "function"},
        ),
    ],
)
def test_language_specific_grammars(language: str, path: str, source: str, expected: dict[str, str]) -> None:
    result = parse_code(source, language, path)
    assert result.has_syntax_tree
    assert {symbol.qualified_name: symbol.kind for symbol in result.symbols} == expected


def test_github_transport_drops_pat_on_codeload_redirect() -> None:
    sha = "a" * 40
    payload = zip_payload({"demo/demo.py": "pass\n"})
    observed: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append((request.url.host, request.headers.get("Authorization")))
        if request.url.host == "api.github.com":
            return httpx.Response(302, headers={"location": f"https://codeload.github.com/a/b/{sha}"})
        return httpx.Response(200, content=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert github_archive(parse_repository_url("https://github.com/a/b"), sha, "mock-pat", client=client) == payload
    assert observed == [("api.github.com", "Bearer mock-pat"), ("codeload.github.com", None)]


def test_github_rejects_unexpected_location_and_surfaces_rate_limit() -> None:
    with pytest.raises(IngestionError):
        parse_repository_url("https://github.com@external.invalid/a/b")
    location = parse_repository_url("a/b")
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        302, headers={"location": "https://external.invalid/a/b"},
    ))) as client:
        with pytest.raises(IngestionError, match="unexpected archive location"):
            github_archive(location, "b" * 40, client=client)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        403, headers={"x-ratelimit-remaining": "0"},
    ))) as client:
        with pytest.raises(IngestionError) as rejected:
            github_repository(location, client=client)
        assert rejected.value.status_code == 429


@pytest.fixture
def factory(tmp_path):
    engine = build_engine(f"sqlite:///{tmp_path / 'index.db'}")
    init_db(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def create_repository(factory, source: str = "zip") -> str:
    with factory.begin() as session:
        user = User(name="Developer", email="agent@example.test", password_hash="test")
        session.add(user)
        session.flush()
        repository = Repository(
            name="Demo", owner_id=user.id, source_type=source,
            source_url="https://github.com/example/demo" if source == "github" else None,
        )
        session.add(repository)
        session.flush()
        return repository.id


def queue_zip(factory, repository_id: str, files: dict[str, str]) -> str:
    with factory.begin() as session:
        job = queue_index(
            session, session.get(Repository, repository_id), archive=zip_payload(files),
        )
        return job.id


def files_at_commit(session, sha: str) -> dict[str, str]:
    rows = session.execute(
        select(File.path, File.id)
        .join(CommitFile, CommitFile.file_id == File.id)
        .join(Commit, Commit.id == CommitFile.commit_id)
        .where(Commit.sha == sha)
    )
    return {path: file_id for path, file_id in rows}


def test_incremental_worker_reuses_files_chunks_and_vectors(factory) -> None:
    repo_id = create_repository(factory)
    original = {"unchanged.py": "def keep():\n    return 1\n", "edit.py": "pass\n", "gone.py": "pass\n"}
    first_id = queue_zip(factory, repo_id, original)
    assert process_one(factory)
    with factory() as session:
        first_job = session.get(IndexingJob, first_id)
        assert first_job.status == "completed"
        assert first_job.archive is None
        first_sha = first_job.commit_sha
        old_files = files_at_commit(session, first_sha)
        kept_chunk = session.scalar(select(CodeChunk.id).where(CodeChunk.file_id == old_files["unchanged.py"]))
    second_id = queue_zip(factory, repo_id, {"unchanged.py": original["unchanged.py"], "edit.py": "x = 1\n", "new.py": "x = 2\n"})
    assert process_one(factory)
    with factory() as session:
        second_job = session.get(IndexingJob, second_id)
        assert second_job.status == "completed"
        assert {name: second_job.stats[name] for name in ("added", "modified", "deleted", "reused", "embeddings")} == {
            "added": 1, "modified": 1, "deleted": 1, "reused": 1, "embeddings": 2,
        }
        new_files = files_at_commit(session, second_job.commit_sha)
        assert new_files["unchanged.py"] == old_files["unchanged.py"]
        assert new_files["edit.py"] != old_files["edit.py"]
        assert "gone.py" not in new_files
        assert "gone.py" in files_at_commit(session, first_sha)
        assert session.scalar(select(Embedding.chunk_id).where(Embedding.chunk_id == kept_chunk)) == kept_chunk


def test_index_failure_keeps_last_completed_revision(factory, monkeypatch) -> None:
    repo_id = create_repository(factory)
    queue_zip(factory, repo_id, {"source.py": "x = 1\n"})
    assert process_one(factory)
    with factory() as session:
        prior_sha = session.get(Repository, repo_id).indexed_commit_sha

    def failed_embed(_):
        raise EmbeddingError("test provider is down")

    monkeypatch.setattr("app.workers.indexer.embed_texts", failed_embed)
    job_id = queue_zip(factory, repo_id, {"source.py": "x = 2\n"})
    assert process_one(factory)
    with factory() as session:
        job = session.get(IndexingJob, job_id)
        assert job.status == "failed"
        assert job.archive is None
        assert job.error == "test provider is down"
        assert session.get(Repository, repo_id).indexed_commit_sha == prior_sha
        assert len(session.scalars(select(File.id)).all()) == 1


def test_queue_recovers_expired_worker_and_fences_stale_claims(factory) -> None:
    repo_id = create_repository(factory)
    job_id = queue_zip(factory, repo_id, {"source.py": "pass\n"})
    original = claim_next(factory)
    assert original and original.attempt == 1
    assert claim_next(factory) is None
    with pytest.raises(IngestionError, match="already active"):
        queue_zip(factory, repo_id, {"source.py": "x = 1\n"})
    with factory.begin() as session:
        session.get(IndexingJob, job_id).lease_until = datetime.now(UTC) - timedelta(minutes=1)
    retried = claim_next(factory)
    assert retried and retried.job_id == original.job_id and retried.attempt == 2
    with pytest.raises(ClaimLost):
        renew_claim(factory, original)


def test_webhooks_require_valid_signing_and_queue_the_matching_repository(factory, monkeypatch) -> None:
    create_repository(factory, source="github")
    with monkeypatch.context() as context:
        context.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()
        try:
            payload = json.dumps({
                "ref": "refs/heads/main", "after": "b" * 40,
                "repository": {"full_name": "example/demo"},
            }).encode()
            signature = "sha256=" + hmac.new(b"test-secret", payload, hashlib.sha256).hexdigest()
            verify_github_signature(payload, signature)
            with pytest.raises(IngestionError, match="signature is invalid"):
                verify_github_signature(payload + b" ", signature)
            push = parse_github_push(payload)
            assert push is not None
            with factory.begin() as session:
                assert queue_github_push(session, push) == 1
                assert queue_github_push(session, push) == 0
        finally:
            get_settings.cache_clear()
