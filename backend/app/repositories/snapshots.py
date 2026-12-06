from fastapi import HTTPException
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models import Commit, CommitFile, File, Repository


def snapshot_files(
    db: Session, repository_id: str, commit_sha: str | None
) -> Select[tuple[File]]:
    return (
        select(File)
        .join(CommitFile, CommitFile.file_id == File.id)
        .join(Commit, Commit.id == CommitFile.commit_id)
        .where(
            Commit.repository_id == repository_id,
            Commit.sha == commit_sha,
            File.repository_id == repository_id,
        )
    )


def get_snapshot_sha(
    db: Session, repository: Repository, commit_sha: str | None = None
) -> str | None:
    if commit_sha is None:
        return repository.indexed_commit_sha
    match = db.scalar(
        select(Commit.sha).where(
            Commit.repository_id == repository.id, Commit.sha == commit_sha.lower()
        )
    )
    if match is None:
        raise HTTPException(404, "Repository snapshot not found")
    return match
