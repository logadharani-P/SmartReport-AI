"""Encrypted, user-isolated file storage service (folders, uploads, rename/move,
search, download, delete)."""
from __future__ import annotations

import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.converters.registry import FORMAT_SPECS, normalize_format
from app.core.config import settings
from app.core.scanning import MalwareScanError, scan_file
from app.models.storage import StoredFile, StorageFolder
from app.schemas.storage import (
    BreadcrumbOut,
    FileListOut,
    FileUpdate,
    FolderCreate,
    FolderListOut,
    FolderOut,
    FolderUpdate,
    StoredFileOut,
    VaultStatusOut,
)
from app.services.file_detection import (
    FileValidationError,
    detect_and_validate_upload,
    sanitize_filename,
    split_name_and_extension,
)
from app.storage.vault import (
    VaultError,
    VaultNotFoundError,
    aad_for,
    build_status,
    decrypt_bytes,
    encrypt_bytes,
    generate_stored_filename,
    touch_vault,
)

logger = logging.getLogger("smartreport.storage")

SORT_COLUMNS = {
    "name": func.lower(StoredFile.original_filename),
    "size": StoredFile.file_size,
    "date": StoredFile.created_at,
}


# --------------------------------------------------------------------------- helpers


def _file_out(record: StoredFile) -> StoredFileOut:
    return StoredFileOut(
        id=record.id,
        original_filename=record.original_filename,
        file_format=record.file_format,
        mime_type=record.mime_type,
        file_size=record.file_size,
        folder_id=record.folder_id,
        encrypted=record.encrypted,
        created_at=record.created_at,
        updated_at=record.updated_at,
        download_url=f"{settings.api_prefix}/files/{record.id}/download",
    )


def _folder_out(record: StorageFolder) -> FolderOut:
    return FolderOut.model_validate(record)


def _get_file(db: Session, user_id: int, file_id: int) -> StoredFile:
    record = db.get(StoredFile, file_id)
    if record is None or record.user_id != user_id:
        raise VaultNotFoundError("File not found.")
    return record


def _get_folder(db: Session, user_id: int, folder_id: int) -> StorageFolder:
    folder = db.get(StorageFolder, folder_id)
    if folder is None or folder.user_id != user_id:
        raise VaultNotFoundError("Folder not found.")
    return folder


