from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import TaskState


class LeaveInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    dataset_id: UUID
    session_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    departed_seconds: float = Field(ge=1, le=3600)


class LeaveRecordItem(BaseModel):
    id: UUID
    dataset_id: UUID
    session_id: str
    departed_seconds: float
    received_at: datetime


class SessionItem(BaseModel):
    dataset_id: UUID
    session_id: str
    desk: str
    return_wave: str
    items_returned: int
    elapsed_seconds: float
    departed_seconds: float | None
    departed_source: str | None
    updated_at: datetime


class LeaveResult(BaseModel):
    record: LeaveRecordItem
    session: SessionItem
    completed_review_tasks: list["TaskItem"]


class TaskItem(BaseModel):
    id: UUID
    run_id: UUID
    dataset_id: UUID
    session_id: str
    desk: str
    return_wave: str
    walkthrough: str
    flagged_sessions: int
    state: TaskState
    opened_by: UUID | None
    opened_at: datetime | None
    completed_at: datetime | None
    final_dwell_seconds: float | None
    created_at: datetime


LeaveResult.model_rebuild()
