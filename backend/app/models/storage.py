from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class StorageFolder(Base):
    __tablename__ = "storage_folders"
    __table_args__ = (
        Index("ix_storage_folders_user_parent", "user_id", "parent_folder_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("storage_folders.id", ondelete="CASCADE"), nullable=True, index=True
    )
    folder_name: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="folders")
    parent: Mapped["StorageFolder | None"] = relationship(
        remote_side="StorageFolder.id", back_populates="children"
    )
    children: Mapped[list["StorageFolder"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan", passive_deletes=True
    )
    files: Mapped[list["StoredFile"]] = relationship(
        back_populates="folder", cascade="all, delete-orphan", passive_deletes=True
    )


class StoredFile(Base):
    __tablename__ = "stored_files"
    __table_args__ = (
        Index("ix_stored_files_user_folder", "user_id", "folder_id"),
        Index("ix_stored_files_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("storage_folders.id", ondelete="CASCADE"), nullable=True, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    # Relative path (inside uploads/vault) of the encrypted blob.
    stored_filename: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    file_format: Mapped[str] = mapped_column(String(16), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False, default="application/octet-stream")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)  # plaintext size
    encrypted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    encryption_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="files")
    folder: Mapped["StorageFolder | None"] = relationship(back_populates="files")


class VaultSettings(Base):
    __tablename__ = "vault_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    # Argon2id hash of the vault password (used only for verification).
    password_verifier: Mapped[str] = mapped_column(String(255), nullable=False)
    # Base64-encoded 16-byte salt for the Argon2id file-encryption key derivation.
    kdf_salt: Mapped[str] = mapped_column(String(64), nullable=False)
    kdf_params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    encryption_algorithm: Mapped[str] = mapped_column(
        String(48), nullable=False, default="AES-256-GCM", server_default="AES-256-GCM"
    )
    auto_lock_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default="15")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="vault_settings")
