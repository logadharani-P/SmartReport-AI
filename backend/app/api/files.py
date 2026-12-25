"""Secure Storage endpoints: encrypted files and folders inside the unlocked vault."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.database.session import get_db
from app.models.user import User
from app.schemas.storage import (
    FileListOut,
    FileUpdate,
    FolderCreate,
    FolderListOut,
    FolderOut,
    FolderUpdate,
    StoredFileOut,
)
from app.services import conversion_service
from app.services.file_detection import FileValidationError
from app.storage import service as storage_service
from app.storage import vault

router = APIRouter(tags=["files"])


def _content_disposition(filename: str) -> str:
    fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename) or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


# --------------------------------------------------------------------------- vault guard


def _require_unlocked(db: Session, user_id: int) -> bytes:
    """Return the in-memory vault key or raise 409 (not configured) / 423 (locked)."""
    return vault.touch_vault(db, user_id)


# --------------------------------------------------------------------------- files


@router.get("/files", response_model=FileListOut)
def list_files(
    folder_id: int | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    sort: str = Query(default="date", pattern="^(name|size|date)$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileListOut:
    return storage_service.list_files(
        db, current_user.id, folder_id=folder_id, search=search, sort=sort, order=order
    )


@router.post(
    "/files",
    response_model=StoredFileOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("files:upload", 60, 60))],
)
async def upload_file(
    file: UploadFile = File(...),
    folder_id: int | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StoredFileOut:
    key = _require_unlocked(db, current_user.id)
    temp_path = None
    try:
        temp_path, _size = await conversion_service.save_upload_to_temp(
            file, settings.max_storage_file_bytes
        )
        return storage_service.store_uploaded_file(
            db,
            current_user.id,
            key,
            temp_path,
            file.filename or "",
            file.content_type,
            folder_id,
        )
    except FileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


@router.get("/files/{file_id}", response_model=StoredFileOut)
def get_file(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StoredFileOut:
    return storage_service.get_file_metadata(db, current_user.id, file_id)


@router.get("/files/{file_id}/download")
def download_file(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    key = _require_unlocked(db, current_user.id)
    plaintext, filename, mime = storage_service.download_stored_file(db, current_user.id, key, file_id)
    return Response(
        content=plaintext,
        media_type=mime or "application/octet-stream",
        headers={
            "Content-Disposition": _content_disposition(filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/files/{file_id}", response_model=StoredFileOut)
def update_file(
    file_id: int,
    payload: FileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StoredFileOut:
    return storage_service.update_stored_file(db, current_user.id, file_id, payload)


@router.delete("/files/{file_id}")
def delete_file(
    file_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    storage_service.delete_stored_file(db, current_user.id, file_id)
    return {"detail": "File deleted."}


# --------------------------------------------------------------------------- folders


@router.get("/folders", response_model=FolderListOut)
def list_folders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FolderListOut:
    return storage_service.list_all_folders(db, current_user.id)


@router.post("/folders", response_model=FolderOut, status_code=status.HTTP_201_CREATED)
def create_folder(
    payload: FolderCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FolderOut:
    return storage_service.create_folder(db, current_user.id, payload)


@router.put("/folders/{folder_id}", response_model=FolderOut)
def rename_folder(
    folder_id: int,
    payload: FolderUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FolderOut:
    return storage_service.rename_folder(db, current_user.id, folder_id, payload)


@router.delete("/folders/{folder_id}")
def delete_folder(
    folder_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    removed = storage_service.delete_folder(db, current_user.id, folder_id)
    return {"detail": "Folder deleted.", "deleted_files": removed}
