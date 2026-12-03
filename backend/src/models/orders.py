"""Insert orders and the appointments they create."""
from uuid import uuid4

from psycopg.types.json import Jsonb


ORDER_FIELDS = """id, dataset_id, session_id, staff_id, release_id, elapsed_seconds,
    appointment_in_seconds, accept_probability, threshold, accepted, basis, created_at"""


def insert_order(conn, data, release_id, probability, threshold, accepted, basis, actor_id, key):
    return conn.execute(
        f"""INSERT INTO insert_orders(id, dataset_id, session_id, staff_id, release_id,
            elapsed_seconds, appointment_in_seconds, accept_probability, threshold, accepted,
            basis, request_key, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (created_by, request_key) DO NOTHING RETURNING {ORDER_FIELDS}""",
        (
            uuid4(), data.dataset_id, data.session_id, data.staff_id, release_id,
            data.elapsed_seconds, data.appointment_in_seconds, probability, threshold, accepted,
            Jsonb(basis), key, actor_id,
        ),
    ).fetchone()


def order_by_key(conn, actor_id, key):
    return conn.execute(
        f"SELECT {ORDER_FIELDS} FROM insert_orders WHERE created_by=%s AND request_key=%s",
        (actor_id, key),
    ).fetchone()


def order_by_id(conn, order_id):
    return conn.execute(f"SELECT {ORDER_FIELDS} FROM insert_orders WHERE id=%s", (order_id,)).fetchone()


def list_orders(conn, session_id, limit, offset):
    condition = " WHERE session_id=%s" if session_id else ""
    args = (session_id, limit, offset) if session_id else (limit, offset)
    return conn.execute(
        f"SELECT {ORDER_FIELDS} FROM insert_orders{condition} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        args,
    ).fetchall()


def insert_appointment(conn, order_id, dataset_id, session_id, owner_staff_id, horizon_seconds):
    return conn.execute(
        """INSERT INTO appointments(id, order_id, dataset_id, session_id, owner_staff_id, due_at)
        VALUES (%s,%s,%s,%s,%s, now() + make_interval(secs => %s))
        RETURNING id, order_id, dataset_id, session_id, owner_staff_id, assignee_staff_id,
            due_at, state, decided_at, decision, created_at""",
        (uuid4(), order_id, dataset_id, session_id, owner_staff_id, horizon_seconds),
    ).fetchone()


def appointment_for_order(conn, order_id):
    return conn.execute(
        """SELECT id, order_id, dataset_id, session_id, owner_staff_id, assignee_staff_id,
            due_at, state, decided_at, decision, created_at
        FROM appointments WHERE order_id=%s""",
        (order_id,),
    ).fetchone()


def list_appointments(conn, state, limit, offset):
    condition = " WHERE state=%s" if state else ""
    args = (state, limit, offset) if state else (limit, offset)
    return conn.execute(
        f"""SELECT id, order_id, dataset_id, session_id, owner_staff_id, assignee_staff_id,
            due_at, state, decided_at, decision, created_at
        FROM appointments{condition} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
        args,
    ).fetchall()


def due_appointments(conn, limit):
    return conn.execute(
        "SELECT id FROM appointments WHERE state='scheduled' AND due_at <= now() ORDER BY due_at, id LIMIT %s",
        (limit,),
    ).fetchall()


def lock_appointment(conn, appointment_id):
    return conn.execute("SELECT * FROM appointments WHERE id=%s FOR UPDATE", (appointment_id,)).fetchone()


def decide_appointment(conn, appointment_id, state, assignee_staff_id, decision):
    """Record the due-time decision exactly once; retries see a decided row and skip it."""
    return conn.execute(
        """UPDATE appointments SET state=%s, assignee_staff_id=%s, decided_at=now(), decision=%s
        WHERE id=%s AND state='scheduled' RETURNING id""",
        (state, assignee_staff_id, Jsonb(decision), appointment_id),
    ).fetchone()
