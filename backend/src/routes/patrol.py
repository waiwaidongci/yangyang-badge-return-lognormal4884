from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role, TaskState
from src.errors import Problem
from src.schemas.patrol import LeaveInput, LeaveRecordItem, LeaveResult, TaskItem
from src.security import current_user, require
from src.services import patrol


router = APIRouter(tags=["Patrol sightings and desk reviews"])


@router.post("/leave-records", response_model=LeaveResult, status_code=201)
def record_leave(
    data: LeaveInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"leave:{user['id']}", 30):
        raise Problem(429, "leave_limited", "Leave record quota reached.")
    record, session, completed = patrol.record_leave(data, user["id"], key)
    return {"record": record, "session": session, "completed_review_tasks": completed}


@router.get("/leave-records", response_model=list[LeaveRecordItem])
def list_leave_records(
    session_id: Annotated[str | None, Query(min_length=1, max_length=48)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return patrol.list_leave_records(session_id, limit, offset)


@router.post("/runs/{run_id}/review-tasks", status_code=201)
def materialize_tasks(
    run_id: UUID,
    capacity: Annotated[int, Query(ge=0, le=500)],
    user=Depends(require(Role.REVIEWER)),
):
    return patrol.materialize(run_id, capacity, user["id"])


@router.get("/review-tasks", response_model=list[TaskItem])
def list_tasks(
    run_id: UUID | None = None,
    state: TaskState | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return patrol.list_tasks(run_id, state.value if state else None, limit, offset)


@router.get("/review-tasks/{task_id}", response_model=TaskItem)
def task_detail(task_id: UUID, _user=Depends(current_user)):
    return patrol.detail(task_id)


@router.post("/review-tasks/{task_id}/open", response_model=TaskItem)
def open_task(task_id: UUID, user=Depends(require(Role.REVIEWER))):
    return patrol.open_task(task_id, user["id"])
