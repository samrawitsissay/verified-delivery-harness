from decimal import Decimal
from uuid import uuid4


def initialize_budget_store(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS run_budgets (
            run_id TEXT PRIMARY KEY,
            budget_usd TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)


def set_run_budget(get_connection, run_id, budget_usd):
    amount = Decimal(str(budget_usd))

    if not run_id or not amount.is_finite() or amount <= 0:
        raise ValueError("A run ID and positive finite budget are required.")

    with get_connection() as connection:
        initialize_budget_store(connection)
        connection.execute("""
            INSERT INTO run_budgets (run_id, budget_usd)
            VALUES (?, ?)
            ON CONFLICT(run_id)
            DO UPDATE SET budget_usd = excluded.budget_usd
        """, (run_id, str(amount)))

    return {"run_id": run_id, "budget_usd": str(amount)}


def check_run_budget(get_connection, run_id):
    with get_connection() as connection:
        initialize_budget_store(connection)
        initialize_reservation_store(connection)

        budget_row = connection.execute("""
            SELECT budget_usd
            FROM run_budgets
            WHERE run_id = ?
        """, (run_id,)).fetchone()

        if budget_row is None:
            raise PermissionError("No budget configured for this run.")

        rows = connection.execute("""
            SELECT cost_usd, cost_status
            FROM build_stage_runs
            WHERE run_id = ?
              AND outcome != 'running'
        """, (run_id,)).fetchall()

        reservation_rows = connection.execute("""
            SELECT estimated_cost_usd
            FROM budget_reservations
            WHERE run_id = ?
              AND status = 'reserved'
        """, (run_id,)).fetchall()

    budget = Decimal(str(budget_row["budget_usd"]))
    spent = Decimal("0")

    for row in rows:
        if row["cost_status"] == "unknown":
            raise PermissionError(
                "Budget blocked: a completed stage has unknown cost."
            )
        spent += Decimal(str(row["cost_usd"]))

    reserved = sum(
        (
            Decimal(str(row["estimated_cost_usd"]))
            for row in reservation_rows
        ),
        Decimal("0"),
    )

    remaining = budget - spent - reserved

    if spent >= budget:
        raise PermissionError(
            f"Run budget exhausted: ${spent} of ${budget}."
        )

    if remaining <= 0:
        raise PermissionError(
            f"Budget unavailable: ${spent} spent and "
            f"${reserved} reserved from ${budget}."
        )

    return {
        "run_id": run_id,
        "budget_usd": str(budget),
        "recorded_spend_usd": str(spent),
        "reserved_usd": str(reserved),
        "remaining_usd": str(remaining),
    }


def initialize_reservation_store(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS budget_reservations (
            reservation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            stage_run_id TEXT NOT NULL UNIQUE,
            estimated_cost_usd TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'reserved',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            resolution_note TEXT
        )
    """)


def reserve_stage_budget(
    get_connection,
    run_id,
    stage_run_id,
    estimated_cost_usd,
):
    amount = Decimal(str(estimated_cost_usd))

    if (
        not run_id
        or not stage_run_id
        or not amount.is_finite()
        or amount <= 0
    ):
        raise ValueError(
            "Run ID, stage run ID, and positive finite estimate are required."
        )

    reservation_id = str(uuid4())

    with get_connection() as connection:
        is_postgres = getattr(connection, "is_postgres", False)

        if not is_postgres:
            connection.execute("BEGIN IMMEDIATE")

        initialize_budget_store(connection)
        initialize_reservation_store(connection)

        lock_suffix = " FOR UPDATE" if is_postgres else ""

        budget_row = connection.execute(
            """
            SELECT budget_usd
            FROM run_budgets
            WHERE run_id = ?
            """ + lock_suffix,
            (run_id,),
        ).fetchone()

        if budget_row is None:
            raise PermissionError("No budget configured for this run.")

        existing = connection.execute("""
            SELECT reservation_id, status
            FROM budget_reservations
            WHERE stage_run_id = ?
        """, (stage_run_id,)).fetchone()

        if existing is not None:
            raise PermissionError(
                "A reservation already exists for this stage."
            )

        stage_rows = connection.execute("""
            SELECT cost_usd, cost_status
            FROM build_stage_runs
            WHERE run_id = ?
              AND outcome != 'running'
        """, (run_id,)).fetchall()

        spent = Decimal("0")

        for row in stage_rows:
            if row["cost_status"] == "unknown":
                raise PermissionError(
                    "Budget blocked: a completed stage has unknown cost."
                )
            spent += Decimal(str(row["cost_usd"]))

        reserved_rows = connection.execute("""
            SELECT estimated_cost_usd
            FROM budget_reservations
            WHERE run_id = ? AND status = 'reserved'
        """, (run_id,)).fetchall()

        reserved = sum(
            (Decimal(str(row["estimated_cost_usd"])) for row in reserved_rows),
            Decimal("0"),
        )

        budget = Decimal(str(budget_row["budget_usd"]))

        if spent + reserved + amount > budget:
            raise PermissionError(
                "Budget reservation denied: estimate exceeds remaining budget."
            )

        connection.execute("""
            INSERT INTO budget_reservations (
                reservation_id,
                run_id,
                stage_run_id,
                estimated_cost_usd,
                status
            )
            VALUES (?, ?, ?, ?, 'reserved')
        """, (
            reservation_id,
            run_id,
            stage_run_id,
            str(amount),
        ))

    return {
        "reservation_id": reservation_id,
        "run_id": run_id,
        "stage_run_id": stage_run_id,
        "reserved_usd": str(amount),
        "status": "reserved",
    }

def settle_stage_reservation(
    get_connection,
    reservation_id,
    actual_cost_usd,
):
    amount = Decimal(str(actual_cost_usd))

    if not amount.is_finite() or amount < 0:
        raise ValueError("Actual cost must be finite and non-negative.")

    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE budget_reservations
            SET status = 'settled',
                resolved_at = CURRENT_TIMESTAMP,
                resolution_note = ?
            WHERE reservation_id = ?
              AND status = 'reserved'
        """, (f"Actual cost: USD {amount}", reservation_id))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Reservation not found or already resolved."
            )

    return {
        "reservation_id": reservation_id,
        "actual_cost_usd": str(amount),
        "status": "settled",
    }


