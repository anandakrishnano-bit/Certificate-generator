"""AES-256-GCM envelope encryption with key versioning and rotation support."""

from __future__ import annotations

import base64
import json
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

MAGIC_V1 = b"UCP1"
MAGIC_V2 = b"UCP2"
NONCE_SIZE = 12


def get_keyring() -> tuple[int, dict[int, bytes]]:
    """Return (active_key_version, {version: 32-byte KEK}). Never hardcoded in source."""
    keyring: dict[int, bytes] = {}
    keys_json = getattr(settings, "MASTER_KEYRING_JSON", "") or os.environ.get("MASTER_KEYRING_JSON", "")
    if keys_json:
        parsed = json.loads(keys_json)
        for ver_str, b64_key in parsed.items():
            raw = base64.urlsafe_b64decode(b64_key.encode("ascii"))
            if len(raw) != 32:
                raise RuntimeError(f"Key version {ver_str} must decode to 32 bytes.")
            keyring[int(ver_str)] = raw

    primary_b64 = getattr(settings, "MASTER_KEY_ENCRYPTION_KEY_B64", "")
    if primary_b64:
        primary_raw = base64.urlsafe_b64decode(primary_b64.encode("ascii"))
        if len(primary_raw) != 32:
            raise RuntimeError("MASTER_KEY_ENCRYPTION_KEY_B64 must decode to 32 bytes.")
        keyring.setdefault(1, primary_raw)

    if not keyring:
        raise RuntimeError("No Master Key Encryption Key configured.")
    cfg_ver = getattr(settings, "ACTIVE_KEY_VERSION", None)
    active_ver = int(cfg_ver) if cfg_ver is not None else max(keyring.keys())
    if active_ver not in keyring:
        active_ver = max(keyring.keys())
    return active_ver, keyring


def encrypt_envelope(plaintext: bytes, aad: bytes = b"") -> bytes:
    """Encrypt bytes using a fresh random 256-bit DEK wrapped by the active KEK version."""
    active_ver, keyring = get_keyring()
    kek = keyring[active_ver]
    dek = os.urandom(32)
    dek_nonce = os.urandom(NONCE_SIZE)
    wrapped_dek = AESGCM(kek).encrypt(dek_nonce, dek, aad)

    data_nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(dek).encrypt(data_nonce, plaintext, aad)

    return (
        MAGIC_V2
        + struct.pack(">IHH", active_ver, len(aad), len(wrapped_dek))
        + aad
        + dek_nonce
        + wrapped_dek
        + data_nonce
        + ciphertext
    )


def decrypt_envelope_with_version(blob: bytes, expected_aad: bytes | None = None) -> tuple[bytes, int]:
    """Decrypt and authenticate an envelope-encrypted payload, returning (plaintext, key_version)."""
    _, keyring = get_keyring()
    if blob.startswith(MAGIC_V2) and len(blob) >= len(MAGIC_V2) + 8:
        pos = len(MAGIC_V2)
        key_ver, aad_len, wrapped_len = struct.unpack(">IHH", blob[pos : pos + 8])
        pos += 8
    elif blob.startswith(MAGIC_V1) and len(blob) >= len(MAGIC_V1) + 4:
        pos = len(MAGIC_V1)
        key_ver = 1
        aad_len, wrapped_len = struct.unpack(">HH", blob[pos : pos + 4])
        pos += 4
    else:
        raise ValueError("Invalid encrypted envelope header.")

    if key_ver not in keyring:
        raise ValueError("Encryption key version is unavailable.")
    kek = keyring[key_ver]
    if pos + aad_len + NONCE_SIZE + wrapped_len + NONCE_SIZE > len(blob):
        raise ValueError("Truncated or malformed encrypted envelope.")
    aad = blob[pos : pos + aad_len]
    pos += aad_len
    if expected_aad is not None and aad != expected_aad:
        raise ValueError("Encrypted envelope AAD mismatch.")
    dek_nonce = blob[pos : pos + NONCE_SIZE]
    pos += NONCE_SIZE
    wrapped_dek = blob[pos : pos + wrapped_len]
    pos += wrapped_len
    data_nonce = blob[pos : pos + NONCE_SIZE]
    ciphertext = blob[pos + NONCE_SIZE :]

    dek = AESGCM(kek).decrypt(dek_nonce, wrapped_dek, aad)
    plaintext = AESGCM(dek).decrypt(data_nonce, ciphertext, aad)
    return plaintext, key_ver


def decrypt_envelope(blob: bytes, expected_aad: bytes | None = None) -> bytes:
    plaintext, _ = decrypt_envelope_with_version(blob, expected_aad=expected_aad)
    return plaintext


def rotate_envelope(blob: bytes, aad: bytes) -> bytes:
    """Re-encrypt an existing envelope under the current active KEK version."""
    plaintext, _ = decrypt_envelope_with_version(blob, expected_aad=aad)
    return encrypt_envelope(plaintext, aad=aad)


def encrypt_text(text: str, context: str) -> str:
    if not text:
        return ""
    return base64.b64encode(encrypt_envelope(text.encode("utf-8"), aad=context.encode("utf-8"))).decode("ascii")


def decrypt_text(b64_blob: str, context: str) -> str:
    if not b64_blob:
        return ""
    raw = decrypt_envelope(base64.b64decode(b64_blob), expected_aad=context.encode("utf-8"))
    return raw.decode("utf-8")
