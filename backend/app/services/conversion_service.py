"""Conversion orchestration: staging uploads, running jobs in the background,
persisting real status/progress and managing generated output files."""
from __future__ import annotations

import copy
import logging
import os
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.converters.common import ConversionContext, ConversionError
from app.converters.pipeline import run_conversion
from app.ocr.metadata import apply_cell_edits, public_ocr_metadata
from app.converters.registry import (
    FORMAT_SPECS,
    engine_status,
    get_route,
    is_output_format,
)
from app.core.config import settings
from app.core.scanning import MalwareScanError, scan_file
from app.database.session import SessionLocal
from app.models.conversion import ConversionHistory, ConversionUpload
from app.schemas.converter import ConversionOut
from app.services.office import remove_tree
from app.services.file_detection import (
    DetectedFile,
    FileValidationError,
    detect_and_validate_upload,
    sanitize_filename,
    verify_generated_output,
)

logger = logging.getLogger("smartreport.converter")

CHUNK_SIZE = 1024 * 1024


# --------------------------------------------------------------------------- staging


async def save_upload_to_temp(upload: UploadFile, max_bytes: int) -> tuple[Path, int]:
    """Stream an upload to a private temp file with a hard size limit."""
    settings.temporary_path.mkdir(parents=True, exist_ok=True)
    temp_path = settings.temporary_path / f"upload_{uuid.uuid4().hex}.part"
    total = 0
    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise FileValidationError(
                        f"The file is too large. The maximum allowed size is {max_bytes // (1024 * 1024)} MB."
                    )
                handle.write(chunk)
        if total == 0:
            raise FileValidationError("The file is empty.")
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return temp_path, total


