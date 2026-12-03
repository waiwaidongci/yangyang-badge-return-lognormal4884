from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import AppointmentState


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    dataset_id: UUID
    session_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    staff_id: UUID
    elapsed_seconds: float = Field(ge=1, le=3600)
    appointment_in_seconds: float = Field(gt=0, le=86400)


class OrderItem(BaseModel):
    id: UUID
    dataset_id: UUID
    session_id: str
    staff_id: UUID
    release_id: UUID
    elapsed_seconds: float
    appointment_in_seconds: float
    accept_probability: float
    threshold: float
    accepted: bool
    basis: dict[str, Any]
    created_at: datetime


class AppointmentItem(BaseModel):
    id: UUID
    order_id: UUID
    dataset_id: UUID
    session_id: str
    owner_staff_id: UUID
    assignee_staff_id: UUID | None
    due_at: datetime
    state: AppointmentState
    decided_at: datetime | None
    decision: dict[str, Any] | None
    created_at: datetime


class OrderDetail(OrderItem):
    appointment: AppointmentItem | None


class StaffItem(BaseModel):
    id: UUID
    name: str
    idle: bool
