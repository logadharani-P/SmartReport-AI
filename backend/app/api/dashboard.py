"""Dashboard summary with real per-user statistics and recent activity."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, serialize_user
from app.database.session import get_db
from app.models.checklist import Checklist, ChecklistTask
from app.models.conversion import ConversionHistory
from app.models.storage import StoredFile
from app.models.user import User
from app.schemas.dashboard import ActivityItem, DashboardStats, DashboardSummaryOut
from app.services import conversion_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummaryOut)
def dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryOut:
    uid = current_user.id

    converted = int(
        db.scalar(
            select(func.count(ConversionHistory.id)).where(
                ConversionHistory.user_id == uid, ConversionHistory.status == "completed"
            )
        )
        or 0
    )
    failed = int(
        db.scalar(
            select(func.count(ConversionHistory.id)).where(
                ConversionHistory.user_id == uid, ConversionHistory.status == "failed"
            )
        )
        or 0
    )
    checklist_count = int(
        db.scalar(select(func.count(Checklist.id)).where(Checklist.user_id == uid)) or 0
    )
    task_total = int(
        db.scalar(
            select(func.count(ChecklistTask.id))
            .join(Checklist, Checklist.id == ChecklistTask.checklist_id)
            .where(Checklist.user_id == uid)
        )
        or 0
    )
    task_done = int(
        db.scalar(
            select(func.count(ChecklistTask.id))
            .join(Checklist, Checklist.id == ChecklistTask.checklist_id)
            .where(Checklist.user_id == uid, ChecklistTask.is_completed.is_(True))
        )
        or 0
    )
    stored_files = int(
        db.scalar(select(func.count(StoredFile.id)).where(StoredFile.user_id == uid)) or 0
    )
    storage_bytes = int(
        db.scalar(
            select(func.coalesce(func.sum(StoredFile.file_size), 0)).where(StoredFile.user_id == uid)
        )
        or 0
    )

    stats = DashboardStats(
        documents_converted=converted,
        conversions_failed=failed,
        checklists=checklist_count,
        tasks_pending=task_total - task_done,
        tasks_completed=task_done,
        stored_files=stored_files,
        storage_bytes=storage_bytes,
    )

    activities: list[ActivityItem] = []

    recent_conversions = list(
        db.scalars(
            select(ConversionHistory)
            .where(ConversionHistory.user_id == uid)
            .order_by(ConversionHistory.created_at.desc(), ConversionHistory.id.desc())
            .limit(8)
        ).all()
    )
    for conv in recent_conversions:
        status_text = {
            "completed": "Completed",
            "failed": "Failed",
            "processing": "Processing",
            "uploaded": "Queued",
        }.get(conv.status, conv.status)
        activities.append(
            ActivityItem(
                id=f"conversion-{conv.id}",
                kind="conversion",
                title=f"{conv.original_filename}",
                detail=(
                    f"{conv.input_format.upper()} to {conv.output_format.upper()} — {status_text}"
                    + (" (OCR)" if conv.ocr_used else "")
                    + (" (AI grammar)" if conv.grammar_correction_enabled else "")
                ),
                timestamp=conv.completed_at or conv.created_at,
                status=conv.status,
                link="/converter",
            )
        )

    recent_checklists = list(
        db.scalars(
            select(Checklist)
            .where(Checklist.user_id == uid)
            .order_by(Checklist.updated_at.desc(), Checklist.id.desc())
            .limit(5)
        ).all()
    )
    for checklist in recent_checklists:
        total = len(checklist.tasks)
        done = sum(1 for t in checklist.tasks if t.is_completed)
        activities.append(
            ActivityItem(
                id=f"checklist-{checklist.id}",
                kind="checklist",
                title=checklist.title,
                detail=f"Checklist updated — {done} of {total} tasks done",
                timestamp=checklist.updated_at,
                status="active",
                link=f"/checklists/{checklist.id}",
            )
        )

    recent_files = list(
        db.scalars(
            select(StoredFile)
            .where(StoredFile.user_id == uid)
            .order_by(StoredFile.created_at.desc(), StoredFile.id.desc())
            .limit(5)
        ).all()
    )
    for record in recent_files:
        activities.append(
            ActivityItem(
                id=f"file-{record.id}",
                kind="file",
                title=record.original_filename,
                detail=f"Uploaded to Secure Storage ({record.file_format.upper()}, encrypted)",
                timestamp=record.created_at,
                status="stored",
                link="/storage",
            )
        )

    activities.sort(key=lambda item: item.timestamp, reverse=True)

    return DashboardSummaryOut(
        user=serialize_user(db, current_user),
        stats=stats,
        recent_activity=activities[:10],
        recent_documents=[conversion_service.conversion_to_out(c) for c in recent_conversions[:6]],
    )
