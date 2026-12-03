"""Test harness: real PostgreSQL, in-memory Redis, seeded roles and roster."""
import os

os.environ.setdefault("DATABASE_URL", "postgresql://lab:lab@127.0.0.1:55432/labtest")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ["JWT_SECRET"] = "test-secret-key-with-at-least-32-characters"
os.environ["SEED_DEMO"] = "false"

import fakeredis
import psycopg
import pytest
from fastapi.testclient import TestClient

import src.cache

src.cache.client = fakeredis.FakeRedis()

with psycopg.connect(os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/lab", autocommit=True) as conn:
    if not conn.execute("SELECT 1 FROM pg_database WHERE datname='labtest'").fetchone():
        conn.execute("CREATE DATABASE labtest")

from src.app import app
from src.database import pool
from src.domain.fixture import sample_rows
from src.models import staff, users
from src.security import password_digest
from src.services import compute, sweep


PASSWORD = "Local-badge-2026!"
ROSTER = ("attendant-01", "attendant-02", "attendant-03", "attendant-04")


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


class Workspace:
    def __init__(self, client):
        self.client = client
        self.tokens = {}

    def login(self, role):
        if role not in self.tokens:
            response = self.client.post("/api/auth/login", json={"username": role, "password": PASSWORD})
            assert response.status_code == 200, response.text
            self.tokens[role] = response.json()["access_token"]
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    def ingest(self, name="duqiao-return-desk-D61.csv", rows=None):
        response = self.client.post(
            "/api/meeting-return-desk-dwell",
            json={"name": name, "rows": rows or sample_rows()},
            headers=self.login("analyst"),
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def approved_release(self):
        dataset_id = self.ingest()
        response = self.client.post(
            "/api/runs", json={"dataset_id": dataset_id},
            headers={**self.login("analyst"), "Idempotency-Key": "run-once"},
        )
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        assert compute.process_one(), "worker did not pick up the run"
        detail = self.client.get(f"/api/runs/{run_id}", headers=self.login("analyst")).json()
        assert detail["state"] == "succeeded", detail["failure"]
        assert detail["report"]["handoff"]["eligible"], detail["report"]["metrics"]
        review = self.client.put(
            f"/api/runs/{run_id}/review",
            json={"verdict": "approve", "note": "holdout gain clears the standing threshold"},
            headers=self.login("reviewer"),
        )
        assert review.status_code == 200, review.text
        return dataset_id, run_id, detail["report"]

    def staff(self):
        return self.client.get("/api/staff", headers=self.login("reader")).json()

    def censored_session(self, dataset_id, used=None):
        with pool.connection() as conn:
            rows = conn.execute(
                "SELECT session_id, elapsed_seconds FROM sessions "
                "WHERE dataset_id=%s AND departed_seconds IS NULL ORDER BY session_id",
                (dataset_id,),
            ).fetchall()
        for row in rows:
            if not used or row["session_id"] not in used:
                return row
        raise AssertionError("no censored session left")

    def force_due(self):
        with pool.connection() as conn:
            conn.execute(
                "UPDATE appointments SET due_at = now() - interval '1 second' WHERE state='scheduled'"
            )

    def sweep(self):
        sweep.tick()


@pytest.fixture()
def workspace(client):
    with pool.connection() as conn:
        conn.execute(
            "TRUNCATE appointments, insert_orders, review_tasks, leave_records, reviews, "
            "runs, sessions, datasets, audit_events RESTART IDENTITY"
        )
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM staff")
        for role in ("analyst", "reviewer", "reader"):
            users.insert(conn, role, role, password_digest(PASSWORD))
        for name in ROSTER:
            staff.insert(conn, name)
    return Workspace(client)
