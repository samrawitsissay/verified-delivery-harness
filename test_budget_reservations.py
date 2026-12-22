import pytest

from budget_guard import set_run_budget, reserve_stage_budget


class FakeConnection:
    def __init__(self):
        self.budgets = {}
        self.stages = []
        self.reservations = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        normalized = " ".join(query.split()).lower()

        if normalized.startswith("insert into run_budgets"):
            self.budgets[params[0]] = params[1]

        elif normalized.startswith("insert into budget_reservations"):
            self.reservations.append({
                "reservation_id": params[0],
                "run_id": params[1],
                "stage_run_id": params[2],
                "estimated_cost_usd": params[3],
                "status": "reserved",
            })

        elif "select budget_usd" in normalized:
            budget = self.budgets.get(params[0])
            return FakeCursor(
                {"budget_usd": budget} if budget is not None else None
            )

        elif "select reservation_id, status" in normalized:
            found = next(
                (r for r in self.reservations
                 if r["stage_run_id"] == params[0]),
                None,
            )
            return FakeCursor(found)

        elif "select cost_usd, cost_status" in normalized:
            return FakeRows(self.stages)

        elif "select estimated_cost_usd" in normalized:
            return FakeRows([
                {"estimated_cost_usd": r["estimated_cost_usd"]}
                for r in self.reservations
                if r["run_id"] == params[0] and r["status"] == "reserved"
            ])

        return FakeCursor(None)


class FakeCursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class FakeRows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


def test_reservation_created_within_budget():
    db = FakeConnection()
    set_run_budget(lambda: db, "run-1", "2.00")

    result = reserve_stage_budget(
        lambda: db, "run-1", "stage-1", "0.75"
    )

    assert result["status"] == "reserved"
    assert result["reserved_usd"] == "0.75"
    assert len(db.reservations) == 1


def test_reservations_cannot_exceed_budget():
    db = FakeConnection()
    set_run_budget(lambda: db, "run-2", "1.00")

    reserve_stage_budget(lambda: db, "run-2", "stage-2a", "0.60")

    with pytest.raises(PermissionError, match="exceeds remaining budget"):
        reserve_stage_budget(lambda: db, "run-2", "stage-2b", "0.50")


def test_duplicate_stage_reservation_is_rejected():
    db = FakeConnection()
    set_run_budget(lambda: db, "run-3", "2.00")

    reserve_stage_budget(lambda: db, "run-3", "stage-3", "0.50")

    with pytest.raises(PermissionError, match="already exists"):
        reserve_stage_budget(lambda: db, "run-3", "stage-3", "0.50")


def test_unknown_previous_cost_blocks_reservation():
    db = FakeConnection()
    set_run_budget(lambda: db, "run-4", "2.00")
    db.stages.append({
        "cost_usd": "0",
        "cost_status": "unknown",
    })

    with pytest.raises(PermissionError, match="unknown cost"):
        reserve_stage_budget(lambda: db, "run-4", "stage-4", "0.50")


def test_missing_budget_blocks_reservation():
    db = FakeConnection()

    with pytest.raises(PermissionError, match="No budget configured"):
        reserve_stage_budget(lambda: db, "run-5", "stage-5", "0.50")


def test_invalid_estimate_is_rejected():
    db = FakeConnection()
    set_run_budget(lambda: db, "run-6", "2.00")

    with pytest.raises(ValueError):
        reserve_stage_budget(lambda: db, "run-6", "stage-6", "0")
