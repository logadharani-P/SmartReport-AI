from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.checklist import Checklist
    from app.models.conversion import ConversionHistory, ConversionUpload
    from app.models.storage import StoredFile, StorageFolder, VaultSettings


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    checklists: Mapped[list["Checklist"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    conversion_uploads: Mapped[list["ConversionUpload"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    conversion_history: Mapped[list["ConversionHistory"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    folders: Mapped[list["StorageFolder"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    files: Mapped[list["StoredFile"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    vault_settings: Mapped["VaultSettings | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )
