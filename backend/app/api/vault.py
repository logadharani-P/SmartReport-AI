"""Vault management endpoints: setup, unlock, lock, status, auto-lock settings."""
from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.database.session import get_db
from app.models.user import User
from app.schemas.storage import (
    VaultSettingsUpdateRequest,
    VaultSetupRequest,
    VaultStatusOut,
    VaultUnlockRequest,
)
from app.storage import vault

router = APIRouter(prefix="/vault", tags=["vault"])


@router.get("/status", response_model=VaultStatusOut)
def vault_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VaultStatusOut:
    return vault.build_status(db, current_user.id)


@router.post(
    "/setup",
    response_model=VaultStatusOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("vault:setup", 20, 300))],
)
def vault_setup(
    payload: VaultSetupRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VaultStatusOut:
    # Vault setup should only be possible when not yet configured.
    return vault.setup_vault(db, current_user.id, payload.password, payload.auto_lock_minutes)


@router.post(
    "/unlock",
    response_model=VaultStatusOut,
    dependencies=[Depends(rate_limit("vault:unlock", 10, 60))],
)
def vault_unlock(
    payload: VaultUnlockRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VaultStatusOut:
    return vault.unlock_vault(db, current_user.id, payload.password)


@router.post("/lock", response_model=VaultStatusOut)
def vault_lock(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VaultStatusOut:
    vault.lock_vault(current_user.id)
    return vault.build_status(db, current_user.id)


@router.put("/settings", response_model=VaultStatusOut)
def vault_settings(
    payload: VaultSettingsUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VaultStatusOut:
    return vault.update_auto_lock(db, current_user.id, payload.auto_lock_minutes)
