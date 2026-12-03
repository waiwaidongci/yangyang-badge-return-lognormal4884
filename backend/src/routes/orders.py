from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import AppointmentState, Role
from src.errors import Problem
from src.schemas.orders import AppointmentItem, OrderDetail, OrderInput, OrderItem, StaffItem
from src.security import current_user, require
from src.services import orders


router = APIRouter(tags=["Insert orders and appointments"])


@router.post("/insert-orders", response_model=OrderDetail, status_code=201)
def place_order(
    data: OrderInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"order:{user['id']}", 30):
        raise Problem(429, "order_limited", "Insert order quota reached.")
    order, appointment, _created = orders.place(data, user["id"], key)
    return {**order, "appointment": appointment}


@router.get("/insert-orders", response_model=list[OrderItem])
def list_orders(
    session_id: Annotated[str | None, Query(min_length=1, max_length=48)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return orders.list_orders(session_id, limit, offset)


@router.get("/insert-orders/{order_id}", response_model=OrderDetail)
def order_detail(order_id: UUID, _user=Depends(current_user)):
    order, appointment = orders.detail(order_id)
    return {**order, "appointment": appointment}


@router.get("/appointments", response_model=list[AppointmentItem])
def list_appointments(
    state: AppointmentState | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return orders.list_appointments(state.value if state else None, limit, offset)


@router.get("/staff", response_model=list[StaffItem])
def team(_user=Depends(current_user)):
    return orders.roster()
