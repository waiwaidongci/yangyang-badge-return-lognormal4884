"""Live desk sessions mirrored from ingested patrol sightings, corrected by leave records."""


def replace_for_dataset(conn, dataset_id, rows):
    for row in rows:
        conn.execute(
            """INSERT INTO sessions(dataset_id, session_id, desk, return_wave, items_returned,
                   elapsed_seconds, departed_seconds, departed_source)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (dataset_id, session_id) DO NOTHING""",
            (
                dataset_id, row["id"], row["desk"], row["return_wave"], row["items_returned"],
                row["elapsed_seconds"], row["departed_seconds"],
                "sighting" if row["departed_seconds"] is not None else None,
            ),
        )


def retrieve(conn, dataset_id, session_id):
    return conn.execute(
        "SELECT * FROM sessions WHERE dataset_id=%s AND session_id=%s",
        (dataset_id, session_id),
    ).fetchone()


def correct_departure(conn, dataset_id, session_id, departed_seconds):
    return conn.execute(
        """UPDATE sessions SET departed_seconds=%s, departed_source='backfill', updated_at=now()
        WHERE dataset_id=%s AND session_id=%s RETURNING *""",
        (departed_seconds, dataset_id, session_id),
    ).fetchone()
