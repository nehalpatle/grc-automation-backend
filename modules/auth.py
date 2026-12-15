
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import get_db
from models import User
from schemas.auth import LoginRequest, TokenResponse, UserResponse
from services.auth_service import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token,
    get_jwt_settings,
)


router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Authentication"],
)

security = HTTPBearer(auto_error=False)

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

# Dummy hash helps reduce timing differences for unknown email addresses.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def unauthorized():
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password.",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Session = Depends(get_db),
):
    email = str(request.email).strip().lower()
    now = datetime.now(timezone.utc)

    user = (
        db.query(User)
        .filter(func.lower(User.email) == email)
        .first()
    )

    if user is None:
        verify_password(request.password, DUMMY_PASSWORD_HASH)
        raise unauthorized()

    if not user.is_active:
        verify_password(request.password, DUMMY_PASSWORD_HASH)
        raise unauthorized()

    if user.locked_until and user.locked_until > now:
        verify_password(request.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account temporarily locked. Try again later.",
        )

    # Clear an expired lockout.
    if user.locked_until and user.locked_until <= now:
        user.locked_until = None
        user.failed_login_attempts = 0

    password_valid = verify_password(
        request.password,
        user.password_hash,
    )

    if not password_valid:
        user.failed_login_attempts += 1

        if user.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
            user.locked_until = now + timedelta(
                minutes=LOCKOUT_MINUTES
            )
            db.commit()

            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail="Too many failed attempts. Account temporarily locked.",
            )

        db.commit()
        raise unauthorized()

    # Successful login.
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now

    db.commit()
    db.refresh(user)

    token = create_access_token(
        user_id=user.id,
        email=user.email,
    )

    _, _, expiry_minutes = get_jwt_settings()

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expiry_minutes * 60,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise unauthorized()

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise unauthorized()

    user = db.query(User).filter(User.id == user_id).first()

    if user is None or not user.is_active:
        raise unauthorized()

    return user


@router.get("/me", response_model=UserResponse)
def get_my_profile(
    current_user: User = Depends(get_current_user),
):
    return UserResponse(
        id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        is_active=current_user.is_active,
        roles=[role.name for role in current_user.roles],
    )


def require_roles(*allowed_roles):
    def role_checker(
        current_user: User = Depends(get_current_user),
    ):
        user_roles = {role.name for role in current_user.roles}

        if not user_roles.intersection(allowed_roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this resource.",
            )

        return current_user

    return role_checker
