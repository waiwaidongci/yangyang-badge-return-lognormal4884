"""离台补录与工位复看：补录补正时长，复看员开看后跟到离台。"""
from uuid import uuid4

from src.database import pool
from src.domain import handoff
from src.errors import Problem
from src.models import audit, sessions, tasks
from src.services import publication


def record_leave(data, actor_id, key):
    with pool.connection() as conn:
        if key is not None:
            existing = conn.execute(
                "SELECT * FROM leave_records WHERE created_by=%s AND request_key=%s",
                (actor_id, key),
            ).fetchone()
            if existing is not None:
                if (str(existing["dataset_id"]) != str(data.dataset_id)
                        or existing["session_id"] != data.session_id
                        or existing["departed_seconds"] != data.departed_seconds):
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this record.")
                session = sessions.retrieve(conn, data.dataset_id, data.session_id)
                return existing, session, []
        session = sessions.retrieve(conn, data.dataset_id, data.session_id)
        if session is None:
            raise Problem(404, "session_missing", "Patrol sighting was not found in that batch.")
        if data.departed_seconds < session["elapsed_seconds"]:
            raise Problem(422, "departure_before_elapsed", "Departure cannot precede the sighted elapsed time.")
        record = conn.execute(
            """INSERT INTO leave_records(id, dataset_id, session_id, departed_seconds, request_key, created_by)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (dataset_id, session_id)
            DO UPDATE SET departed_seconds=EXCLUDED.departed_seconds, received_at=now()
            RETURNING *""",
            (uuid4(), data.dataset_id, data.session_id, data.departed_seconds, key, actor_id),
        ).fetchone()
        # 晚到的离台记录补正时长；已改派的预约保持原状。
        session = sessions.correct_departure(conn, data.dataset_id, data.session_id, data.departed_seconds)
        completed = tasks.complete_watching(conn, data.dataset_id, data.session_id, data.departed_seconds)
        audit.record(conn, actor_id, "leave.recorded", record["id"], {
            "session_id": data.session_id, "departed_seconds": data.departed_seconds,
            "completed_review_tasks": len(completed),
        })
        return record, session, completed


def list_leave_records(session_id, limit, offset):
    condition = " WHERE session_id=%s" if session_id else ""
    args = (session_id, limit, offset) if session_id else (limit, offset)
    with pool.connection() as conn:
        return conn.execute(
            f"""SELECT id, dataset_id, session_id, departed_seconds, received_at
            FROM leave_records{condition} ORDER BY received_at DESC, id DESC LIMIT %s OFFSET %s""",
            args,
        ).fetchall()


def materialize(run_id, capacity, actor_id):
    released = publication.publication(run_id)
    plan = handoff.plan(released["artifact"]["records"], capacity)
    with pool.connection() as conn:
        created = tasks.materialize(conn, run_id, released["dataset_id"], plan["items"])
        if created:
            audit.record(conn, actor_id, "review_tasks.materialized", run_id, {"created": created})
        entries = tasks.list_tasks(conn, run_id, None, 500, 0)
    return {**plan, "capacity": capacity, "release_id": released["release_id"],
            "dataset_sha256": released["dataset_sha256"], "tasks_created": created, "tasks": entries}


def open_task(task_id, actor_id):
    with pool.connection() as conn:
        task = tasks.lock_task(conn, task_id)
        if task is None:
            raise Problem(404, "review_task_missing", "Review task was not found.")
        if task["state"] != "pending":
            return task
        session = sessions.retrieve(conn, task["dataset_id"], task["session_id"])
        departed = session["departed_seconds"] if session else None
        # 开看后跟到离台：离台记录已在册的直接结案，否则转入跟随。
        state = "completed" if departed is not None else "watching"
        opened = tasks.open_task(conn, task_id, actor_id, state, departed)
        audit.record(conn, actor_id, "review_task.opened", task_id, {"state": state})
        return opened


def list_tasks(run_id, state, limit, offset):
    with pool.connection() as conn:
        return tasks.list_tasks(conn, run_id, state, limit, offset)


def detail(task_id):
    with pool.connection() as conn:
        task = tasks.task_by_id(conn, task_id)
    if task is None:
        raise Problem(404, "review_task_missing", "Review task was not found.")
    return task


def complete_due_sessions():
    with pool.connection() as conn:
        return len(tasks.complete_due_sessions(conn))
