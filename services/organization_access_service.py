
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from models import User, Organization, OrganizationUserAssignment


PLATFORM_ROLES = {
    "platform_super_admin",
    "platform_admin",
}

ORGANIZATION_ROLES = {
    "grc_manager",
    "grc_analyst",
    "viewer",
}


def get_user_role_names(user: User) -> set[str]:
    """Return all role names assigned to a user."""
    return {role.name for role in user.roles}


def is_platform_admin(user: User) -> bool:
    """Check whether a user has platform-wide access."""
    return bool(
        get_user_role_names(user).intersection(PLATFORM_ROLES)
    )


def has_organization_access(
    db: Session,
    user: User,
    organization_id: int,
) -> bool:
    """
    Check whether a user can access an organisation.

    Platform administrators:
        Access all organisations.

    GRC Managers, Analysts and Viewers:
        Access only actively assigned organisations.

    Reviewers:
        Must use assessment-level assignment checks.
        Organisation assignment alone does not grant access.
    """

    if not user.is_active:
        return False

    organization = (
        db.query(Organization)
        .filter(
            Organization.id == organization_id,
            Organization.is_active.is_(True),
        )
        .first()
    )

    if not organization:
        return False

    if is_platform_admin(user):
        return True

    role_names = get_user_role_names(user)

    if not role_names.intersection(ORGANIZATION_ROLES):
        return False

    assignment = (
        db.query(OrganizationUserAssignment)
        .filter(
            OrganizationUserAssignment.user_id == user.id,
            OrganizationUserAssignment.organization_id == organization_id,
            OrganizationUserAssignment.is_active.is_(True),
        )
        .first()
    )

    return assignment is not None


def require_organization_access(
    db: Session,
    user: User,
    organization_id: int,
) -> None:
    """
    Raise an HTTP exception if the user cannot access
    the requested organisation.
    """

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive.",
        )

    organization = (
        db.query(Organization)
        .filter(Organization.id == organization_id)
        .first()
    )

    if not organization or not organization.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organisation not found.",
        )

    if not has_organization_access(
        db,
        user,
        organization_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorised to access this organisation.",
        )
