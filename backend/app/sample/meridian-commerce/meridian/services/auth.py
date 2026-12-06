from datetime import datetime, timedelta, timezone
from hashlib import scrypt
from hmac import compare_digest

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from meridian.core.config import settings
from meridian.models.customer import Customer


def authenticate_customer(db: Session, username: str, password: str) -> Customer | None:
    customer = db.scalar(select(Customer).where(Customer.username == username))
    if customer is None or not customer.enabled:
        return None

    digest = scrypt(
        password.encode(),
        salt=bytes.fromhex(customer.password_salt),
        n=32768,
        r=8,
        p=1,
        maxmem=64 * 1024 * 1024,
    ).hex()
    return customer if compare_digest(digest, customer.password_hash) else None


def issue_access_token(customer_id: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": customer_id,
        "iss": settings.token_issuer,
        "iat": now,
        "exp": now + timedelta(seconds=settings.token_lifetime_seconds),
    }
    return jwt.encode(claims, settings.token_secret.get_secret_value(), algorithm="HS256")


def read_access_token(token: str) -> str:
    claims = jwt.decode(
        token,
        settings.token_secret.get_secret_value(),
        algorithms=["HS256"],
        issuer=settings.token_issuer,
        options={"require": ["sub", "exp", "iat", "iss"]},
    )
    return claims["sub"]
