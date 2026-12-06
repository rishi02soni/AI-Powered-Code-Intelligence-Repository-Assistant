from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import IndexingJob

LEASE_PERIOD = timedelta(minutes=20)
MAX_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class Claim:
    job_id: str
    attempt: int


class ClaimLost(Exception):
    """The job was deleted or acquired by another worker."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def claim_next(factory: sessionmaker[Session]) -> Claim | None:
    now = _utcnow()
    expired = and_(IndexingJob.status == "processing", IndexingJob.lease_until <= now)
    eligible = or_(IndexingJob.status == "queued", expired)
    with factory.begin() as session:
        session.execute(
            update(IndexingJob)
            .where(expired, IndexingJob.attempts >= MAX_ATTEMPTS)
            .values(
                status="failed", finished_at=now, archive=None, lease_until=None,
                error="The worker stopped repeatedly before indexing completed.",
            )
        )
        pending = (
            select(IndexingJob.id)
            .where(eligible, IndexingJob.attempts < MAX_ATTEMPTS)
            .order_by(IndexingJob.created_at, IndexingJob.id)
            .limit(1)
        )
        if session.get_bind().dialect.name == "postgresql":
            pending = pending.with_for_update(skip_locked=True)
        claimed = session.execute(
            update(IndexingJob)
            .where(IndexingJob.id == pending.scalar_subquery(), eligible)
            .values(
                status="processing", started_at=now, attempts=IndexingJob.attempts + 1,
                lease_until=now + LEASE_PERIOD, finished_at=None, error=None,
            )
            .returning(IndexingJob.id, IndexingJob.attempts)
        ).one_or_none()
        return Claim(*claimed) if claimed else None


def renew_claim(factory: sessionmaker[Session], claim: Claim) -> None:
    with factory.begin() as session:
        matched = session.execute(
            update(IndexingJob)
            .where(IndexingJob.id == claim.job_id, IndexingJob.attempts == claim.attempt, IndexingJob.status == "processing")
            .values(lease_until=_utcnow() + LEASE_PERIOD)
            .returning(IndexingJob.id)
        ).scalar_one_or_none()
    if matched is None:
        raise ClaimLost()


def fail_claim(factory: sessionmaker[Session], claim: Claim, reason: str) -> None:
    with factory.begin() as session:
        session.execute(
            update(IndexingJob)
            .where(IndexingJob.id == claim.job_id, IndexingJob.attempts == claim.attempt, IndexingJob.status == "processing")
            .values(status="failed", error=reason, finished_at=_utcnow(), archive=None, lease_until=None)
        )


def lock_claim(session: Session, claim: Claim) -> IndexingJob:
    job = session.scalar(
        update(IndexingJob)
        .where(IndexingJob.id == claim.job_id, IndexingJob.attempts == claim.attempt, IndexingJob.status == "processing")
        .values(lease_until=_utcnow() + LEASE_PERIOD)
        .returning(IndexingJob)
    )
    if job is None:
        raise ClaimLost()
    return job