def release_stage_reservation(
    get_connection,
    reservation_id,
    reason,
):
    if not reason or not reason.strip():
        raise ValueError("A release reason is required.")

    with get_connection() as connection:
        cursor = connection.execute("""
            UPDATE budget_reservations
            SET status = 'released',
                resolved_at = CURRENT_TIMESTAMP,
                resolution_note = ?
            WHERE reservation_id = ?
              AND status = 'reserved'
        """, (reason.strip(), reservation_id))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Reservation not found or already resolved."
            )

    return {
        "reservation_id": reservation_id,
        "status": "released",
        "reason": reason.strip(),
    }

def settle_stage_reservation_in_connection(
    connection,
    reservation_id,
    actual_cost_usd,
):
    """Settle a reservation inside the caller's existing transaction."""
    amount = Decimal(str(actual_cost_usd))

    if not reservation_id:
        raise ValueError("Reservation ID is required.")

    if not amount.is_finite() or amount < 0:
        raise ValueError("Actual cost must be finite and non-negative.")

    cursor = connection.execute("""
        UPDATE budget_reservations
        SET status = 'settled',
            resolved_at = CURRENT_TIMESTAMP,
            resolution_note = ?
        WHERE reservation_id = ?
          AND status = 'reserved'
    """, (f"Actual cost: USD {amount}", reservation_id))

    if cursor.rowcount != 1:
        raise RuntimeError(
            "Reservation not found or already resolved."
        )

    return {
        "reservation_id": reservation_id,
        "actual_cost_usd": str(amount),
        "status": "settled",
    }
