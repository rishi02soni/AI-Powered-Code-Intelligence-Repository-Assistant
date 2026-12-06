from fastapi import APIRouter
from sqlalchemy import case, func, select

from app.api.repositories import latest_status_query
from app.models import IndexingJob, Repository, UsageMetric
from app.schemas.repositories import ActivityResponse, DashboardResponse, JobResponse
from app.security.auth import CurrentUser, Database

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard(user: CurrentUser, db: Database) -> DashboardResponse:
    repositories = (
        select(
            Repository.file_count,
            Repository.chunk_count,
            Repository.indexed_commit_sha,
            latest_status_query().label("index_status"),
        )
        .where(Repository.owner_id == user.id)
        .subquery()
    )
    totals = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(repositories.c.file_count), 0),
            func.coalesce(func.sum(repositories.c.chunk_count), 0),
            func.coalesce(
                func.sum(case((repositories.c.index_status.in_(["queued", "processing"]), 1), else_=0)),
                0,
            ),
            func.count(repositories.c.indexed_commit_sha),
        ).select_from(repositories)
    ).one()
    usage = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(UsageMetric.input_tokens), 0),
            func.coalesce(func.sum(UsageMetric.output_tokens), 0),
        )
        .select_from(UsageMetric)
        .where(UsageMetric.user_id == user.id)
    ).one()
    jobs = db.execute(
        select(IndexingJob, Repository.name)
        .join(Repository, Repository.id == IndexingJob.repository_id)
        .where(Repository.owner_id == user.id)
        .order_by(IndexingJob.created_at.desc(), IndexingJob.id.desc())
        .limit(8)
    )
    return DashboardResponse(
        repository_count=totals[0],
        file_count=totals[1],
        chunk_count=totals[2],
        indexing_count=totals[3],
        completed_count=totals[4],
        query_count=usage[0],
        input_tokens=usage[1],
        output_tokens=usage[2],
        recent_jobs=[
            ActivityResponse(
                **JobResponse.model_validate(job).model_dump(), repository_name=name
            )
            for job, name in jobs
        ],
    )
