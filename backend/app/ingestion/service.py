from sqlalchemy import text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.ingestion.archive import validate_zip
from app.ingestion.errors import IngestionError
from app.ingestion.github import validate_ref
from app.models import IndexingJob, Repository, new_id

_ACTIVE_JOB = text("status IN ('queued', 'processing')")


def queue_index(
    session: Session,
    repository: Repository,
    *,
    branch: str | None = None,
    ref: str | None = None,
    archive: bytes | None = None,
) -> IndexingJob:
    selected_branch = validate_ref(branch or repository.default_branch)
    source_ref = validate_ref(ref) if ref is not None else None
    if repository.source_type == "github":
        if archive is not None:
            raise IngestionError("ZIP replacement is available for uploaded repositories.")
    elif source_ref is not None:
        raise IngestionError("Commit refs are available for GitHub repositories.")
    elif archive is not None:
        validate_zip(archive)
    elif repository.indexed_commit_sha is None:
        raise IngestionError("Upload a ZIP archive to start indexing this repository.")

    session.flush()
    job_id = new_id()
    dialect = session.get_bind().dialect.name
    insert_job = postgresql.insert if dialect == "postgresql" else sqlite.insert
    statement = (
        insert_job(IndexingJob).values(
            id=job_id,
            repository_id=repository.id,
            status="queued",
            branch=selected_branch,
            source_ref=source_ref,
            archive=archive,
        )
        .on_conflict_do_nothing(index_elements=[IndexingJob.repository_id], index_where=_ACTIVE_JOB)
        .returning(IndexingJob)
    )
    job = session.scalar(statement)
    if job is None:
        raise IngestionError("An indexing job is already active for this repository.", 409)
    return job
