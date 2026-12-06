import base64
import hashlib
import os
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet

from app.core.config import get_settings


@lru_cache
def signing_key() -> str:
    settings = get_settings()
    if settings.secret_key:
        return settings.secret_key.get_secret_value()

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    key_path = settings.data_dir / ".local-signing-key"
    if key_path.exists():
        return key_path.read_text().strip()

    candidate = secrets.token_urlsafe(48)
    temporary = settings.data_dir / f".{secrets.token_hex(12)}.key"
    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(candidate)
        try:
            key_path.hardlink_to(temporary)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)
    return key_path.read_text().strip()


def credential_cipher() -> Fernet:
    key = hashlib.sha256(b"codeatlas-github-credential:" + signing_key().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_credential(credential: str | None) -> str | None:
    return credential_cipher().encrypt(credential.encode()).decode() if credential else None


def decrypt_credential(stored: str | None) -> str | None:
    return credential_cipher().decrypt(stored.encode()).decode() if stored else None
