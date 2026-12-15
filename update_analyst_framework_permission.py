from dotenv import load_dotenv
load_dotenv()

from database import SessionLocal
from models.identity import Role, Permission

db = SessionLocal()

try:
    role = db.query(Role).filter(
        Role.name == "grc_analyst"
    ).first()

    permission = db.query(Permission).filter(
        Permission.key == "frameworks.manage"
    ).first()

    if role is None:
        raise Exception("grc_analyst role not found.")

    if permission is None:
        raise Exception("frameworks.manage permission not found.")

    existing = {p.key for p in role.permissions}

    if "frameworks.manage" not in existing:
        role.permissions.append(permission)
        db.commit()
        print("Permission added successfully.")
    else:
        print("Permission already assigned.")

    db.refresh(role)

    print("\nVerified analyst permissions:")
    for item in sorted(p.key for p in role.permissions):
        print(" -", item)

except Exception:
    db.rollback()
    raise

finally:
    db.close()