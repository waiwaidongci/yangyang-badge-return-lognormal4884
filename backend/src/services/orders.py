"""插单与预约：按已等时长估余时，九成把握才接；到点未离台则改派或记失约。"""
import logging

from src.database import pool
from src.domain import estimate
from src.errors import Problem
from src.models import audit, orders, sessions, staff


logger = logging.getLogger(__name__)


def latest_release(conn):
    return conn.execute(
        """SELECT r.id, r.report FROM runs r JOIN reviews rv ON rv.run_id = r.id
        WHERE rv.verdict='approve' AND r.state='succeeded'
        ORDER BY rv.created_at DESC, r.id DESC LIMIT 1"""
    ).fetchone()


def _same_request(existing, data):
    return (
        str(existing["dataset_id"]) == str(data.dataset_id)
        and existing["session_id"] == data.session_id
        and str(existing["staff_id"]) == str(data.staff_id)
        and existing["elapsed_seconds"] == data.elapsed_seconds
        and existing["appointment_in_seconds"] == data.appointment_in_seconds
    )


def place(data, actor_id, key):
    with pool.connection() as conn:
        if key is not None:
            existing = orders.order_by_key(conn, actor_id, key)
            if existing is not None:
                if not _same_request(existing, data):
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this order.")
                return existing, orders.appointment_for_order(conn, existing["id"]), False
        session = sessions.retrieve(conn, data.dataset_id, data.session_id)
        if session is None:
            raise Problem(404, "session_missing", "Patrol sighting was not found in that batch.")
        if staff.retrieve(conn, data.staff_id) is None:
            raise Problem(404, "staff_missing", "Team member was not found.")
        if data.elapsed_seconds < session["elapsed_seconds"]:
            raise Problem(422, "elapsed_before_sighting", "Elapsed time cannot precede the patrol sighting.")
        departed = session["departed_seconds"]
        if departed is not None and data.elapsed_seconds > departed:
            raise Problem(422, "elapsed_after_departure", "The recorded departure predates this elapsed time.")
        release = latest_release(conn)
        if release is None:
            raise Problem(409, "model_not_ready", "Insert orders require an approved release.")
        components = estimate.components_from_diagnostics(release["report"]["diagnostics"])
        if departed is not None:
            # 离台记录已在册：余时确定，直接对照。
            probability = 1.0 if departed - data.elapsed_seconds <= data.appointment_in_seconds else 0.0
            decided_from = "departed_record"
        else:
            probability = estimate.departure_probability(
                components, data.elapsed_seconds, data.appointment_in_seconds,
            )
            decided_from = "mixture_model"
        accepted = probability >= estimate.ACCEPT_THRESHOLD
        basis = estimate.acceptance_basis(
            release["id"], components, data.elapsed_seconds, data.appointment_in_seconds,
            probability, decided_from,
        )
        order = orders.insert_order(
            conn, data, release["id"], probability, estimate.ACCEPT_THRESHOLD, accepted, basis, actor_id, key,
        )
        if order is None:
            # A concurrent retry with the same key committed first; read it back.
            order = orders.order_by_key(conn, actor_id, key)
            return order, orders.appointment_for_order(conn, order["id"]), False
        appointment = None
        if accepted:
            appointment = orders.insert_appointment(
                conn, order["id"], data.dataset_id, data.session_id, data.staff_id,
                data.appointment_in_seconds,
            )
        audit.record(conn, actor_id, "order.placed", order["id"], {
            "session_id": data.session_id, "accepted": accepted, "probability": probability,
        })
        return order, appointment, True


def detail(order_id):
    with pool.connection() as conn:
        order = orders.order_by_id(conn, order_id)
        if order is None:
            raise Problem(404, "order_missing", "Insert order was not found.")
        return order, orders.appointment_for_order(conn, order["id"])


def list_orders(session_id, limit, offset):
    with pool.connection() as conn:
        return orders.list_orders(conn, session_id, limit, offset)


def list_appointments(state, limit, offset):
    with pool.connection() as conn:
        return orders.list_appointments(conn, state, limit, offset)


def roster():
    with pool.connection() as conn:
        return staff.roster(conn)


def decide_due(limit=25):
    """到点判定：以来宾当时的离台记录为准；已改派的不再翻动，重试不重复派人。"""
    with pool.connection() as conn:
        due = orders.due_appointments(conn, limit)
    decided = 0
    for row in due:
        decided += _decide_one(row["id"])
    return decided


def _decide_one(appointment_id):
    with pool.connection() as conn:
        appointment = orders.lock_appointment(conn, appointment_id)
        if appointment is None or appointment["state"] != "scheduled":
            return 0
        order = orders.order_by_id(conn, appointment["order_id"])
        session = sessions.retrieve(conn, appointment["dataset_id"], appointment["session_id"])
        departed = session["departed_seconds"] if session else None
        record = {
            "departed_seconds": departed,
            "departed_source": session["departed_source"] if session else None,
        }
        left_in_time = (
            departed is not None
            and departed - order["elapsed_seconds"] <= order["appointment_in_seconds"]
        )
        if left_in_time:
            state, assignee, action = "kept", None, "appointment.kept"
        else:
            colleague = staff.idle_colleague(conn, appointment["owner_staff_id"])
            if colleague is not None:
                state, assignee, action = "reassigned", colleague["id"], "appointment.reassigned"
                record["assignee_name"] = colleague["name"]
            else:
                state, assignee, action = "missed", None, "appointment.missed"
        saved = orders.decide_appointment(conn, appointment_id, state, assignee, record)
        if saved:
            audit.record(conn, None, action, appointment_id, record)
        return int(saved is not None)
