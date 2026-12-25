from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.auth import validate_password_strength


def _clean_folder_name(value: str | None) -> str:
    cleaned = " ".join((value or "").split()).strip()
    if not cleaned:
        raise ValueError("Folder name cannot be empty.")
    if len(cleaned) > 160:
        raise ValueError("Folder name must be at most 160 characters long.")
    if cleaned in {".", ".."} or any(ch in cleaned for ch in '<>:"/\\|?*'):
        raise ValueError("Folder name contains characters that are not allowed.")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Folder name contains control characters.")
    return cleaned


class VaultSetupRequest(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)
    auto_lock_minutes: int | None = Field(default=None, ge=1, le=120)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_password_strength(value)

    @model_validator(mode="after")
    def passwords_match(self) -> "VaultSetupRequest":
        if self.password != self.confirm_password:
            raise ValueError("Vault password and confirmation do not match.")
        return self


class VaultUnlockRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class VaultSettingsUpdateRequest(BaseModel):
    auto_lock_minutes: int = Field(ge=1, le=120)


class VaultStatusOut(BaseModel):
    configured: bool
    unlocked: bool
    auto_lock_minutes: int | None
    expires_at: datetime | None
    encryption_algorithm: str | None
    kdf: str | None


class FolderCreate(BaseModel):
    folder_name: str = Field(min_length=1, max_length=160)
    parent_folder_id: int | None = None

    @field_validator("folder_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_folder_name(value)


class FolderUpdate(BaseModel):
    folder_name: str = Field(min_length=1, max_length=160)

    @field_validator("folder_name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_folder_name(value)


class FolderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    folder_name: str
    parent_folder_id: int | None
    created_at: datetime
    updated_at: datetime


class FolderListOut(BaseModel):
    folders: list[FolderOut]
    vault: VaultStatusOut


class BreadcrumbOut(BaseModel):
    id: int | None
    folder_name: str


class FileUpdate(BaseModel):
    original_filename: str | None = Field(default=None, max_length=255)
    folder_id: int | None = None


class StoredFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    file_format: str
    mime_type: str
    file_size: int
    folder_id: int | None
    encrypted: bool
    created_at: datetime
    updated_at: datetime
    download_url: str


class FileListOut(BaseModel):
    folder_id: int | None
    breadcrumbs: list[BreadcrumbOut]
    folders: list[FolderOut]
    files: list[StoredFileOut]
    total_files: int
    total_size: int
    vault: VaultStatusOut
    search: str | None = None
    sort: str
    order: str
