from collections import Counter
from datetime import UTC
from pathlib import PurePosixPath
from typing import Annotated, TypeVar

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.auth import demo_archive
from app.core.config import get_settings
from app.ingestion.archive import MAX_ARCHIVE_BYTES, validate_zip
from app.ingestion.github import (
    GitHubBranch,
    GitHubCommit,
    github_branches,
    github_commits,
    github_repository,
    parse_repository_url,
)
from app.ingestion.metadata import cached_metadata
from app.ingestion.service import queue_index
from app.models import CodeSymbol, Commit, Dependency, File, IndexingJob, Repository, RepositoryBranch
from app.repositories.architecture import build_architecture, resolve_target
from app.repositories.snapshots import get_snapshot_sha, snapshot_files
from app.schemas.repositories import (
    ArchitectureResponse,
    CreateGitHubRepository,
    CreateZipRepository,
    DependencyResponse,
    FileResponse,
    JobResponse,
    LanguageResponse,
    Page,
    ReindexRequest,
    RepositoryResponse,
    SearchResponse,
    SearchResult,
    SourceResponse,
    StructureResponse,
    SymbolResponse,
)
from app.security.auth import CurrentUser, Database
from app.security.credentials import decrypt_credential, encrypt_credential
from app.security.rate_limit import enforce

router = APIRouter(prefix="/repositories", tags=["repositories"])
CommitSha = Annotated[str | None, Query(pattern=r"^[0-9a-fA-F]{40}([0-9a-fA-F]{24})?$")]
SourcePath = Annotated[str, Query(min_length=1, max_length=700)]
OptionalSourcePath = Annotated[str | None, Query(min_length=1, max_length=700)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Schema = TypeVar("Schema", bound=BaseModel)

_IMPORT_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": CreateGitHubRepository.model_json_schema()},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "name": {"type": "string", "maxLength": 150},
                    },
                }
            },
        },
    },
}


def get_owned_repository(db: Session, repository_id: str, user_id: str) -> Repository:
    repository = db.scalar(
        select(Repository).where(Repository.id == repository_id, Repository.owner_id == user_id)
    )
    if repository is None:
        raise HTTPException(404, "Repository not found")
    return repository


def owned_repository(repository_id: str, user: CurrentUser, db: Database) -> Repository:
    return get_owned_repository(db, repository_id, user.id)


OwnedRepository = Annotated[Repository, Depends(owned_repository)]


def latest_status_query():
    return (
        select(IndexingJob.status)
        .where(IndexingJob.repository_id == Repository.id)
        .order_by(IndexingJob.created_at.desc(), IndexingJob.id.desc())
        .limit(1)
        .correlate(Repository)
        .scalar_subquery()
    )


def latest_job(db: Session, repository_id: str) -> IndexingJob | None:
    return db.scalar(
        select(IndexingJob)
        .where(IndexingJob.repository_id == repository_id)
        .order_by(IndexingJob.created_at.desc(), IndexingJob.id.desc())
        .limit(1)
    )


def repository_response(repository: Repository, status: str | None) -> RepositoryResponse:
    return RepositoryResponse.model_validate(repository).model_copy(update={"index_status": status})


def validate_payload(schema: type[Schema], value: object) -> Schema:
    try:
        return schema.model_validate(value)
    except ValidationError as exc:
        errors = [
            {**error, "loc": ("body", *error["loc"])}
            for error in exc.errors(include_input=False, include_context=False)
        ]
        raise RequestValidationError(errors) from exc


async def read_json(request: Request, allow_empty: bool = False) -> object:
    if allow_empty and not await request.body():
        return {}
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Expected a JSON request body") from exc


async def read_archive(request: Request) -> tuple[bytes, str, str | None]:
    async with request.form(max_files=1, max_fields=2, max_part_size=2048) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(422, "The multipart form must contain a ZIP file field named file")
        payload = await upload.read(MAX_ARCHIVE_BYTES + 1)
        if len(payload) > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "ZIP archive exceeds the upload limit")
        name = validate_payload(CreateZipRepository, {"name": form.get("name") or None}).name
        filename = PurePosixPath((upload.filename or "repository.zip").replace("\\", "/")).stem
    await run_in_threadpool(validate_zip, payload)
    return payload, filename[:150] or "Repository", name


