
import getpass

from sqlalchemy.orm import Session

from database import SessionLocal
from models import User, Role
from services.auth_service import hash_password


def bootstrap_super_admin():
    db: Session = SessionLocal()

    try:
        # Prevent accidental creation of another initial Super Admin.
        existing_admin = (
            db.query(User)
            .join(User.roles)
            .filter(Role.name == "platform_super_admin")
            .first()
        )

        if existing_admin:
            print("A Super Admin already exists.")
            print("Bootstrap is disabled to prevent duplicate initial accounts.")
            return

        print("\n=== GRC PLATFORM: INITIAL SUPER ADMIN SETUP ===\n")

        full_name = input("Administrator full name: ").strip()
        email = input("Dedicated GRC administration email: ").strip().lower()

        if not full_name:
            print("Name cannot be empty.")
            return

        if not email or "@" not in email:
            print("Please enter a valid email address.")
            return

        existing_user = (
            db.query(User)
            .filter(User.email.ilike(email))
            .first()
        )

        if existing_user:
            print("This email already belongs to an account.")
            print("No account was created. Resolve this before continuing.")
            return

        password = getpass.getpass("Create password (minimum 12 characters): ")
        confirm_password = getpass.getpass("Confirm password: ")

        if password != confirm_password:
            print("Passwords do not match.")
            return

        if len(password) < 12:
            print("Password must contain at least 12 characters.")
            return

        if len(password) > 128:
            print("Password cannot exceed 128 characters.")
            return

        super_admin_role = (
            db.query(Role)
            .filter(Role.name == "platform_super_admin")
            .first()
        )

        if super_admin_role is None:
            print("Super Admin role not found. Run seed_rbac.py first.")
            return

        admin = User(
            full_name=full_name,
            email=email,
            password_hash=hash_password(password),
            is_active=True,
            is_verified=True,
            failed_login_attempts=0,
        )

        admin.roles.append(super_admin_role)

        db.add(admin)
        db.commit()

        print("\nSuper Admin created successfully.")
        print("Account email:", email)
        print("Role: platform_super_admin")
        print("Account active: Yes")
        print("Account verified: Yes")

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


if __name__ == "__main__":
    bootstrap_super_admin()
