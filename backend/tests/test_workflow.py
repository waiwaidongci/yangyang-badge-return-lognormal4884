"""End-to-end patrol workflow: fit, review, follow, insert orders, reassignment sweep."""
import threading
from uuid import UUID

from src.database import pool
from src.schemas.patrol import LeaveInput
from src.services import orders as order_services
from src.services import patrol as patrol_services


def _place_order(workspace, dataset_id, session, staff_id, elapsed, horizon, key):
    return workspace.client.post(
        "/api/insert-orders",
        json={
            "dataset_id": dataset_id, "session_id": session, "staff_id": staff_id,
            "elapsed_seconds": elapsed, "appointment_in_seconds": horizon,
        },
        headers={**workspace.login("analyst"), "Idempotency-Key": key},
    )


def _force_due(appointment_id):
    with pool.connection() as conn:
        conn.execute(
            "UPDATE appointments SET due_at = now() - interval '1 second' WHERE id=%s",
            (appointment_id,),
        )


def _appointment(workspace, appointment_id):
    entries = workspace.client.get("/api/appointments", headers=workspace.login("reader")).json()
    return next(entry for entry in entries if entry["id"] == appointment_id)


def test_review_tasks_follow_until_departure(workspace):
    dataset_id, run_id, _report = workspace.approved_release()

    release = workspace.client.get(f"/api/runs/{run_id}/release", headers=workspace.login("reader"))
    assert release.status_code == 200 and release.json()["dataset_sha256"]
    download = workspace.client.get(f"/api/runs/{run_id}/release.csv", headers=workspace.login("reader"))
    assert download.status_code == 200 and "slow_component_share" in download.text
    allocation = workspace.client.get(
        f"/api/runs/{run_id}/release/badge-desk-observations?capacity=5",
        headers=workspace.login("reader"),
    )
    assert allocation.status_code == 200 and allocation.json()["items"]

    plan = workspace.client.post(
        f"/api/runs/{run_id}/review-tasks?capacity=5", headers=workspace.login("reviewer"),
    )
    assert plan.status_code == 201, plan.text
    assert plan.json()["tasks_created"] > 0
    again = workspace.client.post(
        f"/api/runs/{run_id}/review-tasks?capacity=5", headers=workspace.login("reviewer"),
    )
    assert again.json()["tasks_created"] == 0, "materializing twice must not duplicate tasks"
    empty = workspace.client.post(
        f"/api/runs/{run_id}/review-tasks?capacity=0", headers=workspace.login("reviewer"),
    )
    assert empty.json()["tasks_created"] == 0

    denied = workspace.client.post(
        f"/api/runs/{run_id}/review-tasks?capacity=5", headers=workspace.login("reader"),
    )
    assert denied.status_code == 403

    with pool.connection() as conn:
        row = conn.execute(
            """SELECT t.id, t.session_id, s.elapsed_seconds, s.departed_seconds
            FROM review_tasks t JOIN sessions s
              ON s.dataset_id=t.dataset_id AND s.session_id=t.session_id
            WHERE t.run_id=%s AND s.departed_seconds IS NULL LIMIT 1""",
            (run_id,),
        ).fetchone()
    assert row is not None, "expected at least one task on a censored session"

    opened = workspace.client.post(f"/api/review-tasks/{row['id']}/open", headers=workspace.login("reviewer"))
    assert opened.status_code == 200, opened.text
    assert opened.json()["state"] == "watching", "开看后未见离台，转入跟随"

    departed = row["elapsed_seconds"] + 30.0
    leave = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": row["session_id"], "departed_seconds": departed},
        headers=workspace.login("analyst"),
    )
    assert leave.status_code == 201, leave.text
    assert any(task["id"] == str(row["id"]) for task in leave.json()["completed_review_tasks"])

    final = workspace.client.get(f"/api/review-tasks/{row['id']}", headers=workspace.login("reader"))
    assert final.json()["state"] == "completed", "开看后跟到离台才结案"
    assert final.json()["final_dwell_seconds"] == departed

    reopened = workspace.client.post(f"/api/review-tasks/{row['id']}/open", headers=workspace.login("reviewer"))
    assert reopened.json()["state"] == "completed", "reopening a finished task is a no-op"


