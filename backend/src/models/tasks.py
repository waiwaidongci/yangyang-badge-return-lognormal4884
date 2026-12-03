"""Desk review tasks: once opened they follow the session until the guest leaves."""
from uuid import uuid4


TASK_FIELDS = """id, run_id, dataset_id, session_id, desk, return_wave, walkthrough,
    flagged_sessions, state, opened_by, opened_at, completed_at, final_dwell_seconds, created_at"""


def materialize(conn, run_id, dataset_id, items):
    created = 0
    for item in items:
        row = conn.execute(
            """INSERT INTO review_tasks(id, run_id, dataset_id, session_id, desk, return_wave,
                walkthrough, flagged_sessions)
            SELECT %s,%s,%s,%s,%s,%s,%s,%s
            WHERE EXISTS (SELECT 1 FROM sessions WHERE dataset_id=%s AND session_id=%s)
            ON CONFLICT (run_id, session_id) DO NOTHING RETURNING id""",
            (
                uuid4(), run_id, dataset_id, item["id"], item["desk"], item["return_wave"],
                item["walkthrough"], item["flagged_sessions"], dataset_id, item["id"],
            ),
        ).fetchone()
        created += row is not None
    return created


def lock_task(conn, task_id):
    return conn.execute(f"SELECT {TASK_FIELDS} FROM review_tasks WHERE id=%s FOR UPDATE", (task_id,)).fetchone()


def open_task(conn, task_id, actor_id, state, final_dwell):
    completed_at = "now()" if state == "completed" else "NULL"
    return conn.execute(
        f"""UPDATE review_tasks SET state=%s, opened_by=%s, opened_at=now(),
            completed_at={completed_at}, final_dwell_seconds=%s
        WHERE id=%s AND state='pending' RETURNING {TASK_FIELDS}""",
        (state, actor_id, final_dwell, task_id),
    ).fetchone()


def complete_watching(conn, dataset_id, session_id, departed_seconds):
    return conn.execute(
        f"""UPDATE review_tasks SET state='completed', completed_at=now(), final_dwell_seconds=%s
        WHERE dataset_id=%s AND session_id=%s AND state='watching' RETURNING {TASK_FIELDS}""",
        (departed_seconds, dataset_id, session_id),
    ).fetchall()


def complete_due_sessions(conn):
    """Backstop: finish watching tasks whose leave record is already on file."""
    return conn.execute(
        """UPDATE review_tasks t SET state='completed', completed_at=now(), final_dwell_seconds=s.departed_seconds
        FROM sessions s
        WHERE t.dataset_id=s.dataset_id AND t.session_id=s.session_id
        AND t.state='watching' AND s.departed_seconds IS NOT NULL
        RETURNING t.id"""
    ).fetchall()


def list_tasks(conn, run_id, state, limit, offset):
    conditions, args = [], []
    if run_id is not None:
        conditions.append("run_id=%s")
        args.append(run_id)
    if state is not None:
        conditions.append("state=%s")
        args.append(state)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return conn.execute(
        f"SELECT {TASK_FIELDS} FROM review_tasks{where} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (*args, limit, offset),
    ).fetchall()


def task_by_id(conn, task_id):
    return conn.execute(f"SELECT {TASK_FIELDS} FROM review_tasks WHERE id=%s", (task_id,)).fetchone()
