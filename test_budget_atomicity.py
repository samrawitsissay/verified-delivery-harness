import sqlite3
from contextlib import contextmanager

import pytest

from build_pipeline import finish_stage


def test_stage_and_reservation_commit_atomically(tmp_path):
    db_path = tmp_path / "atomicity.db"

    @contextmanager
    def get_connection():
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE build_stage_runs (
                stage_run_id TEXT PRIMARY KEY,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cost_usd TEXT,
                cost_status TEXT,
                completed_at TEXT,
                duration_ms INTEGER,
                outcome TEXT,
                commit_sha TEXT,
                error TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE budget_reservations (
                reservation_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                resolved_at TIMESTAMP,
                resolution_note TEXT
            )
        """)

        connection.execute("""
            INSERT INTO build_stage_runs (
                stage_run_id, outcome, cost_status
            ) VALUES ('stage-1', 'running', 'unknown')
        """)

        connection.execute("""
            INSERT INTO budget_reservations (
                reservation_id, status
            ) VALUES ('reservation-1', 'reserved')
        """)

    # A missing reservation must roll back the stage update.
    with pytest.raises(RuntimeError):
        finish_stage(
            get_connection,
            "stage-1",
            0,
            "completed",
            cost_usd="0.01",
            cost_status="known",
            reservation_id="missing-reservation",
        )

    with get_connection() as connection:
        stage = connection.execute("""
            SELECT outcome FROM build_stage_runs
            WHERE stage_run_id = 'stage-1'
        """).fetchone()

        assert stage["outcome"] == "running"

    # A valid reservation must allow both updates to commit.
    result = finish_stage(
        get_connection,
        "stage-1",
        0,
        "completed",
        cost_usd="0.01",
        cost_status="known",
        reservation_id="reservation-1",
    )

    with get_connection() as connection:
        stage = connection.execute("""
            SELECT outcome, cost_usd, cost_status
            FROM build_stage_runs
            WHERE stage_run_id = 'stage-1'
        """).fetchone()

        reservation = connection.execute("""
            SELECT status, resolution_note
            FROM budget_reservations
            WHERE reservation_id = 'reservation-1'
        """).fetchone()

        assert stage["outcome"] == "completed"
        assert stage["cost_usd"] == "0.01"
        assert stage["cost_status"] == "known"
        assert reservation["status"] == "settled"
        assert "0.01" in reservation["resolution_note"]
        assert result["reservation_status"] == "settled"
