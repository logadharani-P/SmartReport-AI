"""Vault password verification, Argon2id key derivation, AES-256-GCM file
encryption and in-memory auto-locking key cache.

Security model
--------------
* Vault password: hashed with Argon2id (separate salt) and stored as
  ``password_verifier`` for verification only.
* File encryption key: 32 random-looking bytes derived from the vault password
  with Argon2id using a per-user random salt. The key is NEVER stored in the
  database or on disk; it only lives in server memory while the vault is
  unlocked and is discarded on lock, auto-lock or server restart.
* File contents: AES-256-GCM with a fresh random 96-bit nonce for every file.
  The associated data binds the ciphertext to the owning user and file id, so
  blobs cannot be swapped between files or users undetected.
* Blob layout: ``b"SRV1" || nonce (12 bytes) || ciphertext || GCM tag (16 bytes)``.
"""
from __future__ import annotations

import base64
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password, needs_rehash, verify_password
from app.models.storage import VaultSettings
from app.schemas.storage import VaultStatusOut

BLOB_MAGIC = b"SRV1"
NONCE_BYTES = 12
KEY_BYTES = 32
SALT_BYTES = 16
ENCRYPTION_ALGORITHM = "AES-256-GCM"
KDF_PARAMS = {
    "algorithm": "argon2id",
    "version": 19,
    "time_cost": 3,
    "memory_cost": 65536,
    "parallelism": 4,
    "hash_len": KEY_BYTES,
    "salt_bytes": SALT_BYTES,
}


class VaultError(Exception):
    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class VaultNotConfiguredError(VaultError):
    def __init__(self, detail: str = "Your vault is not set up yet. Create a vault password first.") -> None:
        super().__init__(detail, status_code=409)


class VaultLockedError(VaultError):
    def __init__(
        self,
        detail: str = "Your vault is locked. Enter your vault password to unlock it.",
    ) -> None:
        super().__init__(detail, status_code=423)


class VaultNotFoundError(VaultError):
    def __init__(self, detail: str = "Resource not found.") -> None:
        super().__init__(detail, status_code=404)


@dataclass
class _KeyEntry:
    key: bytes
    last_activity: float
    auto_lock_minutes: int


_cache_lock = threading.RLock()
_key_cache: dict[int, _KeyEntry] = {}

_key_derivation_lock = threading.Lock()


# --------------------------------------------------------------------------- crypto primitives


def derive_key(password: str, salt: bytes, params: dict | None = None) -> bytes:
    p = params or KDF_PARAMS
    # Argon2id is memory-hard; serialise derivations to avoid memory spikes under load.
    with _key_derivation_lock:
        return hash_secret_raw(
            secret=password.encode("utf-8"),
            salt=salt,
            time_cost=int(p.get("time_cost", 3)),
            memory_cost=int(p.get("memory_cost", 65536)),
            parallelism=int(p.get("parallelism", 4)),
            hash_len=int(p.get("hash_len", KEY_BYTES)),
            type=Type.ID,
        )


def aad_for(user_id: int, stored_filename: str) -> bytes:
    file_uuid = Path(stored_filename).stem
    return f"user:{user_id}:file:{file_uuid}".encode("utf-8")


