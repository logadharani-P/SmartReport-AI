from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.auth import UserOut
from app.schemas.converter import ConversionOut


class DashboardStats(BaseModel):
    documents_converted: int
    conversions_failed: int
    checklists: int
    tasks_pending: int
    tasks_completed: int
    stored_files: int
    storage_bytes: int


class ActivityItem(BaseModel):
    id: str
    kind: Literal["conversion", "checklist", "file"]
    title: str
    detail: str
    timestamp: datetime
    status: str | None = None
    link: str | None = None


class DashboardSummaryOut(BaseModel):
    user: UserOut
    stats: DashboardStats
    recent_activity: list[ActivityItem]
    recent_documents: list[ConversionOut]
