from array import array
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from time import monotonic, perf_counter
from typing import Any

from cryptography.fernet import InvalidToken
from sqlalchemy import Select, and_, func, insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.chunking.chunks import create_chunks
from app.embeddings.service import code_embedding_text, embed_texts, embedding_identity
from app.ingestion.archive import SourceArchive, SourceFile, read_archive
from app.ingestion.errors import IngestionError
from app.ingestion.github import github_archive, github_commit, parse_repository_url
from app.models import (
    CodeChunk, CodeSymbol, Commit, CommitFile, Dependency, Embedding, File, IndexingJob,
    Repository, RepositoryBranch, UsageMetric, new_id,
)
from app.parsing.dependencies import DependencyResolver
from app.parsing.parser import parse_code
from app.retrieval.lexical import build_search_text
from app.security.credentials import decrypt_credential
from app.workers.queue import Claim, ClaimLost, lock_claim, renew_claim

MAX_NEW_EMBEDDINGS = 24_000
_BATCH_SIZE = 32
_QUERY_BATCH = 400


@dataclass(frozen=True, slots=True)
class JobInput:
    repository_id: str
    branch: str
    ref: str | None
    archive: bytes | None
    source: str
    source_url: str | None
    credential: str | None
    indexed_sha: str | None
    previous_sha: str | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    archive: SourceArchive
    sha: str
    message: str | None
    date: datetime | None = None


@dataclass(frozen=True, slots=True)
class EmbeddingInput:
    chunk_id: str
    text: str


@dataclass(slots=True)
class PreparedSnapshot:
    file_ids: list[str] = field(default_factory=list)
    new_files: list[dict[str, Any]] = field(default_factory=list)
    chunks: list[dict[str, Any]] = field(default_factory=list)
    symbols: list[dict[str, Any]] = field(default_factory=list)
    dependencies: list[dict[str, Any]] = field(default_factory=list)
    inputs: list[EmbeddingInput] = field(default_factory=list)
    ast_files: int = 0
    chunk_count: int = 0


def _load_input(factory: sessionmaker[Session], claim: Claim) -> JobInput:
    with factory() as session:
        job = session.get(IndexingJob, claim.job_id)
        if job is None or job.attempts != claim.attempt or job.status != "processing":
            raise ClaimLost()
        repository = session.get(Repository, job.repository_id)
        if repository is None:
            raise ClaimLost()
        previous_sha = session.scalar(
            select(RepositoryBranch.head_commit_sha)
            .where(RepositoryBranch.repository_id == repository.id, RepositoryBranch.name == job.branch)
        )
        return JobInput(
            repository.id, job.branch, job.source_ref, job.archive, repository.source_type,
            repository.source_url, repository.github_credential, repository.indexed_commit_sha,
            previous_sha,
        )


def _commit_files(repository_id: str, sha: str) -> Select[tuple[File]]:
    return (
        select(File)
        .join(CommitFile, CommitFile.file_id == File.id)
        .join(Commit, Commit.id == CommitFile.commit_id)
        .where(Commit.repository_id == repository_id, Commit.sha == sha)
    )


def _stored_archive(
    factory: sessionmaker[Session], repository_id: str, sha: str,
) -> SourceArchive | None:
    with factory() as session:
        files = session.execute(
            _commit_files(repository_id, sha).with_only_columns(File.path, File.language, File.content, File.digest)
            .order_by(File.path)
        ).all()
    return SourceArchive([SourceFile(*file) for file in files], 0) if files else None


def _load_snapshot(factory: sessionmaker[Session], job: JobInput) -> Snapshot:
    if job.source == "github":
        if not job.source_url:
            raise IngestionError("This repository is missing its GitHub URL.")
        location = parse_repository_url(job.source_url)
        try:
            token = decrypt_credential(job.credential)
        except InvalidToken as exc:
            raise IngestionError("The stored GitHub credential could not be read. Reconnect this repository.") from exc
        commit = github_commit(location, job.ref or job.branch, token)
        archive = _stored_archive(factory, job.repository_id, commit.sha)
        if archive is None:
            archive = read_archive(github_archive(location, commit.sha, token), strip_root=True)
        return Snapshot(archive, commit.sha, commit.message, commit.date)

    if job.archive is not None:
        archive = read_archive(job.archive)
        return Snapshot(archive, archive.sha, "ZIP source snapshot")

    if job.indexed_sha:
        stored = _stored_archive(factory, job.repository_id, job.indexed_sha)
        if stored:
            return Snapshot(stored, job.indexed_sha, "ZIP source snapshot")

    raise IngestionError("Upload a ZIP archive to reindex this repository.")


