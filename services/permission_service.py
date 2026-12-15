
from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from database import get_db
from models import User
from modules.auth import get_current_user


def get_user_permissions(user: User) -> set[str]:
    """
    Collect all permissions assigned through the user's roles.
    """
    permissions = set()

    for role in user.roles:
        for permission in role.permissions:
            permissions.add(permission.key)

    return permissions


def has_permission(user: User, permission_key: str) -> bool:
    """
    Check whether a user has a specific permission.
    """
    return permission_key in get_user_permissions(user)


def require_permission(permission_key: str):
    """
    FastAPI dependency for enforcing a specific permission.

    Usage:
        current_user: User = Depends(
            require_permission("organizations.create")
        )
    """

    def permission_checker(
        current_user: User = Depends(get_current_user),
    ) -> User:

        if not current_user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive.",
            )

        if not has_permission(current_user, permission_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission_key}",
            )

        return current_user

    return permission_checker


def require_any_permission(*permission_keys: str):
    """
    Allow access when the user has at least one specified permission.
    """

    def permission_checker(
        current_user: User = Depends(get_current_user),
    ) -> User:

        user_permissions = get_user_permissions(current_user)

        if not user_permissions.intersection(permission_keys):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have the required permissions.",
            )

        return current_user

    return permission_checker


def require_all_permissions(*permission_keys: str):
    """
    Allow access only when the user has every specified permission.
    """

    def permission_checker(
        current_user: User = Depends(get_current_user),
    ) -> User:

        user_permissions = get_user_permissions(current_user)

        missing = set(permission_keys) - user_permissions

        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have all required permissions.",
            )

        return current_user

    return permission_checker
