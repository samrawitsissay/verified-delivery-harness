import json
import uuid

from independent_evaluator import evaluate_release


def initialize_release_gate(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS acceptance_evaluations (
            evaluation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            outcome TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_acceptance_evaluations_latest
        ON acceptance_evaluations(run_id, product_id, created_at)
    """)


def evaluate_and_record_release(run_id, product_id, evidence):
    from main import get_connection
    result = evaluate_release(run_id, product_id, evidence)
    evaluation_id = str(uuid.uuid4())

    with get_connection() as connection:
        initialize_release_gate(connection)

        connection.execute("""
            INSERT INTO acceptance_evaluations (
                evaluation_id, run_id, product_id,
                outcome, result_json
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            evaluation_id,
            run_id,
            product_id,
            result["outcome"],
            json.dumps(result),
        ))

    return {
        "evaluation_id": evaluation_id,
        **result,
    }


def require_release_approval(run_id, product_id):
    from main import get_connection
    with get_connection() as connection:
        initialize_release_gate(connection)

        row = connection.execute("""
            SELECT outcome, evaluation_id
            FROM acceptance_evaluations
            WHERE run_id = ? AND product_id = ?
            ORDER BY created_at DESC, evaluation_id DESC
            LIMIT 1
        """, (run_id, product_id)).fetchone()

    if row is None or row["outcome"] != "passed":
        raise PermissionError(
            "Release blocked: no passing independent evaluation exists."
        )

    return row["evaluation_id"]
