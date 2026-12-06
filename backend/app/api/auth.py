import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.models import Repository, User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from app.security.auth import CurrentUser, Database, hash_password, issue_token, verify_password
from app.security.rate_limit import client_identity, enforce

router = APIRouter(prefix="/auth", tags=["authentication"])
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def token_response(user: User) -> TokenResponse:
    return TokenResponse(access_token=issue_token(user), user=UserResponse.model_validate(user))


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, db: Database) -> TokenResponse:
    enforce(request, "register", client_identity(request), 10)
    email = payload.email.casefold()
    user = User(
        email=email,
        name=payload.name or email.split("@", 1)[0][:100],
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "An account already uses that email address") from exc
    return token_response(user)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Database) -> TokenResponse:
    enforce(request, "login", client_identity(request), 15)
    user = db.scalar(select(User).where(User.email == payload.email.casefold()))
    password_hash = user.password_hash if user else _DUMMY_PASSWORD_HASH
    valid = verify_password(payload.password, password_hash)
    if user is None or not valid:
        raise HTTPException(401, "Email or password is incorrect")
    return token_response(user)


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser) -> User:
    return user


def demo_archive(override: Path | None) -> bytes:
    from app.ingestion.archive import MAX_ARCHIVE_BYTES
    from app.sample.archive import sample_zip

    if override is None:
        return sample_zip()
    with override.open("rb") as archive:
        payload = archive.read(MAX_ARCHIVE_BYTES + 1)
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise HTTPException(503, "The sample repository archive exceeds the upload limit")
    return payload


@router.post("/demo", response_model=TokenResponse, status_code=201)
def demo(request: Request, db: Database) -> TokenResponse:
    from app.ingestion.service import queue_index

    settings = get_settings()
    if not settings.demo_enabled:
        raise HTTPException(404, "Demo access is disabled")
    enforce(request, "demo", client_identity(request), settings.demo_rate_limit)
    try:
        archive = demo_archive(settings.demo_archive_path)
    except OSError as exc:
        raise HTTPException(503, "The sample repository archive is unavailable") from exc
    user = User(
        email=f"demo-{secrets.token_hex(12)}@codeatlas.example",
        name="Demo Developer",
        password_hash=hash_password(secrets.token_urlsafe(32)),
    )
    db.add(user)
    db.flush()
    repository = Repository(
        owner_id=user.id,
        name="Meridian Commerce",
        source_type="demo",
        description="Sample commerce API for exploring source, dependencies, and repository Q&A.",
    )
    db.add(repository)
    db.flush()
    queue_index(db, repository, archive=archive)
    db.commit()
    return token_response(user)
