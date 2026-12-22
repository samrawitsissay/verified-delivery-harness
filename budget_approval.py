import json
import uuid
from decimal import Decimal


def initialize_budget_approval_store(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS budget_approval_requests (
            request_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            current_budget_usd TEXT NOT NULL,
            requested_budget_usd TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            decided_at TIMESTAMP,
            decided_by TEXT
        )
    """)


def create_budget_approval_request(
    get_connection,
    run_id,
    requested_budget_usd,
    reason,
):
    amount = Decimal(str(requested_budget_usd))

    if not run_id or not amount.is_finite() or amount <= 0:
        raise ValueError("A valid run and positive budget are required.")

    if not reason or not reason.strip():
        raise ValueError("An approval reason is required.")

    request_id = str(uuid.uuid4())

    with get_connection() as connection:
        initialize_budget_approval_store(connection)

        row = connection.execute("""
            SELECT budget_usd
            FROM run_budgets
            WHERE run_id = ?
        """, (run_id,)).fetchone()

        if row is None:
            raise PermissionError("No budget configured for this run.")

        current = Decimal(str(row["budget_usd"]))

        if amount <= current:
            raise ValueError("Requested budget must exceed current budget.")

        connection.execute("""
            INSERT INTO budget_approval_requests (
                request_id, run_id, current_budget_usd,
                requested_budget_usd, reason
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            request_id,
            run_id,
            str(current),
            str(amount),
            reason.strip(),
        ))

    return {
        "request_id": request_id,
        "run_id": run_id,
        "current_budget_usd": str(current),
        "requested_budget_usd": str(amount),
        "status": "pending",
    }

def request_budget_increase_for_stage(
    get_connection,
    run_id,
    stage_run_id,
    estimated_cost_usd,
):
    from decimal import Decimal

    with get_connection() as connection:
        row = connection.execute("""
            SELECT budget_usd
            FROM run_budgets
            WHERE run_id = ?
        """, (run_id,)).fetchone()

    if row is None:
        raise PermissionError("No budget configured for this run.")

    requested = (
        Decimal(str(row["budget_usd"]))
        + Decimal(str(estimated_cost_usd))
    )

    return create_budget_approval_request(
        get_connection,
        run_id,
        str(requested),
        f"Stage {stage_run_id} exceeded the remaining budget. "
        f"Estimated stage cost: USD {estimated_cost_usd}.",
    )
