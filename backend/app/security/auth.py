import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import User
from app.security.credentials import signing_key

TOKEN_ISSUER = "codeatlas"
bearer_scheme = HTTPBearer(auto_error=False)


def password_key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt:{salt.hex()}:{password_key(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    scheme, salt, expected = stored.split(":")
    return scheme == "scrypt" and hmac.compare_digest(
        password_key(password, bytes.fromhex(salt)), bytes.fromhex(expected)
    )


def issue_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": user.id,
            "iss": TOKEN_ISSUER,
            "iat": now,
            "exp": now + timedelta(minutes=get_settings().token_expiry_minutes),
        },
        signing_key(),
        algorithm="HS256",
    )


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    error = HTTPException(
        status_code=401, detail="A valid access token is required", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise error
    try:
        payload = jwt.decode(
            credentials.credentials,
            signing_key(),
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise error from exc
    user = db.get(User, payload["sub"])
    if user is None:
        raise error
    return user


CurrentUser = Annotated[User, Depends(current_user)]
Database = Annotated[Session, Depends(get_db)]
