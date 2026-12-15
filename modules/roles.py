
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from models import Role, Permission
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/roles",
    tags=["Role and Permission Management"],
)


# --------------------------------------------------
# REQUEST SCHEMAS
# --------------------------------------------------

class RoleCreateRequest(BaseModel):
    name: str = Field(
        min_length=3,
        max_length=80,
        pattern=r"^[a-z][a-z0-9_]*$",
    )

    description: str | None = Field(
        default=None,
        max_length=1000,
    )

    permission_ids: list[int] = Field(default_factory=list)


class RolePermissionUpdateRequest(BaseModel):
    permission_ids: list[int] = Field(default_factory=list)


# These permissions are reserved for platform-level administration.
# They cannot be granted to custom roles through this API.
RESTRICTED_CUSTOM_ROLE_PERMISSIONS = {
    "roles.manage",
    "platform.settings",
}


# --------------------------------------------------
# RESPONSE HELPERS
# --------------------------------------------------

def serialize_permission(permission: Permission):
    return {
        "id": permission.id,
        "key": permission.key,
        "description": permission.description,
    }


def serialize_role(role: Role):
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description,
        "is_system_role": role.is_system_role,
        "user_count": len(role.users),
        "permissions": [
            serialize_permission(permission)
            for permission in role.permissions
        ],
    }


# --------------------------------------------------
# VALIDATE PERMISSION ASSIGNMENTS
# --------------------------------------------------

def get_valid_permissions(db: Session, permission_ids: list[int]):

    if len(permission_ids) != len(set(permission_ids)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Duplicate permission IDs are not allowed.",
        )

    if not permission_ids:
        return []

    permissions = (
        db.query(Permission)
        .filter(Permission.id.in_(permission_ids))
        .all()
    )

    if len(permissions) != len(permission_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more permission IDs are invalid.",
        )

    restricted = [
        permission.key
        for permission in permissions
        if permission.key in RESTRICTED_CUSTOM_ROLE_PERMISSIONS
    ]

    if restricted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Custom roles cannot receive restricted platform "
                "administration permissions."
            ),
        )

    return permissions


# --------------------------------------------------
# LIST ROLES
# --------------------------------------------------

@router.get("/")
def list_roles(
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("roles.manage")),
):
    roles = (
        db.query(Role)
        .order_by(Role.is_system_role.desc(), Role.name.asc())
        .all()
    )

    return {
        "total": len(roles),
        "roles": [
            serialize_role(role)
            for role in roles
        ],
    }


# --------------------------------------------------
# LIST PERMISSIONS
# --------------------------------------------------

@router.get("/permissions")
def list_permissions(
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("roles.manage")),
):
    permissions = (
        db.query(Permission)
        .order_by(Permission.key.asc())
        .all()
    )

    return {
        "total": len(permissions),
        "permissions": [
            serialize_permission(permission)
            for permission in permissions
        ],
    }


# --------------------------------------------------
# GET ROLE DETAILS
# --------------------------------------------------

@router.get("/{role_id}")
def get_role(
    role_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("roles.manage")),
):
    role = db.query(Role).filter(Role.id == role_id).first()

    if role is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found.",
        )

    return serialize_role(role)


# --------------------------------------------------
# CREATE CUSTOM ROLE
# --------------------------------------------------

@router.post("/", status_code=status.HTTP_201_CREATED)
def create_role(
    request: RoleCreateRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("roles.manage")),
):
    existing_role = (
        db.query(Role)
        .filter(Role.name == request.name)
        .first()
    )

    if existing_role:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A role with this name already exists.",
        )

    permissions = get_valid_permissions(
        db,
        request.permission_ids,
    )

    role = Role(
        name=request.name,
        description=request.description,
        is_system_role=False,
    )

    role.permissions = permissions

    try:
        db.add(role)
        db.commit()
        db.refresh(role)

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Custom role created successfully.",
        "role": serialize_role(role),
    }


# --------------------------------------------------
# UPDATE CUSTOM ROLE PERMISSIONS
# --------------------------------------------------

@router.put("/{role_id}/permissions")
def update_role_permissions(
    role_id: int,
    request: RolePermissionUpdateRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("roles.manage")),
):
    role = db.query(Role).filter(Role.id == role_id).first()

    if role is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found.",
        )

    if role.is_system_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System role permissions cannot be modified.",
        )

    permissions = get_valid_permissions(
        db,
        request.permission_ids,
    )

    role.permissions = permissions

    try:
        db.commit()
        db.refresh(role)

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Role permissions updated successfully.",
        "role": serialize_role(role),
    }
