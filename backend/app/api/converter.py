"""Universal Document Converter endpoints."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.converters.common import ConversionError
from app.converters.registry import (
    FORMAT_SPECS,
    INPUT_FORMAT_ORDER,
    OUTPUT_FORMAT_ORDER,
    Route,
    all_routes,
    engine_status,
    get_route,
    ocr_available,
    routes_for_input,
    selected_ocr_engine,
)
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.database.session import get_db
from app.models.conversion import ConversionHistory
from app.models.user import User
from app.schemas.converter import (
    CompatibilityOut,
    ConversionListOut,
    ConversionOut,
    ConvertRequest,
    FormatOut,
    FormatsResponse,
    OCRReviewRequest,
    UploadOut,
)
from app.services import conversion_service
from app.services.file_detection import MIME_BY_FORMAT, FileValidationError, normalize_mime_type

router = APIRouter(prefix="/converter", tags=["converter"])


def _compat(route: Route, engines: dict[str, bool]) -> CompatibilityOut:
    return CompatibilityOut(
        input_format=route.input_format,
        output_format=route.output_format,
        output_label=route.output_label,
        engine=route.engine_label,
        engine_available=bool(engines.get(route.engine_key, False)),
        requires_ocr=route.requires_ocr,
        grammar_supported=route.grammar_supported,
        layout_reconstruction=route.layout_reconstruction,  # type: ignore[arg-type]
        editable_output=route.editable_output,
        limitations=list(route.limitations),
    )


def _format_out(fmt: str) -> FormatOut:
    spec = FORMAT_SPECS[fmt]
    return FormatOut(
        id=fmt,
        label=spec["label"],
        category=spec["category"],
        extensions=list(spec["extensions"]),
    )


def _grammar_state() -> tuple[bool, str | None, str | None]:
    from app.services.grammar import grammar_service

    available, reason = grammar_service.availability()
    model = settings.llm_model if settings.llm_enabled else None
    return bool(available), reason, model


@router.get("/formats", response_model=FormatsResponse)
def get_formats() -> FormatsResponse:
    engines = engine_status()
    grammar_available, grammar_reason, grammar_model = _grammar_state()
    return FormatsResponse(
        inputs=[_format_out(fmt) for fmt in INPUT_FORMAT_ORDER],
        outputs=[_format_out(fmt) for fmt in OUTPUT_FORMAT_ORDER],
        compatibility=[_compat(route, engines) for route in all_routes()],
        max_upload_mb=settings.max_upload_size_mb,
        grammar_available=grammar_available,
        grammar_unavailable_reason=grammar_reason,
        grammar_model=grammar_model,
        ocr_engine=selected_ocr_engine(),
        ocr_available=ocr_available(),
        libreoffice_available=bool(engines.get("libreoffice")),
        engines=engines,
    )


@router.get("/compatibility", response_model=list[CompatibilityOut])
def get_compatibility(
    input_format: str | None = Query(default=None, max_length=16),
    output_format: str | None = Query(default=None, max_length=16),
) -> list[CompatibilityOut]:
    engines = engine_status()
    if input_format and output_format:
        route = get_route(input_format.lower(), output_format.lower())
        return [_compat(route, engines)] if route else []
    if input_format:
        return [_compat(r, engines) for r in routes_for_input(input_format.lower())]
    return [_compat(r, engines) for r in all_routes()]


@router.post(
    "/upload",
    response_model=UploadOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("converter:upload", 60, 60))],
)
async def upload_for_conversion(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UploadOut:
    temp_path = None
    try:
        temp_path, _size = await conversion_service.save_upload_to_temp(file, settings.max_upload_bytes)
        record, detected, routes = conversion_service.stage_conversion_upload(
            db, current_user.id, temp_path, file.filename or "", file.content_type
        )
    except FileValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    engines = engine_status()
    grammar_available, grammar_reason, _model = _grammar_state()
    spec = FORMAT_SPECS[detected.format]
    return UploadOut(
        upload_id=record.id,
        original_filename=record.original_filename,
        input_format=detected.format,
        input_label=spec["label"],
        category=spec["category"],
        file_size=record.file_size,
        mime_type=record.mime_type,
        compatibility=[_compat(route, engines) for route in routes],
        grammar_available=grammar_available,
        grammar_unavailable_reason=grammar_reason,
    )


@router.post(
    "/convert",
    response_model=ConversionOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("converter:convert", 60, 60))],
)
def convert_file(
    payload: ConvertRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversionOut:
    upload = conversion_service.get_owned_upload(db, current_user.id, payload.upload_id)
    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The uploaded file was not found or has expired. Please upload it again.",
        )
    try:
        conv, _reason = conversion_service.start_conversion(
            db, current_user.id, upload, payload.output_format, payload.grammar_correction
        )
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:  # e.g. AI availability probe failure
        from app.converters.common import GrammarError

        if isinstance(exc, GrammarError):
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        raise
    background_tasks.add_task(conversion_service.run_conversion_job, conv.id, upload.id)
    db.refresh(conv)
    return conversion_service.conversion_to_out(conv)


@router.get("/history", response_model=ConversionListOut)
def conversion_history(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: str | None = Query(default=None, alias="status", max_length=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversionListOut:
    base = select(ConversionHistory).where(ConversionHistory.user_id == current_user.id)
    count_stmt = select(func.count(ConversionHistory.id)).where(ConversionHistory.user_id == current_user.id)
    if status_filter:
        base = base.where(ConversionHistory.status == status_filter)
        count_stmt = count_stmt.where(ConversionHistory.status == status_filter)
    total = int(db.scalar(count_stmt) or 0)
    rows = list(
        db.scalars(
            base.order_by(ConversionHistory.created_at.desc(), ConversionHistory.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return ConversionListOut(items=[conversion_service.conversion_to_out(c) for c in rows], total=total)


@router.get("/status/{conversion_id}", response_model=ConversionOut)
def conversion_status(
    conversion_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversionOut:
    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversion not found.")
    return conversion_service.conversion_to_out(conv)


@router.get("/download/{conversion_id}")
def download_conversion(
    conversion_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        path, filename = conversion_service.get_conversion_download(db, current_user.id, conversion_id)
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    conv = db.get(ConversionHistory, conversion_id)
    media_type = MIME_BY_FORMAT.get(conv.output_format, "application/octet-stream") if conv else "application/octet-stream"
    return FileResponse(
        path,
        media_type=normalize_mime_type(media_type) or media_type,
        filename=filename,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/ocr-source-image/{conversion_id}")
def ocr_source_image(
    conversion_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        path, filename = conversion_service.get_ocr_source_image(db, current_user.id, conversion_id)
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    conv = db.get(ConversionHistory, conversion_id)
    media_type = (
        MIME_BY_FORMAT.get(conv.input_format, "application/octet-stream") if conv else "application/octet-stream"
    )
    return FileResponse(
        path,
        media_type=normalize_mime_type(media_type) or media_type,
        filename=filename,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/ocr-searchable-pdf/{conversion_id}")
def ocr_searchable_pdf(
    conversion_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download a searchable PDF (original image + invisible OCR text layer).

    This is NOT an editable PDF: the page stays an image and only its text layer
    is searchable/selectable. DOCX/XLSX/TXT outputs are the editable versions.
    """
    from app.ocr.searchable_pdf import build_searchable_pdf

    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != current_user.id or conv.status != "completed":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversion not found.")
    metadata = conv.ocr_metadata if isinstance(conv.ocr_metadata, dict) else None
    if not metadata:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This conversion has no OCR metadata for a searchable PDF.",
        )
    try:
        source_path, _source_name = conversion_service.get_ocr_source_image(
            db, current_user.id, conversion_id
        )
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    fd, temp_name = tempfile.mkstemp(prefix="smartreport_searchable_", suffix=".pdf")
    os.close(fd)
    dest_path = Path(temp_name)
    try:
        build_searchable_pdf(metadata, source_path, dest_path)
    except ConversionError as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    stem = Path(conv.original_filename or "document").stem
    return FileResponse(
        dest_path,
        media_type="application/pdf",
        filename=f"{stem}_searchable.pdf",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-SmartReport-PDF-Type": "searchable-text-layer",
            "X-SmartReport-Editable": "false",
        },
        background=BackgroundTask(lambda: dest_path.unlink(missing_ok=True)),
    )


@router.patch("/ocr-review/{conversion_id}", response_model=ConversionOut)
def save_ocr_review(
    conversion_id: int,
    payload: OCRReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversionOut:
    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversion not found.")
    try:
        conv = conversion_service.apply_ocr_review_edits(
            db, conv, [edit.model_dump() for edit in payload.edits]
        )
    except ConversionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return conversion_service.conversion_to_out(conv)


@router.delete("/history/{conversion_id}", status_code=status.HTTP_200_OK)
def delete_conversion(
    conversion_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversion not found.")
    if conv.status in ("uploaded", "processing"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This conversion is still being processed and cannot be removed yet.",
        )
    output_ref = conv.output_file_reference
    conversion_service.remove_ocr_asset(conv)
    db.delete(conv)
    db.commit()
    if output_ref:
        try:
            conversion_service._safe_relative(settings.uploads_path, output_ref).unlink(missing_ok=True)
        except Exception:
            pass
    return {"detail": "Conversion record deleted."}
