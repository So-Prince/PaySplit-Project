"""Provision an administrator out of band; no public signup route exists.

Run after database migrations:
    python -m scripts.create_admin
"""
from getpass import getpass
from urllib.parse import quote

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.admin import AdminUser
from app.services.admin_security import encrypt_totp_secret, generate_totp_secret

ALLOWED_ROLES = {"support_read_only", "operations", "compliance", "finance", "super_admin"}


def main() -> None:
    email = input("Administrator email: ").strip().lower()
    role = input("Role (support_read_only/operations/compliance/finance/super_admin): ").strip()
    if role not in ALLOWED_ROLES:
        raise SystemExit("Invalid administrator role.")
    password = getpass("Temporary strong password (minimum 16 characters): ")
    confirmation = getpass("Confirm password: ")
    if len(password) < 16 or password != confirmation:
        raise SystemExit("Password must be at least 16 characters and both entries must match.")

    db = SessionLocal()
    try:
        if db.scalar(select(AdminUser.id).where(AdminUser.email == email)):
            raise SystemExit("An administrator with this email already exists.")
        secret = generate_totp_secret()
        admin = AdminUser(
            email=email,
            password_hash=hash_password(password),
            role=role,
            totp_secret_encrypted=encrypt_totp_secret(secret),
            is_active=True,
        )
        db.add(admin)
        db.commit()
        label = quote(f"PaySplit:{email}")
        uri = f"otpauth://totp/{label}?secret={secret}&issuer=PaySplit&algorithm=SHA1&digits=6&period=30"
        print("\nAdministrator provisioned.")
        print("Add this TOTP secret to an authenticator app now. It will not be shown again:")
        print(secret)
        print("\nAuthenticator URI:")
        print(uri)
        print("\nStore the secret securely. Do not paste it into source control or support tickets.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
