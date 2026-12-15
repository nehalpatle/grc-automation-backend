
import os
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash


# Argon2 password hashing
password_hasher = PasswordHash.recommended()


def get_jwt_settings():
    secret_key = os.getenv("JWT_SECRET_KEY")
    algorithm = os.getenv("JWT_ALGORITHM", "HS256")
    expiry_minutes = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

    if not secret_key:
        raise RuntimeError("JWT_SECRET_KEY is not configured.")

    if len(secret_key) < 64:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 64 characters.")

    if algorithm != "HS256":
        raise RuntimeError("Unsupported JWT algorithm.")

    if expiry_minutes < 5 or expiry_minutes > 1440:
        raise RuntimeError(
            "ACCESS_TOKEN_EXPIRE_MINUTES must be between 5 and 1440."
        )

    return secret_key, algorithm, expiry_minutes


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")

    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password, password_hash)
    except Exception:
        return False


def create_access_token(user_id: int, email: str) -> str:
    secret_key, algorithm, expiry_minutes = get_jwt_settings()

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=expiry_minutes)

    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": now,
        "exp": expires_at,
        "type": "access",
    }

    return jwt.encode(
        payload,
        secret_key,
        algorithm=algorithm,
    )


def decode_access_token(token: str) -> dict:
    secret_key, algorithm, _ = get_jwt_settings()

    payload = jwt.decode(
        token,
        secret_key,
        algorithms=[algorithm],
        options={
            "require": ["sub", "exp", "iat", "type"],
        },
    )

    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type.")

    return payload