def test_leave_record_validation_and_correction(workspace):
    dataset_id, _run_id, _report = workspace.approved_release()
    session = workspace.censored_session(dataset_id)
    analyst = workspace.login("analyst")

    missing = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": "dq-return-999", "departed_seconds": 100},
        headers=analyst,
    )
    assert missing.status_code == 404

    early = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session["session_id"],
              "departed_seconds": session["elapsed_seconds"] - 1},
        headers=analyst,
    )
    assert early.status_code == 422

    departed = session["elapsed_seconds"] + 12.0
    first = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session["session_id"], "departed_seconds": departed},
        headers={**analyst, "Idempotency-Key": "leave-1"},
    )
    assert first.status_code == 201, first.text
    assert first.json()["session"]["departed_source"] == "backfill"

    replay = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session["session_id"], "departed_seconds": departed},
        headers={**analyst, "Idempotency-Key": "leave-1"},
    )
    assert replay.json()["record"]["id"] == first.json()["record"]["id"]

    conflict = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session["session_id"], "departed_seconds": departed + 1},
        headers={**analyst, "Idempotency-Key": "leave-1"},
    )
    assert conflict.status_code == 409

    corrected = workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session["session_id"], "departed_seconds": departed + 5},
        headers=analyst,
    )
    assert corrected.status_code == 201
    assert corrected.json()["session"]["departed_seconds"] == departed + 5, "晚到的离台记录补正时长"


def test_insert_orders_and_appointment_sweep(workspace):
    dataset_id, run_id, _report = workspace.approved_release()
    roster = {member["name"]: member for member in workspace.staff()}
    assert len(roster) == 4 and all(member["idle"] for member in roster.values())
    used = set()

    def next_session():
        session = workspace.censored_session(dataset_id, used)
        used.add(session["session_id"])
        return session

    # A：到来宾按时离台，预约由原同事履约。
    session_a = next_session()
    elapsed_a = session_a["elapsed_seconds"] + 5
    order_a = _place_order(workspace, dataset_id, session_a["session_id"],
                           roster["attendant-01"]["id"], elapsed_a, 600, "order-a")
    assert order_a.status_code == 201, order_a.text
    assert order_a.json()["accepted"] and order_a.json()["accept_probability"] >= 0.9
    appointment_a = order_a.json()["appointment"]["id"]

    # 原单可回读接单依据。
    readback = workspace.client.get(
        f"/api/insert-orders/{order_a.json()['id']}", headers=workspace.login("reader"),
    ).json()
    assert readback["basis"]["threshold"] == 0.9
    assert readback["basis"]["release_id"] == run_id
    assert readback["basis"]["components"] and readback["basis"]["decided_from"] == "mixture_model"

    # 重试不重复派人：同键重放返回原单，不新增预约。
    replay = _place_order(workspace, dataset_id, session_a["session_id"],
                          roster["attendant-01"]["id"], elapsed_a, 600, "order-a")
    assert replay.json()["id"] == order_a.json()["id"]
    assert len(workspace.client.get("/api/appointments", headers=workspace.login("reader")).json()) == 1
    conflict = _place_order(workspace, dataset_id, session_a["session_id"],
                            roster["attendant-01"]["id"], elapsed_a + 1, 600, "order-a")
    assert conflict.status_code == 409

    # 把握不足九成：不接。
    session_r = next_session()
    rejected = _place_order(workspace, dataset_id, session_r["session_id"],
                            roster["attendant-02"]["id"], session_r["elapsed_seconds"] + 5, 1, "order-r")
    assert rejected.status_code == 201
    assert not rejected.json()["accepted"] and rejected.json()["appointment"] is None

    # 来宾按时离台 → kept。
    workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session_a["session_id"],
              "departed_seconds": elapsed_a + 100},
        headers=workspace.login("analyst"),
    )
    _force_due(appointment_a)
    workspace.sweep()
    kept = _appointment(workspace, appointment_a)
    assert kept["state"] == "kept"
    assert kept["decision"]["departed_seconds"] == elapsed_a + 100

    # B/C/D：到点未离台 → 改派空闲同事；无人可接 → 失约。逐单到点判定。
    def place(owner, key):
        session = next_session()
        response = _place_order(workspace, dataset_id, session["session_id"],
                                roster[owner]["id"], session["elapsed_seconds"] + 5, 600, key)
        assert response.json()["accepted"], response.json()
        return response.json()["appointment"]["id"], session

    appointment_b, session_b = place("attendant-02", "order-b")
    _force_due(appointment_b)
    workspace.sweep()
    reassigned_b = _appointment(workspace, appointment_b)
    assert reassigned_b["state"] == "reassigned"
    assert reassigned_b["assignee_staff_id"] == roster["attendant-01"]["id"]
    assert reassigned_b["decision"]["departed_seconds"] is None, "按改派时的记录判"

    appointment_c, _session_c = place("attendant-03", "order-c")
    _force_due(appointment_c)
    workspace.sweep()
    reassigned_c = _appointment(workspace, appointment_c)
    assert reassigned_c["state"] == "reassigned"
    assert reassigned_c["assignee_staff_id"] == roster["attendant-04"]["id"]

    appointment_d, _session_d = place("attendant-01", "order-d")
    _force_due(appointment_d)
    workspace.sweep()
    missed = _appointment(workspace, appointment_d)
    assert missed["state"] == "missed" and missed["assignee_staff_id"] is None

    # 晚到的离台记录补正时长，已改派的照旧。
    workspace.client.post(
        "/api/leave-records",
        json={"dataset_id": dataset_id, "session_id": session_b["session_id"],
              "departed_seconds": session_b["elapsed_seconds"] + 60},
        headers=workspace.login("analyst"),
    )
    workspace.sweep()
    still_b = _appointment(workspace, appointment_b)
    assert still_b["state"] == "reassigned"
    assert still_b["assignee_staff_id"] == roster["attendant-01"]["id"]
    roster_now = {member["name"]: member for member in workspace.staff()}
    assert roster_now["attendant-02"]["idle"], "来宾离台后原同事重新空闲"

    # 重试不重复派人：再次巡扫不改变既有决定。
    workspace.sweep()
    states = {entry["id"]: entry["state"] for entry in
              workspace.client.get("/api/appointments", headers=workspace.login("reader")).json()}
    assert states[appointment_a] == "kept"
    assert states[appointment_b] == "reassigned"
    assert states[appointment_c] == "reassigned"
    assert states[appointment_d] == "missed"


