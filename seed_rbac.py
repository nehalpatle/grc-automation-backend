
from database import SessionLocal
from models import Role, Permission


# Built-in platform roles
ROLES = {
    "platform_super_admin": "Full platform-level administration.",
    "platform_admin": "Authorised platform administration.",
    "grc_manager": "Manages assigned organisations, analysts and assessments.",
    "grc_analyst": "Configures controls, manages evidence and performs AI evaluations.",
    "reviewer": "Independently reviews evaluations and records decisions.",
    "viewer": "Read-only access to authorised information.",
}


# Permission catalogue
PERMISSIONS = {
    "users.view": "View internal users.",
    "users.create": "Create internal users.",
    "users.update": "Update internal users.",
    "users.deactivate": "Deactivate internal users.",
    "roles.manage": "Manage platform roles and permissions.",

    "organizations.view": "View authorised organisations.",
    "organizations.create": "Create parent organisations.",
    "organizations.update": "Update organisation information.",

    "subsidiaries.view": "View subsidiaries.",
    "subsidiaries.manage": "Manage subsidiary records.",

    "frameworks.view": "View framework library.",
    "frameworks.manage": "Manage frameworks and versions.",
    "frameworks.integrate": "Integrate multiple frameworks.",
    "frameworks.map": "Manage framework mappings.",
    "controls.manage": "Manage regional and subsidiary control sets.",

    "assessments.view": "View authorised assessments.",
    "assessments.create": "Create assessments.",
    "assessments.assign": "Assign assessment responsibilities.",
    "assessments.manage": "Manage assessment configuration.",

    "evidence.view": "View evidence.",
    "evidence.upload": "Upload and manage evidence.",
    "evidence.evaluate": "Run evidence checking and AI evaluation.",

    "reviews.view": "View evaluation review queues.",
    "reviews.decide": "Record independent review decisions.",

    "risks.view": "View risks and risk registers.",
    "risks.manage": "Manage risk assessments and treatments.",

    "reports.view": "View authorised reports.",
    "reports.export": "Export final reports.",

    "audit.view": "View audit history.",
    "platform.settings": "Manage platform settings.",
}


# Role-to-permission assignments
ROLE_PERMISSIONS = {
    "platform_super_admin": list(PERMISSIONS.keys()),

    "platform_admin": [
        "users.view",
        "users.create",
        "users.update",
        "users.deactivate",
        "organizations.view",
        "organizations.update",
        "subsidiaries.view",
        "subsidiaries.manage",
        "frameworks.view",
        "frameworks.manage",
        "frameworks.integrate",
        "frameworks.map",
        "controls.manage",
        "assessments.view",
        "assessments.create",
        "assessments.assign",
        "assessments.manage",
        "evidence.view",
        "evidence.upload",
        "evidence.evaluate",
        "reviews.view",
        "reviews.decide",
        "risks.view",
        "risks.manage",
        "reports.view",
        "reports.export",
        "audit.view",
    ],

    "grc_manager": [
        "organizations.view",
        "organizations.update",
        "subsidiaries.view",
        "subsidiaries.manage",
        "frameworks.view",
        "frameworks.integrate",
        "frameworks.map",
        "controls.manage",
        "assessments.view",
        "assessments.create",
        "assessments.assign",
        "assessments.manage",
        "evidence.view",
        "evidence.upload",
        "evidence.evaluate",
        "reviews.view",
        "risks.view",
        "risks.manage",
        "reports.view",
        "reports.export",
        "audit.view",
    ],

    "grc_analyst": [
        "organizations.view",
        "subsidiaries.view",
        "frameworks.view",
        "frameworks.manage",
        "controls.manage",
        "assessments.view",
        "assessments.create",
        "evidence.view",
        "evidence.upload",
        "evidence.evaluate",
        "risks.view",
        "reports.view",
    ],

    "reviewer": [
        "organizations.view",
        "subsidiaries.view",
        "frameworks.view",
        "assessments.view",
        "evidence.view",
        "reviews.view",
        "reviews.decide",
        "risks.view",
        "reports.view",
        "audit.view",
    ],

    "viewer": [
        "organizations.view",
        "subsidiaries.view",
        "frameworks.view",
        "assessments.view",
        "evidence.view",
        "risks.view",
        "reports.view",
    ],
}


def seed_rbac():
    db = SessionLocal()

    try:
        # Create missing permissions; preserve existing records.
        permission_objects = {}

        for key, description in PERMISSIONS.items():
            permission = (
                db.query(Permission)
                .filter(Permission.key == key)
                .first()
            )

            if permission is None:
                permission = Permission(
                    key=key,
                    description=description,
                )
                db.add(permission)

            permission_objects[key] = permission

        db.flush()

        # Create missing roles and attach their permissions.
        for role_name, description in ROLES.items():
            role = (
                db.query(Role)
                .filter(Role.name == role_name)
                .first()
            )

            if role is None:
                role = Role(
                    name=role_name,
                    description=description,
                    is_system_role=True,
                )
                db.add(role)

            role.is_system_role = True

            # Synchronise only the permissions defined for this role.
            role.permissions = [
                permission_objects[key]
                for key in ROLE_PERMISSIONS[role_name]
            ]

        db.commit()

        print("RBAC seeding completed successfully.")
        print("Roles:", db.query(Role).count())
        print("Permissions:", db.query(Permission).count())

        for role in db.query(Role).order_by(Role.name).all():
            print(f"{role.name}: {len(role.permissions)} permissions")

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


if __name__ == "__main__":
    seed_rbac()



