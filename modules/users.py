
from pydantic import BaseModel, EmailStr, Field, ConfigDict
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import User, Role
from services.auth_service import hash_password
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/users",
    tags=["User Management"],
)


class UserCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    role_name: str | None = Field(default=None, min_length=2, max_length=80)
    role_names: list[str] = Field(default_factory=list)

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    email: EmailStr
    is_active: bool
    is_verified: bool
    roles: list[str]


@router.post(
    "/",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_user(
    request: UserCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("users.create")
    ),
):
    email = str(request.email).strip().lower()
    full_name = request.full_name.strip()

    if not full_name:
        raise HTTPException(
            status_code=400,
            detail="Full name cannot be empty.",
        )

    # Prevent duplicate email accounts.
    existing_user = (
        db.query(User)
        .filter(func.lower(User.email) == email)
        .first()
    )

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists.",
        )

    # Resolve requested roles; retain legacy API compatibility.
    requested_roles = list(request.role_names)

    if not requested_roles and request.role_name:
        requested_roles = [request.role_name]

    requested_roles = list(dict.fromkeys(
        name.strip() for name in requested_roles if name.strip()
    ))

    if not requested_roles:
        raise HTTPException(status_code=400, detail="Select at least one role.")

    platform_roles = {"platform_super_admin", "platform_admin"}
    operational_roles = {"grc_manager", "grc_analyst", "reviewer", "viewer"}

    if set(requested_roles) & platform_roles and len(requested_roles) != 1:
        raise HTTPException(
            status_code=400,
            detail="Platform roles must be assigned alone.",
        )

    current_roles = {r.name for r in current_user.roles}

    if "platform_super_admin" not in current_roles:
        if not set(requested_roles).issubset(operational_roles):
            raise HTTPException(
                status_code=403,
                detail="You cannot assign one or more requested roles.",
            )

    roles = (
        db.query(Role)
        .filter(Role.name.in_(requested_roles))
        .all()
    )

    found_roles = {role.name for role in roles}
    missing_roles = set(requested_roles) - found_roles

    if missing_roles:
        raise HTTPException(
            status_code=400,
            detail=f"Requested role(s) do not exist: {', '.join(sorted(missing_roles))}",
        )

    try:
        new_user = User(
            full_name=full_name,
            email=email,
            password_hash=hash_password(request.password),
            is_active=True,
            is_verified=True,
            failed_login_attempts=0,
        )

        for role in roles:
            new_user.roles.append(role)

        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        return UserResponse(
            id=new_user.id,
            full_name=new_user.full_name,
            email=new_user.email,
            is_active=new_user.is_active,
            is_verified=new_user.is_verified,
            roles=[r.name for r in new_user.roles],
        )

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Account could not be created. Check for duplicate information.",
        )


@router.get(
    "/",
    response_model=list[UserResponse],
)
def list_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("users.view")
    ),
):
    users = (
        db.query(User)
        .order_by(User.id.asc())
        .all()
    )

    return [
        UserResponse(
            id=user.id,
            full_name=user.full_name,
            email=user.email,
            is_active=user.is_active,
            is_verified=user.is_verified,
            roles=[role.name for role in user.roles],
        )
        for user in users
    ]



class UserUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: EmailStr | None = None
    role_names: list[str] | None = None
    is_active: bool | None = None


@router.patch("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    request: UserUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("users.update")),
):
    target = db.query(User).filter(User.id == user_id).first()

    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    is_super_admin = any(
        role.name == "platform_super_admin"
        for role in current_user.roles
    )

    platform_roles = {"platform_super_admin", "platform_admin"}
    operational_roles = {"grc_manager", "grc_analyst", "reviewer", "viewer"}

    target_has_platform_role = any(
        role.name in platform_roles for role in target.roles
    )

    if target_has_platform_role and not is_super_admin:
        raise HTTPException(
            status_code=403,
            detail="Only a Super Admin can edit platform administrator accounts.",
        )

    if request.full_name is not None:
        full_name = request.full_name.strip()
        if len(full_name) < 2:
            raise HTTPException(status_code=422, detail="Full name is too short.")
        target.full_name = full_name

    if request.email is not None:
        email = str(request.email).strip().lower()
        duplicate = (
            db.query(User)
            .filter(func.lower(User.email) == email, User.id != user_id)
            .first()
        )
        if duplicate:
            raise HTTPException(status_code=409, detail="Email is already in use.")
        target.email = email

    if request.role_names is not None:
        requested_roles = list(dict.fromkeys(
            role.strip() for role in request.role_names if role.strip()
        ))

        if not requested_roles:
            raise HTTPException(
                status_code=422,
                detail="At least one role must be assigned.",
            )

        if any(role in platform_roles for role in requested_roles):
            if not is_super_admin:
                raise HTTPException(
                    status_code=403,
                    detail="Only a Super Admin can assign platform roles.",
                )
            if len(requested_roles) != 1:
                raise HTTPException(
                    status_code=422,
                    detail="Platform roles must be assigned individually.",
                )
        elif not set(requested_roles).issubset(operational_roles):
            raise HTTPException(status_code=422, detail="Invalid role selection.")

        if (
            current_user.id == target.id
            and "platform_super_admin" in {
                role.name for role in target.roles
            }
            and "platform_super_admin" not in requested_roles
        ):
            raise HTTPException(
                status_code=403,
                detail="You cannot remove your own Super Admin role.",
            )

        roles = (
            db.query(Role)
            .filter(Role.name.in_(requested_roles))
            .all()
        )

        if {role.name for role in roles} != set(requested_roles):
            raise HTTPException(status_code=422, detail="One or more roles do not exist.")

        target.roles = roles

    if request.is_active is not None:
        target.is_active = request.is_active

    try:
        db.commit()
        db.refresh(target)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="User update conflicts with existing data.")

    return UserResponse(
        id=target.id,
        full_name=target.full_name,
        email=target.email,
        is_active=target.is_active,
        is_verified=target.is_verified,
        roles=[role.name for role in target.roles],
    )
