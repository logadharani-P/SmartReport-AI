"""Smart Checklist Manager endpoints (checklists + tasks, strictly per-user)."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.checklist import Checklist, ChecklistTask
from app.models.user import User
from app.schemas.checklist import (
    ChecklistCreate,
    ChecklistDetailOut,
    ChecklistListOut,
    ChecklistSummaryOut,
    ChecklistUpdate,
    TaskCreate,
    TaskOut,
    TaskUpdate,
    checklist_progress,
)

router = APIRouter(tags=["checklists"])


def _owned_checklist(db: Session, user_id: int, checklist_id: int) -> Checklist:
    checklist = db.scalar(
        select(Checklist)
        .options(selectinload(Checklist.tasks))
        .where(Checklist.id == checklist_id, Checklist.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if checklist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checklist not found.")
    return checklist


def _owned_task(db: Session, user_id: int, task_id: int) -> tuple[ChecklistTask, Checklist]:
    row = db.execute(
        select(ChecklistTask, Checklist)
        .join(Checklist, Checklist.id == ChecklistTask.checklist_id)
        .where(ChecklistTask.id == task_id, Checklist.user_id == user_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return row[0], row[1]


def _summary(checklist: Checklist, task_count: int | None = None, completed_count: int | None = None) -> ChecklistSummaryOut:
    if task_count is None:
        tasks = list(checklist.tasks)
        task_count = len(tasks)
        completed_count = sum(1 for task in tasks if task.is_completed)
    return ChecklistSummaryOut(
        id=checklist.id,
        title=checklist.title,
        description=checklist.description,
        task_count=task_count,
        completed_count=completed_count or 0,
        progress=checklist_progress(task_count, completed_count or 0),
        created_at=checklist.created_at,
        updated_at=checklist.updated_at,
    )


def _detail(checklist: Checklist) -> ChecklistDetailOut:
    tasks = sorted(checklist.tasks, key=lambda t: (t.created_at, t.id))
    completed = sum(1 for task in tasks if task.is_completed)
    return ChecklistDetailOut(
        id=checklist.id,
        title=checklist.title,
        description=checklist.description,
        task_count=len(tasks),
        completed_count=completed,
        progress=checklist_progress(len(tasks), completed),
        created_at=checklist.created_at,
        updated_at=checklist.updated_at,
        tasks=[TaskOut.model_validate(task) for task in tasks],
    )


def _touch(checklist: Checklist) -> None:
    checklist.updated_at = datetime.now(timezone.utc)


@router.get("/checklists", response_model=ChecklistListOut)
def list_checklists(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistListOut:
    rows = db.execute(
        select(
            Checklist,
            func.count(ChecklistTask.id).label("task_count"),
            func.count(ChecklistTask.id).filter(ChecklistTask.is_completed.is_(True)).label("completed_count"),
        )
        .outerjoin(ChecklistTask, ChecklistTask.checklist_id == Checklist.id)
        .where(Checklist.user_id == current_user.id)
        .group_by(Checklist.id)
        .order_by(Checklist.updated_at.desc(), Checklist.id.desc())
    ).all()
    items = [_summary(row[0], int(row[1] or 0), int(row[2] or 0)) for row in rows]
    return ChecklistListOut(items=items, total=len(items))


@router.post("/checklists", response_model=ChecklistDetailOut, status_code=status.HTTP_201_CREATED)
def create_checklist(
    payload: ChecklistCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistDetailOut:
    checklist = Checklist(
        user_id=current_user.id,
        title=payload.title,
        description=payload.description,
    )
    db.add(checklist)
    db.commit()
    db.refresh(checklist)
    checklist = _owned_checklist(db, current_user.id, checklist.id)
    return _detail(checklist)


@router.get("/checklists/{checklist_id}", response_model=ChecklistDetailOut)
def get_checklist(
    checklist_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistDetailOut:
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    return _detail(checklist)


@router.put("/checklists/{checklist_id}", response_model=ChecklistDetailOut)
def update_checklist(
    checklist_id: int,
    payload: ChecklistUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistDetailOut:
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    fields = payload.model_fields_set
    if "title" in fields:
        if payload.title is None:
            raise HTTPException(status_code=422, detail="Checklist title cannot be empty.")
        checklist.title = payload.title
    if "description" in fields:
        checklist.description = payload.description
    _touch(checklist)
    db.commit()
    db.refresh(checklist)
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    return _detail(checklist)


@router.delete("/checklists/{checklist_id}", status_code=status.HTTP_200_OK)
def delete_checklist(
    checklist_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    db.delete(checklist)
    db.commit()
    return {"detail": "Checklist deleted."}


@router.post(
    "/checklists/{checklist_id}/tasks",
    response_model=ChecklistDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def create_task(
    checklist_id: int,
    payload: TaskCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistDetailOut:
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    if len(checklist.tasks) >= 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This checklist already has the maximum of 500 tasks.",
        )
    task = ChecklistTask(checklist_id=checklist.id, title=payload.title, description=payload.description)
    db.add(task)
    _touch(checklist)
    db.commit()
    db.refresh(task)
    checklist = _owned_checklist(db, current_user.id, checklist_id)
    return _detail(checklist)


@router.put("/tasks/{task_id}", response_model=ChecklistDetailOut)
@router.patch("/tasks/{task_id}", response_model=ChecklistDetailOut)
def update_task(
    task_id: int,
    payload: TaskUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChecklistDetailOut:
    task, checklist = _owned_task(db, current_user.id, task_id)
    fields = payload.model_fields_set
    if "title" in fields:
        if payload.title is None:
            raise HTTPException(status_code=422, detail="Task title cannot be empty.")
        task.title = payload.title
    if "description" in fields:
        task.description = payload.description
    if "is_completed" in fields and payload.is_completed is not None:
        task.is_completed = bool(payload.is_completed)
    task.updated_at = datetime.now(timezone.utc)
    _touch(checklist)
    db.commit()
    checklist = _owned_checklist(db, current_user.id, checklist.id)
    return _detail(checklist)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_200_OK)
def delete_task(
    task_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    task, checklist = _owned_task(db, current_user.id, task_id)
    db.delete(task)
    _touch(checklist)
    db.commit()
    return {"detail": "Task deleted."}