def stage_conversion_upload(
    db: Session,
    user_id: int,
    temp_path: Path,
    filename: str,
    content_type: str | None,
) -> tuple[ConversionUpload, DetectedFile, list]:
    """Validate a temp file, move it into private staging and return the record + routes."""
    settings.ensure_directories()
    cleaned_name = sanitize_filename(filename)
    try:
        detected = detect_and_validate_upload(
            temp_path,
            cleaned_name,
            content_type,
            max_bytes=settings.max_upload_bytes,
        )
        try:
            scan_file(temp_path)
        except MalwareScanError as exc:
            raise FileValidationError(str(exc)) from exc

        routes = [r for r in _routes_for(detected.format)]
        if not routes:
            raise FileValidationError(
                f"{detected.label} files have no available conversion targets."
            )

        upload_id = uuid.uuid4().hex
        stored_rel = f"converter_uploads/{user_id}/{upload_id}.{detected.extension}"
        dest = settings.uploads_path / stored_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(temp_path), str(dest))
        record = ConversionUpload(
            id=upload_id,
            user_id=user_id,
            original_filename=cleaned_name,
            stored_path=stored_rel,
            input_format=detected.format,
            mime_type=content_type,
            file_size=detected.size,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record, detected, routes
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def _routes_for(input_format: str):
    from app.converters.registry import routes_for_input

    return routes_for_input(input_format)


def get_owned_upload(db: Session, user_id: int, upload_id: str) -> ConversionUpload | None:
    upload = db.get(ConversionUpload, upload_id)
    if upload is None or upload.user_id != user_id:
        return None
    return upload


# --------------------------------------------------------------------------- conversion records


def conversion_to_out(conv: ConversionHistory) -> ConversionOut:
    download_url = None
    if conv.status == "completed" and conv.output_file_reference:
        download_url = f"{settings.api_prefix}/converter/download/{conv.id}"
    return ConversionOut(
        id=conv.id,
        original_filename=conv.original_filename,
        input_format=conv.input_format,
        output_format=conv.output_format,
        output_filename=conv.output_filename,
        output_size=conv.output_size,
        grammar_correction_enabled=conv.grammar_correction_enabled,
        status=conv.status,  # type: ignore[arg-type]
        progress=conv.progress,
        stage=conv.stage,
        engine=conv.engine,
        ocr_used=conv.ocr_used,
        error_message=conv.error_message,
        warning_message=conv.warning_message,
        ocr_metadata=public_ocr_metadata(conv.ocr_metadata, conv.id),
        created_at=conv.created_at,
        completed_at=conv.completed_at,
        download_url=download_url,
    )


def start_conversion(
    db: Session,
    user_id: int,
    upload: ConversionUpload,
    output_format: str,
    grammar_correction: bool,
) -> tuple[ConversionHistory, str | None]:
    """Create a queued conversion record. Returns (record, route.engine unavailable reason)."""
    target = (output_format or "").strip().lower()
    if not is_output_format(target):
        raise ConversionError(f"'{output_format}' is not a supported output format.")
    route = get_route(upload.input_format, target)
    if route is None:
        raise ConversionError(
            f"Converting {FORMAT_SPECS[upload.input_format]['label']} to {target.upper()} is not supported. "
            "Choose one of the output formats offered for this file."
        )
    if not engine_status().get(route.engine_key, False):
        if route.engine_key == "libreoffice":
            raise ConversionError(
                "This conversion requires LibreOffice, which is not configured on the server."
            )
        if route.engine_key == "ocr":
            raise ConversionError(
                "This conversion requires an OCR engine, which is not installed on the server."
            )
        raise ConversionError("The processing engine required for this conversion is unavailable.")
    if grammar_correction and not route.grammar_supported:
        raise ConversionError(
            "AI grammar correction is not available for this conversion target. "
            "Uncheck 'Improve English Grammar' or choose an editable output format such as DOCX, TXT, XLSX or PPTX."
        )
    if grammar_correction:
        from app.services.grammar import grammar_service

        available, reason = grammar_service.availability()
        if not available:
            raise ConversionError(reason or "AI grammar correction is not available right now.")

    conv = ConversionHistory(
        user_id=user_id,
        original_filename=upload.original_filename,
        input_format=upload.input_format,
        output_format=target,
        grammar_correction_enabled=bool(grammar_correction),
        status="uploaded",
        progress=5,
        stage="Queued for processing",
        engine=route.engine_label,
        ocr_used=False,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv, None


def mark_conversion_failed(db: Session, conv: ConversionHistory, message: str) -> None:
    conv.status = "failed"
    conv.stage = "Failed"
    conv.error_message = message[:2000]
    conv.completed_at = datetime.now(timezone.utc)
    db.commit()


def _safe_relative(uploads_root: Path, relative: str) -> Path:
    root = uploads_root.resolve()
    candidate = (uploads_root / relative).resolve()
    if root != candidate and root not in candidate.parents:
        raise ConversionError("Invalid stored file reference.")
    return candidate


def run_conversion_job(conversion_id: int, upload_id: str) -> None:
    """Background worker (runs in a threadpool). Real status and progress are committed
    to PostgreSQL at every stage."""
    db = SessionLocal()
    workdir: Path | None = None
    upload_path: Path | None = None
    source_asset_path: Path | None = None
    upload_exists = False
    try:
        conv = db.get(ConversionHistory, conversion_id)
        upload = db.get(ConversionUpload, upload_id)
        if conv is None or upload is None or conv.user_id != upload.user_id:
            return
        route = get_route(upload.input_format, conv.output_format)
        if route is None:
            mark_conversion_failed(db, conv, "The requested conversion route is no longer available.")
            return

        settings.ensure_directories()
        try:
            upload_path = _safe_relative(settings.uploads_path, upload.stored_path)
            upload_exists = upload_path.is_file()
            if not upload_exists:
                raise ConversionError("The uploaded source file is no longer available. Please upload it again.")

            conv.status = "processing"
            conv.progress = 8
            conv.stage = "Preparing source file"
            conv.error_message = None
            db.commit()

            work_uuid = uuid.uuid4().hex
            workdir = settings.temporary_path / "conversions" / work_uuid
            workdir.mkdir(parents=True, exist_ok=True)
            source_copy = workdir / f"source.{upload.input_format}"
            shutil.copyfile(upload_path, source_copy)

            def progress_callback(percent: int, stage: str) -> None:
                try:
                    conv.progress = max(0, min(99, int(percent)))
                    conv.stage = stage[:160]
                    db.commit()
                except Exception:
                    db.rollback()

            ctx = ConversionContext(
                source_path=source_copy,
                src_format=upload.input_format,
                dst_format=conv.output_format,
                workdir=workdir,
                grammar=bool(conv.grammar_correction_enabled),
                progress_cb=progress_callback,
            )
            ctx.progress(12, "Starting conversion")
            result_path = run_conversion(ctx, route)
            ctx.progress(92, "Validating generated file")
            try:
                verify_generated_output(result_path, conv.output_format)
            except RuntimeError as exc:
                raise ConversionError(
                    "The processor finished but the generated file failed validation. No download was produced."
                ) from exc

            # Persist output outside any public directory.
            user_dir = settings.converter_outputs_dir / str(conv.user_id)
            user_dir.mkdir(parents=True, exist_ok=True)
            stored_name = f"{work_uuid}.{conv.output_format}"
            final_path = user_dir / stored_name
            shutil.copyfile(result_path, final_path)
            final_size = final_path.stat().st_size
            if final_size <= 0:
                final_path.unlink(missing_ok=True)
                raise ConversionError("The generated output file is empty. No download was produced.")

            original_stem = Path(upload.original_filename).stem or "converted"
            download_name = sanitize_filename(f"{original_stem}_converted.{conv.output_format}")
            rel_output = f"conversions/{conv.user_id}/{stored_name}"

            # Preserve the original source image for side-by-side OCR review.
            metadata = ctx.ocr_metadata
            if isinstance(metadata, dict):
                asset_rel = f"conversion_assets/{conv.user_id}/{work_uuid}_source.{upload.input_format}"
                asset_path = settings.uploads_path / asset_rel
                try:
                    asset_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(upload_path, asset_path)
                    metadata["_source_image_reference"] = asset_rel
                    metadata["_source_image_mime_type"] = upload.mime_type
                    source_asset_path = asset_path
                except Exception:
                    logger.warning("Could not preserve OCR source image for review", exc_info=True)
                    metadata.pop("_source_image_reference", None)
                    metadata.pop("_source_image_mime_type", None)

            conv.status = "completed"
            conv.progress = 100
            conv.stage = "Completed"
            conv.output_file_reference = rel_output
            conv.output_filename = download_name
            conv.output_size = final_size
            conv.engine = route.engine_label
            conv.ocr_used = bool(ctx.ocr_used or route.requires_ocr)
            conv.warning_message = "\n".join(ctx.warnings) if ctx.warnings else None
            conv.ocr_metadata = metadata if isinstance(metadata, dict) else None
            conv.error_message = None
            conv.completed_at = datetime.now(timezone.utc)
            db.commit()
        except ConversionError as exc:
            db.rollback()
            if source_asset_path is not None:
                source_asset_path.unlink(missing_ok=True)
            conv = db.get(ConversionHistory, conversion_id)
            if conv is not None:
                mark_conversion_failed(db, conv, str(exc))
        except Exception:
            logger.exception("Unexpected conversion job failure (conversion_id=%s)", conversion_id)
            db.rollback()
            if source_asset_path is not None:
                source_asset_path.unlink(missing_ok=True)
            conv = db.get(ConversionHistory, conversion_id)
            if conv is not None:
                mark_conversion_failed(
                    db,
                    conv,
                    "The conversion failed unexpectedly while processing this file. "
                    "It may be damaged or use unsupported features.",
                )
    finally:
        # Remove the staged upload and temporary work directory.
        try:
            if upload_exists and upload_path is not None:
                upload_path.unlink(missing_ok=True)
            upload = db.get(ConversionUpload, upload_id)
            if upload is not None:
                db.delete(upload)
                db.commit()
        except Exception:
            db.rollback()
            logger.warning("Could not clean up staged upload %s", upload_id)
        if workdir is not None:
            remove_tree(workdir)
        db.close()


# --------------------------------------------------------------------------- maintenance


def recover_interrupted_conversions() -> int:
    """At startup, mark jobs that were queued/processing when the server stopped as failed."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        result = db.execute(
            update(ConversionHistory)
            .where(ConversionHistory.status.in_(["uploaded", "processing"]))
            .values(
                status="failed",
                stage="Failed",
                error_message="Processing was interrupted because the server restarted. Please convert the file again.",
                completed_at=now,
            )
        )
        # Also invalidate stale staged uploads and clean leftover temp files.
        cutoff = now - timedelta(hours=24)
        stale_uploads = db.scalars(select(ConversionUpload).where(ConversionUpload.created_at < cutoff)).all()
        for upload in stale_uploads:
            try:
                _safe_relative(settings.uploads_path, upload.stored_path).unlink(missing_ok=True)
            except Exception:
                pass
            db.delete(upload)
        db.commit()
        return int(result.rowcount or 0)
    except Exception:
        db.rollback()
        logger.exception("Failed to recover interrupted conversions")
        return 0
    finally:
        db.close()


def cleanup_temp_directory() -> None:
    """Remove leftover conversion temp folders from previous runs.

    The pre-warmed LibreOffice profile template is kept when complete; partial
    template builds and per-conversion profile copies are always removed.
    """
    base = settings.temporary_path / "conversions"
    if base.is_dir():
        remove_tree(base)
    for leftover in settings.temporary_path.glob("upload_*.part"):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            pass
    for pattern in ("lo_profile_*", "lo_tpl_profile_*", "lo_tpl_doc_*", "lo_tpl_out_*"):
        for leftover in settings.temporary_path.glob(pattern):
            remove_tree(leftover)
    template = settings.temporary_path / "lo_warm_profile"
    if template.is_dir() and not (template / ".smartreport-ready").is_file():
        remove_tree(template)


def get_conversion_download(db: Session, user_id: int, conversion_id: int):
    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != user_id:
        raise ConversionError("Conversion record not found.")
    if conv.status != "completed" or not conv.output_file_reference:
        raise ConversionError("The converted file is not available for download.")
    path = _safe_relative(settings.uploads_path, conv.output_file_reference)
    if not path.is_file():
        raise ConversionError("The converted file is no longer available on the server.")
    return path, conv.output_filename or f"converted.{conv.output_format}"


# --------------------------------------------------------------------------- OCR review


def get_ocr_source_image(db: Session, user_id: int, conversion_id: int) -> tuple[Path, str]:
    conv = db.get(ConversionHistory, conversion_id)
    if conv is None or conv.user_id != user_id:
        raise ConversionError("Conversion record not found.")
    metadata = conv.ocr_metadata if isinstance(conv.ocr_metadata, dict) else {}
    ref = metadata.get("_source_image_reference")
    if conv.status != "completed" or not ref:
        raise ConversionError("The original source image is not available for this conversion.")
    path = _safe_relative(settings.uploads_path, str(ref))
    if not path.is_file():
        raise ConversionError("The original source image is no longer available on the server.")
    suffix = path.suffix or f".{conv.input_format}"
    filename = sanitize_filename(f"{Path(conv.original_filename).stem}_source{suffix}")
    return path, filename


def remove_ocr_asset(conv: ConversionHistory) -> None:
    metadata = conv.ocr_metadata if isinstance(conv.ocr_metadata, dict) else {}
    ref = metadata.get("_source_image_reference")
    if not ref:
        return
    try:
        _safe_relative(settings.uploads_path, str(ref)).unlink(missing_ok=True)
    except Exception:
        logger.warning("Could not remove OCR source image asset for conversion %s", conv.id)


def apply_ocr_review_edits(
    db: Session,
    conv: ConversionHistory,
    edits: list[dict],
) -> ConversionHistory:
    """Apply manual cell edits, regenerate the output file and persist metadata."""
    if conv.status != "completed":
        raise ConversionError("Only completed conversions can be reviewed.")
    if not isinstance(conv.ocr_metadata, dict) or not conv.ocr_metadata.get("tables"):
        raise ConversionError("This conversion has no editable OCR table cells to review.")
    if not conv.output_file_reference:
        raise ConversionError("The converted file is not available for review.")
    output_path = _safe_relative(settings.uploads_path, conv.output_file_reference)
    if not output_path.is_file():
        raise ConversionError("The converted file is no longer available on the server.")

    metadata = copy.deepcopy(conv.ocr_metadata)
    try:
        updated = apply_cell_edits(metadata, edits)
    except ValueError as exc:
        raise ConversionError(str(exc)) from exc

    from app.services.ocr_review import regenerate_ocr_output

    settings.ensure_directories()
    review_dir = settings.temporary_path / "ocr_review"
    review_dir.mkdir(parents=True, exist_ok=True)
    suffix = output_path.suffix or f".{conv.output_format}"
    tmp_path = review_dir / f"review_{uuid.uuid4().hex}{suffix}"
    sibling = output_path.with_name(f"{output_path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        regenerate_ocr_output(metadata, conv.output_format, tmp_path)
        try:
            verify_generated_output(tmp_path, conv.output_format)
        except RuntimeError as exc:
            raise ConversionError(
                "The reviewed output could not be validated; the previous download was kept."
            ) from exc
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tmp_path, sibling)
        os.replace(sibling, output_path)
        review = metadata.setdefault("review", {})
        review["updated_at"] = datetime.now(timezone.utc).isoformat()
        review["applied_edits"] = int(review.get("applied_edits", 0)) + len(updated)
        conv.ocr_metadata = metadata
        conv.output_size = output_path.stat().st_size
        db.commit()
        db.refresh(conv)
        return conv
    except Exception:
        sibling.unlink(missing_ok=True)
        db.rollback()
        raise
    finally:
        tmp_path.unlink(missing_ok=True)