def _prior_paths(
    session: Session, job: JobInput,
) -> dict[str, str]:
    if job.previous_sha is None:
        return {}
    paths = session.execute(
        _commit_files(job.repository_id, job.previous_sha).with_only_columns(File.path, File.digest)
    )
    return {path: digest for path, digest in paths}


def _known_files(
    session: Session, repository_id: str, files: list[SourceFile]
) -> dict[tuple[str, str], str]:
    known: dict[tuple[str, str], str] = {}
    digests = sorted({file.digest for file in files})
    for batch in batched(digests, _QUERY_BATCH):
        rows = session.execute(
            select(File.path, File.digest, File.id)
            .where(File.repository_id == repository_id, File.digest.in_(batch))
        )
        known.update({(path, digest): file_id for path, digest, file_id in rows})
    return known


def _previous_chunks(
    session: Session, file_ids: list[str], provider: str, output: PreparedSnapshot
) -> None:
    for batch in batched(file_ids, _QUERY_BATCH):
        output.chunk_count += session.scalar(
            select(func.count()).select_from(CodeChunk).where(CodeChunk.file_id.in_(batch))
        ) or 0
        chunks = session.execute(
            select(CodeChunk.id, CodeChunk.content, CodeChunk.symbol_name, File.path)
            .join(File, File.id == CodeChunk.file_id)
            .outerjoin(Embedding, and_(Embedding.chunk_id == CodeChunk.id, Embedding.provider == provider))
            .where(CodeChunk.file_id.in_(batch), Embedding.chunk_id.is_(None))
        )
        output.inputs.extend(
            EmbeddingInput(chunk_id, code_embedding_text(path, symbol_name, content))
            for chunk_id, content, symbol_name, path in chunks
        )


def _prepare_file(
    source: SourceFile, snapshot_sha: str, repository_id: str,
    resolver: DependencyResolver, output: PreparedSnapshot,
) -> None:
    file_id = new_id()
    output.file_ids.append(file_id)
    output.new_files.append({
        "id": file_id, "repository_id": repository_id, "path": source.path,
        "digest": source.digest, "language": source.language, "content": source.content,
        "line_count": source.line_count,
    })
    parsed = parse_code(source.content, source.language, source.path)
    output.ast_files += int(parsed.has_syntax_tree)
    for symbol in parsed.symbols:
        output.symbols.append({
            "file_id": file_id, "name": symbol.name, "qualified_name": symbol.qualified_name,
            "kind": symbol.kind, "start_line": symbol.start_line, "end_line": symbol.end_line,
            "signature": symbol.signature, "parent_name": symbol.parent_name,
        })
    for dependency in parsed.dependencies:
        path = dependency.target_path or resolver.resolve(source.path, dependency.target, dependency.kind)
        output.dependencies.append({
            "file_id": file_id, "target": dependency.target, "kind": dependency.kind,
            "start_line": dependency.start_line, "target_path": path,
        })
    for chunk in create_chunks(source.content, parsed.symbols):
        chunk_id = new_id()
        output.chunks.append({
            "id": chunk_id, "file_id": file_id, "repository_id": repository_id,
            "commit_sha": snapshot_sha, "content": chunk.content, "symbol_name": chunk.symbol_name,
            "symbol_type": chunk.symbol_type, "start_line": chunk.start_line, "end_line": chunk.end_line,
            "search_text": build_search_text(source.path, chunk.symbol_name, chunk.content),
        })
        output.inputs.append(
            EmbeddingInput(chunk_id, code_embedding_text(source.path, chunk.symbol_name, chunk.content))
        )
        output.chunk_count += 1


def _check_embedding_limit(output: PreparedSnapshot) -> None:
    if len(output.inputs) > MAX_NEW_EMBEDDINGS:
        raise IngestionError("This revision exceeds the per-job embedding limit.", 413)


