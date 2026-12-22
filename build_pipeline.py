from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4
import time


VALID_STAGES = {"analyse", "plan", "implement", "evaluate"}
VALID_OUTCOMES = {"running", "completed", "passed", "failed", "blocked"}


def start_stage(
    get_connection,
    run_id,
    order_id,
    product_id,
    stage,
    harness=None,
    model=None,
):
    if stage not in VALID_STAGES:
        raise ValueError(f"Invalid build stage: {stage}")

    stage_run_id = str(uuid4())

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO build_stage_runs (
                stage_run_id, run_id, order_id, product_id,
                stage, harness, model, outcome, cost_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'running', 'unknown')
        """, (
            stage_run_id, run_id, order_id, product_id,
            stage, harness, model
        ))

    return {
        "stage_run_id": stage_run_id,
        "started_clock": time.monotonic(),
    }


def finish_stage(
    get_connection,
    stage_run_id,
    started_clock,
    outcome,
    input_tokens=0,
    output_tokens=0,
    cost_usd=None,
    cost_status="unknown",
    commit_sha=None,
    error=None,
    reservation_id=None,
):
    if outcome not in VALID_OUTCOMES - {"running"}:
        raise ValueError(f"Invalid stage outcome: {outcome}")

    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("Token counts cannot be negative.")

    if cost_status not in {"known", "estimated", "unknown"}:
        raise ValueError("Invalid cost status.")

    if cost_status == "unknown" and cost_usd is not None:
        raise ValueError("Unknown cost must not have a cost amount.")

    if cost_status != "unknown" and cost_usd is None:
        raise ValueError("Known or estimated cost requires an amount.")

    if cost_usd is not None:
        amount = Decimal(str(cost_usd))
        if not amount.is_finite() or amount < 0:
            raise ValueError("Cost must be a finite non-negative amount.")
        cost_usd = str(amount)

    if reservation_id and cost_status == "unknown":
        # Keep the reservation active until actual cost can be established.
        pass

    duration_ms = max(
        0,
        int((time.monotonic() - started_clock) * 1000)
    )

    completed_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE build_stage_runs
            SET input_tokens = ?,
                output_tokens = ?,
                cost_usd = ?,
                cost_status = ?,
                completed_at = ?,
                duration_ms = ?,
                outcome = ?,
                commit_sha = ?,
                error = ?
            WHERE stage_run_id = ?
              AND outcome = 'running'
        """, (
            input_tokens,
            output_tokens,
            cost_usd if cost_usd is not None else "0",
            cost_status,
            completed_at,
            duration_ms,
            outcome,
            commit_sha,
            error,
            stage_run_id
        ))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Stage record not found or already completed."
            )

        if reservation_id and cost_status != "unknown":
            from budget_guard import settle_stage_reservation_in_connection

            settle_stage_reservation_in_connection(
                connection,
                reservation_id,
                cost_usd,
            )

    return {
        "stage_run_id": stage_run_id,
        "outcome": outcome,
        "duration_ms": duration_ms,
        "cost_status": cost_status,
        "reservation_status": (
            "settled"
            if reservation_id and cost_status != "unknown"
            else "reserved"
            if reservation_id
            else None
        ),
    }
