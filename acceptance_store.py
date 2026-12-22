import json


def initialize_acceptance_store(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS acceptance_checks (
            check_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            description TEXT NOT NULL,
            check_type TEXT NOT NULL,
            expected_value TEXT,
            mandatory INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_acceptance_checks_run
        ON acceptance_checks(run_id, product_id)
    """)


def save_acceptance_check(
    run_id,
    product_id,
    description,
    check_type,
    expected_value=None,
    mandatory=True,
):
    import uuid
    from main import get_connection

    if not run_id or not product_id or not description:
        raise ValueError("Run, product, and description are required.")

    if check_type not in {"assertion", "manual", "health"}:
        raise ValueError("Unsupported acceptance check type.")

    check_id = str(uuid.uuid4())

    with get_connection() as connection:
        initialize_acceptance_store(connection)

        connection.execute("""
            INSERT INTO acceptance_checks (
                check_id, run_id, product_id, description,
                check_type, expected_value, mandatory
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            check_id,
            run_id,
            product_id,
            description,
            check_type,
            json.dumps(expected_value) if expected_value is not None else None,
            int(mandatory),
        ))

    return check_id


def get_acceptance_checks_for_evaluator(run_id, product_id):
    from main import get_connection
    with get_connection() as connection:
        initialize_acceptance_store(connection)

        rows = connection.execute("""
            SELECT check_id, description, check_type,
                   expected_value, mandatory
            FROM acceptance_checks
            WHERE run_id = ? AND product_id = ?
            ORDER BY created_at, check_id
        """, (run_id, product_id)).fetchall()

    return [
        {
            **dict(row),
            "expected_value": (
                json.loads(row["expected_value"])
                if row["expected_value"] is not None else None
            ),
            "mandatory": bool(row["mandatory"]),
        }
        for row in rows
    ]