def test_backfill_and_reassignment_race(workspace):
    """补录和改派并发：按改派时的记录判，两种一致结局都合法，但不得自相矛盾。"""
    dataset_id, _run_id, _report = workspace.approved_release()
    roster = {member["name"]: member for member in workspace.staff()}
    with pool.connection() as conn:
        actor = conn.execute("SELECT id FROM users WHERE username='analyst'").fetchone()["id"]
    used = set()
    for round_ in range(6):
        session = workspace.censored_session(dataset_id, used)
        used.add(session["session_id"])
        elapsed = session["elapsed_seconds"] + 5
        departed = elapsed + 50
        order = _place_order(workspace, dataset_id, session["session_id"],
                             roster["attendant-02"]["id"], elapsed, 600, f"race-{round_}")
        assert order.json()["accepted"]
        appointment_id = order.json()["appointment"]["id"]
        _force_due(appointment_id)
        barrier = threading.Barrier(2)

        def backfill():
            barrier.wait()
            patrol_services.record_leave(
                LeaveInput(dataset_id=UUID(dataset_id), session_id=session["session_id"],
                           departed_seconds=departed),
                actor, None,
            )

        def decide():
            barrier.wait()
            order_services.decide_due()

        threads = [threading.Thread(target=backfill), threading.Thread(target=decide)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        appointment = _appointment(workspace, appointment_id)
        if appointment["state"] == "kept":
            assert appointment["decision"]["departed_seconds"] == departed
        else:
            assert appointment["state"] in ("reassigned", "missed")
            assert appointment["decision"]["departed_seconds"] is None
        with pool.connection() as conn:
            corrected = conn.execute(
                "SELECT departed_seconds FROM sessions WHERE dataset_id=%s AND session_id=%s",
                (dataset_id, session["session_id"]),
            ).fetchone()
        assert corrected["departed_seconds"] == departed, "无论输赢，补录都补正时长"


def test_insert_order_requires_release_and_session(workspace):
    dataset_id = workspace.ingest()
    staff_id = workspace.staff()[0]["id"]
    session = workspace.censored_session(dataset_id)
    no_release = _place_order(workspace, dataset_id, session["session_id"], staff_id,
                              session["elapsed_seconds"] + 5, 600, "order-x")
    assert no_release.status_code == 409

    workspace.approved_release()
    missing = _place_order(workspace, dataset_id, "dq-return-999", staff_id, 100, 600, "order-y")
    assert missing.status_code == 404
    before_sighting = _place_order(workspace, dataset_id, session["session_id"], staff_id,
                                   session["elapsed_seconds"] - 0.5, 600, "order-z")
    assert before_sighting.status_code == 422