def commit_queue(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The repository changed while the request was processing") from exc


@router.post("", response_model=RepositoryResponse, status_code=201, openapi_extra=_IMPORT_OPENAPI)
async def create_repository(request: Request, user: CurrentUser, db: Database) -> RepositoryResponse:
    archive = None
    if request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        enforce(request, "zip-import", user.id, 12)
        archive, filename, name = await read_archive(request)
        repository = Repository(owner_id=user.id, name=name or filename, source_type="zip")
        branch = None
    else:
        enforce(request, "github-import", user.id, get_settings().github_rate_limit)
        payload = validate_payload(CreateGitHubRepository, await read_json(request))
        location = parse_repository_url(payload.url)
        github_token = payload.github_token.get_secret_value() if payload.github_token else None
        metadata = await run_in_threadpool(github_repository, location, github_token)
        repository = Repository(
            owner_id=user.id,
            name=payload.name or metadata.name,
            source_type="github",
            source_url=metadata.url,
            description=metadata.description,
            is_private=metadata.private,
            default_branch=metadata.default_branch,
            github_credential=encrypt_credential(github_token),
        )
        branch = payload.branch
    db.add(repository)
    db.flush()
    job = queue_index(db, repository, branch=branch, archive=archive)
    commit_queue(db)
    return repository_response(repository, job.status)


@router.get("", response_model=Page[RepositoryResponse])
def list_repositories(
    user: CurrentUser, db: Database, limit: Limit = 50, offset: Offset = 0
) -> Page[RepositoryResponse]:
    where = Repository.owner_id == user.id
    total = db.scalar(select(func.count()).select_from(Repository).where(where)) or 0
    rows = db.execute(
        select(Repository, latest_status_query())
        .where(where)
        .order_by(Repository.updated_at.desc(), Repository.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page[RepositoryResponse](
        total=total,
        limit=limit,
        offset=offset,
        items=[repository_response(repository, status) for repository, status in rows],
    )


@router.get("/{repository_id}", response_model=RepositoryResponse)
def repository_detail(repository: OwnedRepository, db: Database) -> RepositoryResponse:
    job = latest_job(db, repository.id)
    return repository_response(repository, job.status if job else None)


@router.delete("/{repository_id}", status_code=204)
def delete_repository(repository: OwnedRepository, db: Database) -> None:
    db.delete(repository)
    db.commit()


@router.post("/{repository_id}/index", response_model=JobResponse, status_code=202)
async def index_repository(
    request: Request, repository: OwnedRepository, user: CurrentUser, db: Database
) -> IndexingJob:
    archive = None
    if repository.source_type == "zip":
        enforce(request, "zip-import", user.id, 12)
        if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
            raise HTTPException(422, "Upload a replacement ZIP to reindex this repository")
        archive, _, _ = await read_archive(request)
        payload = ReindexRequest()
    elif repository.source_type == "demo":
        enforce(request, "demo-reindex", user.id, 6)
        archive = await run_in_threadpool(demo_archive, get_settings().demo_archive_path)
        payload = ReindexRequest()
    else:
        enforce(request, "github-index", user.id, get_settings().github_rate_limit)
        payload = validate_payload(ReindexRequest, await read_json(request, allow_empty=True))
    job = queue_index(db, repository, branch=payload.branch, ref=payload.ref, archive=archive)
    commit_queue(db)
    return job


@router.get("/{repository_id}/index-status", response_model=JobResponse | None)
def index_status(repository: OwnedRepository, db: Database) -> IndexingJob | None:
    return latest_job(db, repository.id)


def repository_token(repository: Repository) -> str | None:
    try:
        return decrypt_credential(repository.github_credential)
    except InvalidToken as exc:
        raise HTTPException(503, "GitHub authorization needs to be restored") from exc


@router.get("/{repository_id}/branches", response_model=list[GitHubBranch])
def branches(
    request: Request, repository: OwnedRepository, user: CurrentUser, db: Database, limit: Limit = 30
) -> list[GitHubBranch]:
    if repository.source_type == "github" and repository.source_url:
        enforce(request, "github-metadata", user.id, get_settings().github_rate_limit)
        location = parse_repository_url(repository.source_url)
        return cached_metadata(
            (repository.id, "branches", repository.indexed_commit_sha, None, limit),
            lambda: github_branches(location, repository_token(repository), limit=limit),
        )
    rows = db.scalars(
        select(RepositoryBranch)
        .where(RepositoryBranch.repository_id == repository.id, RepositoryBranch.head_commit_sha.is_not(None))
        .order_by(RepositoryBranch.name)
        .limit(limit)
    )
    return [GitHubBranch(row.name, row.head_commit_sha) for row in rows]


@router.get("/{repository_id}/commits", response_model=list[GitHubCommit])
def commits(
    request: Request,
    repository: OwnedRepository,
    user: CurrentUser,
    db: Database,
    branch: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    limit: Limit = 30,
) -> list[GitHubCommit]:
    if repository.source_type == "github" and repository.source_url:
        enforce(request, "github-metadata", user.id, get_settings().github_rate_limit)
        location = parse_repository_url(repository.source_url)
        ref = branch or repository.default_branch
        return cached_metadata(
            (repository.id, "commits", repository.indexed_commit_sha, ref, limit),
            lambda: github_commits(location, ref, repository_token(repository), limit=limit),
        )
    rows = db.scalars(
        select(Commit)
        .where(Commit.repository_id == repository.id)
        .order_by(Commit.created_at.desc())
        .limit(limit)
    )
    return [
        GitHubCommit(row.sha, row.message or "Archive snapshot", row.created_at.astimezone(UTC)
                     if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC))
        for row in rows
    ]


@router.get("/{repository_id}/structure", response_model=StructureResponse)
def structure(
    repository: OwnedRepository, db: Database, commit_sha: CommitSha = None
) -> StructureResponse:
    sha = get_snapshot_sha(db, repository, commit_sha)
    files = db.execute(
        snapshot_files(db, repository.id, sha)
        .with_only_columns(File.path, File.language, File.line_count)
        .order_by(File.path)
    ).all()
    languages = Counter(file.language for file in files)
    return StructureResponse(
        files=[FileResponse.model_validate(file) for file in files],
        languages=[LanguageResponse(name=name, files=count) for name, count in languages.most_common()],
        commit_sha=sha,
    )


@router.get("/{repository_id}/file", response_model=SourceResponse)
def source(
    repository: OwnedRepository, db: Database, path: SourcePath, commit_sha: CommitSha = None
) -> SourceResponse:
    sha = get_snapshot_sha(db, repository, commit_sha)
    file = db.scalar(snapshot_files(db, repository.id, sha).where(File.path == path))
    if file is None or sha is None:
        raise HTTPException(404, "Source file not found in this snapshot")
    return SourceResponse(
        path=file.path,
        language=file.language,
        line_count=file.line_count,
        content=file.content,
        commit_sha=sha,
    )


@router.get("/{repository_id}/symbols", response_model=Page[SymbolResponse])
def symbols(
    repository: OwnedRepository,
    db: Database,
    path: OptionalSourcePath = None,
    commit_sha: CommitSha = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> Page[SymbolResponse]:
    sha = get_snapshot_sha(db, repository, commit_sha)
    query = snapshot_files(db, repository.id, sha).join(CodeSymbol, CodeSymbol.file_id == File.id)
    if path:
        query = query.where(File.path == path)
    total = db.scalar(query.with_only_columns(func.count(), maintain_column_froms=True)) or 0
    rows = db.execute(
        query.with_only_columns(
            CodeSymbol.id, File.path, CodeSymbol.name, CodeSymbol.qualified_name, CodeSymbol.kind,
            CodeSymbol.start_line, CodeSymbol.end_line, CodeSymbol.signature, CodeSymbol.parent_name,
        )
        .order_by(File.path, CodeSymbol.start_line, CodeSymbol.id)
        .limit(limit)
        .offset(offset)
    )
    return Page[SymbolResponse](
        items=[SymbolResponse.model_validate(row) for row in rows], total=total, limit=limit, offset=offset
    )


@router.get("/{repository_id}/dependencies", response_model=Page[DependencyResponse])
def dependencies(
    repository: OwnedRepository,
    db: Database,
    path: OptionalSourcePath = None,
    commit_sha: CommitSha = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> Page[DependencyResponse]:
    from app.parsing.dependencies import DependencyResolver

    sha = get_snapshot_sha(db, repository, commit_sha)
    file_query = snapshot_files(db, repository.id, sha)
    query = file_query.join(Dependency, Dependency.file_id == File.id)
    if path:
        query = query.where(File.path == path)
    paths = set(db.scalars(file_query.with_only_columns(File.path)))
    resolver = DependencyResolver(paths)
    total = db.scalar(query.with_only_columns(func.count(), maintain_column_froms=True)) or 0
    rows = db.execute(
        query.with_only_columns(Dependency, File.path)
        .order_by(File.path, Dependency.start_line, Dependency.id)
        .limit(limit)
        .offset(offset)
    )
    return Page[DependencyResponse](
        items=[
            DependencyResponse(
                id=dependency.id, path=file_path, target=dependency.target,
                target_path=resolve_target(file_path, dependency, resolver, paths),
                kind=dependency.kind, start_line=dependency.start_line,
            )
            for dependency, file_path in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{repository_id}/search", response_model=SearchResponse)
def search(
    repository: OwnedRepository,
    db: Database,
    q: Annotated[str, Query(min_length=1, max_length=120)],
    commit_sha: CommitSha = None,
    limit: Limit = 50,
) -> SearchResponse:
    needle = q.strip()
    if not needle or "\x00" in needle or "\n" in needle or "\r" in needle:
        raise HTTPException(422, "Enter a search term on one line")
    sha = get_snapshot_sha(db, repository, commit_sha)
    candidates = db.execute(
        snapshot_files(db, repository.id, sha)
        .with_only_columns(File.path, File.content)
        .where(File.content.icontains(needle, autoescape=True))
        .order_by(File.path)
        .limit(401)
    ).all()
    items: list[SearchResult] = []
    term = needle.casefold()
    for path, content in candidates[:400]:
        for line_no, line in enumerate(content.splitlines(), start=1):
            if term in line.casefold():
                if len(items) >= limit:
                    return SearchResponse(items=items, total=len(items), truncated=True)
                items.append(SearchResult(path=path, line=line_no, text=line[:500]))
    return SearchResponse(items=items, total=len(items), truncated=len(candidates) > 400)


@router.get("/{repository_id}/architecture", response_model=ArchitectureResponse)
def architecture(
    repository: OwnedRepository, db: Database, commit_sha: CommitSha = None
) -> ArchitectureResponse:
    return build_architecture(db, repository, get_snapshot_sha(db, repository, commit_sha))
