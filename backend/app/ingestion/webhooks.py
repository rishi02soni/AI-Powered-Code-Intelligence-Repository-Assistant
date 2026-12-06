import hashlib
import hmac
import json
from dataclasses import dataclass
from re import fullmatch

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.ingestion.errors import IngestionError
from app.ingestion.github import GitHubLocation, parse_repository_url, validate_ref
from app.ingestion.service import queue_index
from app.models import Repository

MAX_WEBHOOK_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class GitHubPush:
    repository: GitHubLocation
    branch: str
    sha: str


def verify_github_signature(payload: bytes, signature: str | None) -> None:
    secret = get_settings().github_webhook_secret
    if not secret:
        raise IngestionError("GitHub webhooks are not configured.", 503)
    if len(payload) > MAX_WEBHOOK_BYTES:
        raise IngestionError("The webhook payload exceeds the supported size.", 413)
    if not signature or not fullmatch(r"sha256=[0-9a-f]{64}", signature):
        raise IngestionError("The GitHub webhook signature is invalid.", 401)
    digest = hmac.new(secret.get_secret_value().encode(), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(f"sha256={digest}", signature):
        raise IngestionError("The GitHub webhook signature is invalid.", 401)


def parse_github_push(payload: bytes) -> GitHubPush | None:
    try:
        event = json.loads(payload)
        if event.get("deleted"):
            return None
        ref = event["ref"]
        if not ref.startswith("refs/heads/"):
            return None
        sha = event["after"]
        if not fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("invalid commit SHA")
        branch = validate_ref(ref.removeprefix("refs/heads/"))
        location = parse_repository_url(event["repository"]["full_name"])
        return GitHubPush(location, branch, sha)
    except (AttributeError, KeyError, TypeError, ValueError, IngestionError) as exc:
        raise IngestionError("The GitHub push payload is invalid.", 400) from exc


def queue_github_push(session: Session, push: GitHubPush) -> int:
    repositories = session.scalars(
        select(Repository).where(
            Repository.source_type == "github",
            func.lower(Repository.source_url) == push.repository.url.lower(),
            Repository.default_branch == push.branch,
        )
    ).all()
    queued = 0
    for repository in repositories:
        if repository.indexed_commit_sha == push.sha:
            continue
        try:
            queue_index(session, repository, branch=push.branch)
        except IngestionError as exc:
            if exc.status_code != 409:
                raise
        else:
            queued += 1
    return queued
