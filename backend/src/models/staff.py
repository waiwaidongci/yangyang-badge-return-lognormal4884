"""Roster of the return-flow team and their idle state for reassignment."""
from uuid import uuid4


# 忙碌：名下有待到点的预约、名下预约已改派或失约但来宾仍未离台、或正在替同事接预约。
BUSY_CLAUSE = """
    EXISTS (SELECT 1 FROM appointments a WHERE a.state='scheduled' AND a.owner_staff_id=s.id)
    OR EXISTS (SELECT 1 FROM appointments a JOIN sessions se
               ON se.dataset_id=a.dataset_id AND se.session_id=a.session_id
               WHERE a.state IN ('reassigned','missed') AND a.owner_staff_id=s.id
               AND se.departed_seconds IS NULL)
    OR EXISTS (SELECT 1 FROM appointments a WHERE a.state='reassigned' AND a.assignee_staff_id=s.id)
"""


def insert(conn, name):
    conn.execute("INSERT INTO staff(id, name) VALUES (%s,%s) ON CONFLICT(name) DO NOTHING", (uuid4(), name))


def retrieve(conn, staff_id):
    return conn.execute("SELECT * FROM staff WHERE id=%s AND active", (staff_id,)).fetchone()


def roster(conn):
    return conn.execute(
        f"SELECT s.id, s.name, NOT ({BUSY_CLAUSE}) AS idle FROM staff s WHERE s.active ORDER BY s.name"
    ).fetchall()


def idle_colleague(conn, owner_staff_id):
    """An idle colleague is free of their own pending appointments and covers no other."""
    return conn.execute(
        f"""SELECT s.id, s.name FROM staff s
        WHERE s.active AND s.id <> %s AND NOT ({BUSY_CLAUSE})
        ORDER BY s.name LIMIT 1""",
        (owner_staff_id,),
    ).fetchone()
