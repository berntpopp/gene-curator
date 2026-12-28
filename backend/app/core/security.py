"""
Security utilities for authentication and authorization.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import HTTPException, status
from jwt.exceptions import PyJWTError

from app.core.config import settings

# Password hashing (bcrypt; hashes created by the former passlib setup still verify)
BCRYPT_ROUNDS = 12  # tests lower this for speed


def _secret(password: str) -> bytes:
    # bcrypt only uses the first 72 bytes; newer bcrypt raises instead of truncating
    return password.encode()[:72]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash."""
    try:
        return bcrypt.checkpw(_secret(plain_password), hashed_password.encode())
    except ValueError:  # malformed stored hash must not become a 500
        return False


def get_password_hash(password: str) -> str:
    """Generate password hash."""
    return bcrypt.hashpw(_secret(password), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def create_access_token(
    data: dict[str, Any], expires_delta: timedelta | None = None
) -> str:
    """
    Create a JWT access token.

    Args:
        data: Data to encode in the token
        expires_delta: Optional custom expiration time

    Returns:
        JWT token string
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(
        to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )
    return str(encoded_jwt)


def verify_token(token: str) -> dict[str, Any] | None:
    """
    Verify and decode a JWT token.

    Args:
        token: JWT token string

    Returns:
        Decoded token payload or None if invalid
    """
    try:
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
        return dict(payload)
    except PyJWTError:
        return None


def create_refresh_token(data: dict[str, Any]) -> str:
    """
    Create a JWT refresh token with longer expiration.

    Args:
        data: Data to encode in the token

    Returns:
        JWT refresh token string
    """
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(days=7)  # Refresh tokens expire in 7 days
    to_encode.update({"exp": expire, "type": "refresh"})
    encoded_jwt = jwt.encode(
        to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )
    return str(encoded_jwt)


def password_fingerprint(hashed_password: str) -> str:
    """JWT claim that stops matching when the password changes, which ends the session."""
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:16]


def is_current_session(payload: dict[str, Any], hashed_password: str) -> bool:
    """False once the password changed after sign-in; tokens without the claim pass."""
    claim = payload.get("pwd")
    return claim is None or claim == password_fingerprint(hashed_password)


def password_setup_url(token: str) -> str:
    """Page where the holder of a setup token chooses a password."""
    return (
        f"{settings.GENE_CURATOR_FRONTEND_URL.rstrip('/')}/setup-password?token={token}"
    )


# Personal access tokens: high-entropy random strings, so an unsalted sha256 is enough
PAT_PREFIX = "gc_pat_"


def generate_personal_access_token() -> str:
    """New plaintext personal access token (show once, store only its hash)."""
    return PAT_PREFIX + secrets.token_urlsafe(32)


def hash_personal_access_token(token: str) -> str:
    """sha256 hex digest stored in personal_access_tokens.token_hash."""
    return hashlib.sha256(token.encode()).hexdigest()


# Authentication exceptions
credentials_exception = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)

inactive_user_exception = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Inactive user",
)