def _folder_name_taken(
    db: Session, user_id: int, parent_id: int | None, name: str, exclude_id: int | None = None
) -> bool:
    stmt = select(StorageFolder.id).where(
        StorageFolder.user_id == user_id,
        StorageFolder.folder_name.ilike(name),
    )
    if parent_id is None:
        stmt = stmt.where(StorageFolder.parent_folder_id.is_(None))
    else:
        stmt = stmt.where(StorageFolder.parent_folder_id == parent_id)
    if exclude_id is not None:
        stmt = stmt.where(StorageFolder.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def _file_name_taken(
    db: Session, user_id: int, folder_id: int | None, name: str, exclude_id: int | None = None
) -> bool:
    stmt = select(StoredFile.id).where(
        StoredFile.user_id == user_id,
        func.lower(StoredFile.original_filename) == name.lower(),
    )
    if folder_id is None:
        stmt = stmt.where(StoredFile.folder_id.is_(None))
    else:
        stmt = stmt.where(StoredFile.folder_id == folder_id)
    if exclude_id is not None:
        stmt = stmt.where(StoredFile.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def _unique_file_name(db: Session, user_id: int, folder_id: int | None, desired: str) -> str:
    """Return desired if free, otherwise append ' (1)', ' (2)', ... before the extension."""
    if not _file_name_taken(db, user_id, folder_id, desired):
        return desired
    stem, ext = split_name_and_extension(desired)
    for counter in range(1, 1000):
        candidate = f"{stem[:190]} ({counter})" + (f".{ext}" if ext else "")
        if not _file_name_taken(db, user_id, folder_id, candidate):
            return candidate
    raise VaultError("A unique filename could not be generated in this folder.", status_code=409)


def _vault_out(db: Session, user_id: int) -> VaultStatusOut:
    return build_status(db, user_id)


def _require_unlocked(db: Session, user_id: int) -> bytes:
    return touch_vault(db, user_id)


def _breadcrumbs(db: Session, user_id: int, folder: StorageFolder | None) -> list[BreadcrumbOut]:
    crumbs: list[BreadcrumbOut] = [BreadcrumbOut(id=None, folder_name="All Files")]
    if folder is None:
        return crumbs
    chain: list[StorageFolder] = []
    current: StorageFolder | None = folder
    guard = 0
    while current is not None and guard < 200:
        guard += 1
        if current.user_id != user_id:
            raise VaultNotFoundError("Folder not found.")
        chain.append(current)
        current = db.get(StorageFolder, current.parent_folder_id) if current.parent_folder_id else None
    for item in reversed(chain):
        crumbs.append(BreadcrumbOut(id=item.id, folder_name=item.folder_name))
    return crumbs


# --------------------------------------------------------------------------- listing


def list_files(
    db: Session,
    user_id: int,
    *,
    folder_id: int | None = None,
    search: str | None = None,
    sort: str = "date",
    order: str = "desc",
) -> FileListOut:
    _require_unlocked(db, user_id)
    current_folder: StorageFolder | None = None
    if folder_id is not None:
        current_folder = _get_folder(db, user_id, folder_id)

    sort_key = sort if sort in SORT_COLUMNS else "date"
    order_dir = "asc" if (order or "").lower() == "asc" else "desc"
    column = SORT_COLUMNS[sort_key]
    ordering = column.asc() if order_dir == "asc" else column.desc()
    tiebreak = StoredFile.id.asc() if order_dir == "asc" else StoredFile.id.desc()

    cleaned_search = (search or "").strip()
    folders: list[StorageFolder] = []
    if cleaned_search:
        pattern = f"%{cleaned_search.lower()}%"
        stmt = select(StoredFile).where(
            StoredFile.user_id == user_id,
            func.lower(StoredFile.original_filename).like(pattern),
        )
        ordering = column.asc() if order_dir == "asc" else column.desc()
        files = list(db.scalars(stmt.order_by(ordering, tiebreak)).all())
    else:
        stmt = select(StoredFile).where(StoredFile.user_id == user_id)
        if folder_id is None:
            stmt = stmt.where(StoredFile.folder_id.is_(None))
        else:
            stmt = stmt.where(StoredFile.folder_id == folder_id)
        files = list(db.scalars(stmt.order_by(ordering, tiebreak)).all())
        f_stmt = select(StorageFolder).where(StorageFolder.user_id == user_id)
        if folder_id is None:
            f_stmt = f_stmt.where(StorageFolder.parent_folder_id.is_(None))
        else:
            f_stmt = f_stmt.where(StorageFolder.parent_folder_id == folder_id)
        folders = list(db.scalars(f_stmt.order_by(func.lower(StorageFolder.folder_name).asc())).all())

    total_size = sum(f.file_size for f in files)
    return FileListOut(
        folder_id=folder_id,
        breadcrumbs=_breadcrumbs(db, user_id, current_folder),
        folders=[_folder_out(f) for f in folders],
        files=[_file_out(f) for f in files],
        total_files=len(files),
        total_size=total_size,
        vault=_vault_out(db, user_id),
        search=cleaned_search or None,
        sort=sort_key,
        order=order_dir,
    )


def list_all_folders(db: Session, user_id: int) -> FolderListOut:
    _require_unlocked(db, user_id)
    folders = list(
        db.scalars(
            select(StorageFolder)
            .where(StorageFolder.user_id == user_id)
            .order_by(func.lower(StorageFolder.folder_name).asc())
        ).all()
    )
    return FolderListOut(folders=[_folder_out(f) for f in folders], vault=_vault_out(db, user_id))


# --------------------------------------------------------------------------- folders


def create_folder(db: Session, user_id: int, payload: FolderCreate) -> FolderOut:
    _require_unlocked(db, user_id)
    parent_id = payload.parent_folder_id
    if parent_id is not None:
        _get_folder(db, user_id, parent_id)
    name = payload.folder_name.strip()
    if _folder_name_taken(db, user_id, parent_id, name):
        raise VaultError("A folder with this name already exists at this location.", status_code=409)
    folder = StorageFolder(user_id=user_id, parent_folder_id=parent_id, folder_name=name)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return _folder_out(folder)


def rename_folder(db: Session, user_id: int, folder_id: int, payload: FolderUpdate) -> FolderOut:
    _require_unlocked(db, user_id)
    folder = _get_folder(db, user_id, folder_id)
    name = payload.folder_name.strip()
    if _folder_name_taken(db, user_id, folder.parent_folder_id, name, exclude_id=folder.id):
        raise VaultError("A folder with this name already exists at this location.", status_code=409)
    folder.folder_name = name
    folder.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(folder)
    return _folder_out(folder)


def delete_folder(db: Session, user_id: int, folder_id: int) -> int:
    """Delete a folder, all descendant folders and all files inside them.
    Returns the number of files removed."""
    _require_unlocked(db, user_id)
    folder = _get_folder(db, user_id, folder_id)

    # Collect descendant folders breadth-first (ownership checked on every hop).
    descendants: list[StorageFolder] = [folder]
    queue: list[int] = [folder.id]
    while queue:
        parent = queue.pop()
        children = list(
            db.scalars(
                select(StorageFolder).where(
                    StorageFolder.user_id == user_id, StorageFolder.parent_folder_id == parent
                )
            ).all()
        )
        for child in children:
            descendants.append(child)
            queue.append(child.id)

    ids = [item.id for item in descendants]
    files = list(
        db.scalars(select(StoredFile).where(StoredFile.user_id == user_id, StoredFile.folder_id.in_(ids))).all()
    )
    stored_names = [f.stored_filename for f in files]
    for record in files:
        db.delete(record)
    db.flush()
    # Delete deepest folders first to respect the self-referencing foreign key.
    for item in sorted(descendants, key=lambda f: 0 if f.parent_folder_id is None else 1, reverse=True):
        db.delete(item)
    db.commit()
    for name in stored_names:
        try:
            (settings.vault_dir / name).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove encrypted blob after folder deletion")
    return len(files)


# --------------------------------------------------------------------------- files


def store_uploaded_file(
    db: Session,
    user_id: int,
    key: bytes,
    temp_path: Path,
    filename: str,
    content_type: str | None,
    folder_id: int | None,
) -> StoredFileOut:
    settings.ensure_directories()
    dest: Path | None = None
    try:
        if folder_id is not None:
            _get_folder(db, user_id, folder_id)
        cleaned = sanitize_filename(filename)
        detected = detect_and_validate_upload(
            temp_path,
            cleaned,
            content_type,
            allowed_formats=set(FORMAT_SPECS.keys()),
            max_bytes=settings.max_storage_file_bytes,
        )
        try:
            scan_file(temp_path)
        except MalwareScanError as exc:
            raise FileValidationError(str(exc)) from exc

        used = int(db.scalar(select(func.coalesce(func.sum(StoredFile.file_size), 0)).where(StoredFile.user_id == user_id)) or 0)
        if used + detected.size > settings.storage_quota_bytes:
            raise FileValidationError(
                f"Storage quota exceeded. Used {used // (1024 * 1024)} MB of {settings.storage_quota_mb} MB; "
                f"this file needs {detected.size / (1024 * 1024):.1f} MB. Delete files to free space."
            )

        unique_name = _unique_file_name(db, user_id, folder_id, cleaned)
        stored_rel, file_uuid = generate_stored_filename(user_id)
        dest = settings.vault_dir / stored_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        plaintext = temp_path.read_bytes()
        if len(plaintext) != detected.size:
            raise FileValidationError("The upload was interrupted or changed while being saved. Please try again.")
        blob = encrypt_bytes(key, plaintext, aad_for(user_id, stored_rel))
        # Write to a temp file then atomically rename so partial blobs are never visible.
        tmp_dest = dest.with_suffix(".enc.part")
        tmp_dest.write_bytes(blob)
        tmp_dest.replace(dest)

        record = StoredFile(
            user_id=user_id,
            folder_id=folder_id,
            original_filename=unique_name,
            stored_filename=stored_rel,
            file_format=detected.format,
            mime_type=detected.mime_type,
            file_size=detected.size,
            encrypted=True,
            encryption_metadata={
                "algorithm": "AES-256-GCM",
                "version": 1,
                "nonce_bytes": 12,
                "key_id": file_uuid,
            },
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return _file_out(record)
    except Exception:
        db.rollback()
        if dest is not None:
            try:
                dest.unlink(missing_ok=True)
                dest.with_suffix(".enc.part").unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        temp_path.unlink(missing_ok=True)


def download_stored_file(db: Session, user_id: int, key: bytes, file_id: int) -> tuple[bytes, str, str]:
    record = _get_file(db, user_id, file_id)
    if not record.encrypted:
        raise VaultError("This file is not stored in encrypted form.", status_code=500)
    blob_path = settings.vault_dir / record.stored_filename
    if not blob_path.is_file():
        raise VaultError("The stored file data is missing from secure storage.", status_code=404)
    blob = blob_path.read_bytes()
    plaintext = decrypt_bytes(key, blob, aad_for(user_id, record.stored_filename))
    if len(plaintext) != record.file_size:
        raise VaultError("The stored file failed its integrity check (size mismatch).", status_code=500)
    return plaintext, record.original_filename, record.mime_type


def update_stored_file(db: Session, user_id: int, file_id: int, payload: FileUpdate) -> StoredFileOut:
    _require_unlocked(db, user_id)
    record = _get_file(db, user_id, file_id)
    fields = payload.model_fields_set
    if not fields:
        raise VaultError("Nothing to update. Provide a new name or folder.")
    target_folder_id = record.folder_id
    moved = False
    if "folder_id" in fields:
        target_folder_id = payload.folder_id
        if target_folder_id is not None:
            _get_folder(db, user_id, target_folder_id)
        moved = target_folder_id != record.folder_id

    new_name: str | None = None
    if "original_filename" in fields:
        if payload.original_filename is None:
            raise VaultError("Filename cannot be empty.")
        cleaned = sanitize_filename(payload.original_filename)
        if not cleaned or cleaned == "untitled":
            raise VaultError("Filename cannot be empty.")
        new_ext = cleaned.rpartition(".")[2].lower() if "." in cleaned else ""
        if normalize_format(new_ext) != record.file_format:
            expected_exts = FORMAT_SPECS[record.file_format]["extensions"]
            expected = " or ".join("." + e for e in expected_exts)
            raise VaultError(
                f"The filename must keep the {expected} extension so the file type stays consistent.", status_code=400
            )
        new_name = cleaned

    if new_name is not None:
        if _file_name_taken(db, user_id, target_folder_id, new_name, exclude_id=record.id):
            raise VaultError("A file with this name already exists in the destination folder.", status_code=409)
        record.original_filename = new_name
    elif moved:
        record.original_filename = _unique_file_name(db, user_id, target_folder_id, record.original_filename)

    record.folder_id = target_folder_id
    record.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(record)
    return _file_out(record)


def delete_stored_file(db: Session, user_id: int, file_id: int) -> None:
    _require_unlocked(db, user_id)
    record = _get_file(db, user_id, file_id)
    stored = record.stored_filename
    db.delete(record)
    db.commit()
    try:
        (settings.vault_dir / stored).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove encrypted blob for deleted file")


def get_file_metadata(db: Session, user_id: int, file_id: int) -> StoredFileOut:
    _require_unlocked(db, user_id)
    return _file_out(_get_file(db, user_id, file_id))
