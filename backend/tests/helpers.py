"""Shared test helpers for creating MFA-enrolled Administrators under strict mandatory MFA."""

from __future__ import annotations

import pyotp

from apps.accounts.crypto_utils import encrypt_text
from apps.accounts.models import User, UserRole


def create_mfa_admin(
    username: str,
    password: str = "StrongAdmin!2026",
    *,
    full_name: str = "System Administrator",
    must_change_password: bool = False,
) -> tuple[User, str]:
    """Create an active Administrator account with valid enrolled TOTP MFA."""
    secret = pyotp.random_base32()
    admin = User.objects.create_user(
        username=username,
        password=password,
        role=UserRole.ADMIN,
        full_name=full_name,
        is_active=True,
        mfa_enabled=True,
        must_change_password=must_change_password,
    )
    admin.mfa_secret_enc = encrypt_text(secret, f"mfa:{admin.id}")
    admin.save(update_fields=["mfa_secret_enc"])
    return admin, secret


def reauth_with_totp(client, password: str, secret: str) -> None:
    """Explicitly re-authenticate an MFA-enrolled client using password + current TOTP."""
    res = client.post(
        "/api/auth/reauthenticate/",
        {"password": password, "totp_code": pyotp.TOTP(secret).now()},
        format="json",
    )
    assert res.status_code == 200