def encrypt_bytes(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return BLOB_MAGIC + nonce + ciphertext


def decrypt_bytes(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < len(BLOB_MAGIC) + NONCE_BYTES + 16 or not blob.startswith(BLOB_MAGIC):
        raise VaultError("The stored file is damaged and cannot be decrypted.", status_code=500)
    nonce = blob[len(BLOB_MAGIC) : len(BLOB_MAGIC) + NONCE_BYTES]
    ciphertext = blob[len(BLOB_MAGIC) + NONCE_BYTES :]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise VaultError(
            "The stored file failed its integrity check and was not decrypted.", status_code=500
        ) from exc


# --------------------------------------------------------------------------- key cache


def _purge_expired(user_id: int) -> _KeyEntry | None:
    with _cache_lock:
        entry = _key_cache.get(user_id)
        if entry is not None and (time.time() - entry.last_activity) > entry.auto_lock_minutes * 60:
            _key_cache.pop(user_id, None)
            return None
        return entry


def clear_key_cache() -> None:
    with _cache_lock:
        _key_cache.clear()


def _get_settings_row(db: Session, user_id: int) -> VaultSettings | None:
    return db.scalar(select(VaultSettings).where(VaultSettings.user_id == user_id))


def _clamp_minutes(minutes: int | None) -> int:
    low = settings.vault_min_auto_lock_minutes
    high = settings.vault_max_auto_lock_minutes
    value = settings.vault_auto_lock_minutes if minutes is None else int(minutes)
    return max(low, min(high, value))


def build_status(db: Session, user_id: int) -> VaultStatusOut:
    row = _get_settings_row(db, user_id)
    if row is None:
        return VaultStatusOut(
            configured=False,
            unlocked=False,
            auto_lock_minutes=None,
            expires_at=None,
            encryption_algorithm=None,
            kdf=None,
        )
    entry = _purge_expired(user_id)
    expires_at = None
    if entry is not None:
        expires_at = datetime.fromtimestamp(
            entry.last_activity + entry.auto_lock_minutes * 60, tz=timezone.utc
        )
    return VaultStatusOut(
        configured=True,
        unlocked=entry is not None,
        auto_lock_minutes=row.auto_lock_minutes,
        expires_at=expires_at,
        encryption_algorithm=row.encryption_algorithm,
        kdf="Argon2id",
    )


def setup_vault(db: Session, user_id: int, password: str, auto_lock_minutes: int | None) -> VaultStatusOut:
    if _get_settings_row(db, user_id) is not None:
        raise VaultError("Your vault is already set up. Unlock it with your vault password.", status_code=409)
    minutes = _clamp_minutes(auto_lock_minutes)
    salt = os.urandom(SALT_BYTES)
    params = dict(KDF_PARAMS)
    key = derive_key(password, salt, params)
    verifier = hash_password(password)
    row = VaultSettings(
        user_id=user_id,
        password_verifier=verifier,
        kdf_salt=base64.b64encode(salt).decode("ascii"),
        kdf_params=params,
        encryption_algorithm=ENCRYPTION_ALGORITHM,
        auto_lock_minutes=minutes,
    )
    db.add(row)
    db.commit()
    with _cache_lock:
        _key_cache[user_id] = _KeyEntry(key=key, last_activity=time.time(), auto_lock_minutes=minutes)
    return build_status(db, user_id)


def unlock_vault(db: Session, user_id: int, password: str) -> VaultStatusOut:
    row = _get_settings_row(db, user_id)
    if row is None:
        raise VaultNotConfiguredError()
    if not verify_password(password, row.password_verifier):
        raise VaultError("Incorrect vault password. Please try again.", status_code=401)
    if needs_rehash(row.password_verifier):
        row.password_verifier = hash_password(password)
        db.commit()
    salt = base64.b64decode(row.kdf_salt)
    key = derive_key(password, salt, row.kdf_params)
    with _cache_lock:
        _key_cache[user_id] = _KeyEntry(
            key=key, last_activity=time.time(), auto_lock_minutes=row.auto_lock_minutes
        )
    return build_status(db, user_id)


def lock_vault(user_id: int) -> None:
    with _cache_lock:
        _key_cache.pop(user_id, None)


def touch_vault(db: Session, user_id: int) -> bytes:
    """Return the in-memory encryption key if the vault is unlocked, refreshing the
    inactivity timer. Raises VaultNotConfiguredError / VaultLockedError otherwise."""
    entry = _purge_expired(user_id)
    if entry is not None:
        with _cache_lock:
            current = _key_cache.get(user_id)
            if current is not None:
                current.last_activity = time.time()
                return current.key
    row = _get_settings_row(db, user_id)
    if row is None:
        raise VaultNotConfiguredError()
    raise VaultLockedError()


def update_auto_lock(db: Session, user_id: int, minutes: int) -> VaultStatusOut:
    key = touch_vault(db, user_id)  # requires an unlocked vault
    row = _get_settings_row(db, user_id)
    if row is None:
        raise VaultNotConfiguredError()
    clamped = _clamp_minutes(minutes)
    row.auto_lock_minutes = clamped
    db.commit()
    with _cache_lock:
        entry = _key_cache.get(user_id)
        if entry is not None:
            entry.auto_lock_minutes = clamped
            entry.last_activity = time.time()
    assert key  # key material was validated by touch_vault
    return build_status(db, user_id)


def generate_stored_filename(user_id: int) -> tuple[str, str]:
    """Return (relative_stored_name, key_id_uuid) for a new encrypted blob."""
    file_uuid = uuid.uuid4().hex
    return f"{user_id}/{file_uuid}.enc", file_uuid
