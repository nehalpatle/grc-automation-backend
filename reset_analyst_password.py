from dotenv import load_dotenv
load_dotenv(".env")

from getpass import getpass
from sqlalchemy.orm import Session
from database import SessionLocal
from models import User, Role
from services.auth_service import hash_password

db: Session = SessionLocal()

try:
    role = db.query(Role).filter(
        Role.name == "grc_analyst"
    ).first()

    if not role:
        raise Exception("GRC Analyst role not found.")

    users = (
        db.query(User)
        .join(User.roles)
        .filter(Role.name == "grc_analyst")
        .all()
    )

    if not users:
        raise Exception("No GRC Analyst account found.")

    if len(users) > 1:
        for user in users:
            print(user.id, user.email)
        raise Exception("Multiple analysts found. Stop and identify the correct account.")

    user = users[0]

    print("Analyst:", user.full_name)
    print("Email:", user.email)

    password = getpass("Enter new password (minimum 12 characters): ")
    confirm = getpass("Confirm new password: ")

    if password != confirm:
        raise Exception("Passwords do not match.")

    user.password_hash = hash_password(password)
    user.failed_login_attempts = 0
    user.locked_until = None

    db.commit()
    print("Analyst password updated successfully.")

except Exception:
    db.rollback()
    raise

finally:
    db.close()