def _prepare(
    factory: sessionmaker[Session], job: JobInput, snapshot: Snapshot, provider: str,
) -> tuple[PreparedSnapshot, dict[str, int]]:
    files = snapshot.archive.files
    output = PreparedSnapshot()
    with factory() as session:
        previous = _prior_paths(session, job)
        stored = _known_files(session, job.repository_id, files)
        reused = [
            file_id for source in files
            if (file_id := stored.get((source.path, source.digest))) is not None
        ]
        output.file_ids.extend(reused)
        _previous_chunks(session, reused, provider, output)
    _check_embedding_limit(output)

    resolver = DependencyResolver(source.path for source in files)
    for source in files:
        if (source.path, source.digest) not in stored:
            _prepare_file(source, snapshot.sha, job.repository_id, resolver, output)
            _check_embedding_limit(output)

    current = {source.path: source.digest for source in files}
    stats = {
        "files": len(files),
        "chunks": output.chunk_count,
        "added": len(current.keys() - previous.keys()),
        "modified": sum(previous[path] != current[path] for path in previous.keys() & current.keys()),
        "deleted": len(previous.keys() - current.keys()),
        "reused": len(reused),
        "skipped": snapshot.archive.skipped,
        "embeddings": len(output.inputs),
        "ast_files": output.ast_files,
    }
    return output, stats


def _embed(
    factory: sessionmaker[Session], claim: Claim, inputs: list[EmbeddingInput],
) -> list[tuple[str, array]]:
    vectors: list[tuple[str, array]] = []
    next_renewal = monotonic() + 60
    for batch in batched(inputs, _BATCH_SIZE):
        if monotonic() >= next_renewal:
            renew_claim(factory, claim)
            next_renewal = monotonic() + 60
        embedded = embed_texts([item.text for item in batch])
        if len(embedded) != len(batch):
            raise IngestionError("The embedding provider returned an incomplete batch.", 502)
        vectors.extend((item.chunk_id, array("f", vector)) for item, vector in zip(batch, embedded))
    return vectors


def _persist(
    factory: sessionmaker[Session], claim: Claim, snapshot: Snapshot, prepared: PreparedSnapshot,
    provider: str, vectors: list[tuple[str, array]], stats: dict[str, int], duration_ms: int,
) -> None:
    with factory.begin() as session:
        job = lock_claim(session, claim)
        repository = session.get(Repository, job.repository_id)
        if repository is None:
            raise ClaimLost()
        commit = session.scalar(
            select(Commit).where(Commit.repository_id == repository.id, Commit.sha == snapshot.sha)
        )
        if commit is None:
            commit = Commit(
                repository_id=repository.id, sha=snapshot.sha, message=snapshot.message,
                created_at=snapshot.date or datetime.now(UTC),
            )
            session.add(commit)
            session.flush()

            for model, records in (
                (File, prepared.new_files), (CodeChunk, prepared.chunks),
                (CodeSymbol, prepared.symbols), (Dependency, prepared.dependencies),
                (CommitFile, [{"commit_id": commit.id, "file_id": file_id} for file_id in prepared.file_ids]),
            ):
                for batch in batched(records, _QUERY_BATCH):
                    session.execute(insert(model), list(batch))

        for batch in batched(vectors, _BATCH_SIZE):
            session.execute(
                insert(Embedding),
                [{"chunk_id": chunk_id, "provider": provider, "vector": vector.tolist()} for chunk_id, vector in batch],
            )

        now = datetime.now(UTC)
        branch = session.scalar(
            select(RepositoryBranch)
            .where(RepositoryBranch.repository_id == repository.id, RepositoryBranch.name == job.branch)
        )
        if branch is None:
            branch = RepositoryBranch(repository_id=repository.id, name=job.branch)
            session.add(branch)
        branch.head_commit_sha = snapshot.sha
        branch.updated_at = now
        repository.indexed_commit_sha = snapshot.sha
        repository.indexed_at = now
        repository.file_count = stats["files"]
        repository.chunk_count = stats["chunks"]
        job.status = "completed"
        job.commit_sha = snapshot.sha
        job.stats = stats
        job.finished_at = now
        job.lease_until = None
        job.archive = None
        session.add(UsageMetric(
            user_id=repository.owner_id, repository_id=repository.id, operation="index",
            input_tokens=sum(max(1, len(item.text) // 4) for item in prepared.inputs),
            duration_ms=duration_ms, details={"provider": provider, **stats},
        ))


def run_index(factory: sessionmaker[Session], claim: Claim) -> dict[str, int]:
    started = perf_counter()
    job = _load_input(factory, claim)
    snapshot = _load_snapshot(factory, job)
    provider = embedding_identity()
    prepared, stats = _prepare(factory, job, snapshot, provider)
    renew_claim(factory, claim)
    vectors = _embed(factory, claim, prepared.inputs)
    _persist(
        factory, claim, snapshot, prepared, provider, vectors, stats,
        round((perf_counter() - started) * 1000),
    )
    return stats
