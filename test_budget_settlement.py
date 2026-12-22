import pytest

from budget_guard import (
    set_run_budget,
    reserve_stage_budget,
    settle_stage_reservation,
    release_stage_reservation,
)


class FakeConnection:
    def __init__(self):
        self.budgets = {}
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
            return FakeRows([])

        elif "select estimated_cost_usd" in normalized:
            return FakeRows([
                {"estimated_cost_usd": r["estimated_cost_usd"]}
                for r in self.reservations
                if r["run_id"] == params[0] and r["status"] == "reserved"
            ])

        elif normalized.startswith("update budget_reservations"):
            status = "settled" if "status = 'settled'" in normalized else "released"
            for reservation in self.reservations:
                if (
                    reservation["reservation_id"] == params[1]
                    and reservation["status"] == "reserved"
                ):
                    reservation["status"] = status
                    reservation["resolution_note"] = params[0]
                    return FakeCursor(rowcount=1)
            return FakeCursor(rowcount=0)

        return FakeCursor()


class FakeCursor:
    def __init__(self, row=None, rowcount=0):
        self.row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self.row


class FakeRows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


def make_reservation(db, run_id, stage_id):
    set_run_budget(lambda: db, run_id, "2.00")
    return reserve_stage_budget(
        lambda: db, run_id, stage_id, "0.75"
    )


def test_settlement_resolves_reservation():
    db = FakeConnection()
    reservation = make_reservation(db, "run-1", "stage-1")

    result = settle_stage_reservation(
        lambda: db, reservation["reservation_id"], "0.50"
    )

    assert result["status"] == "settled"
    assert db.reservations[0]["status"] == "settled"


def test_released_reservation_is_resolved():
    db = FakeConnection()
    reservation = make_reservation(db, "run-2", "stage-2")

    result = release_stage_reservation(
        lambda: db, reservation["reservation_id"], "Call not started"
    )

    assert result["status"] == "released"
    assert db.reservations[0]["status"] == "released"


def test_settlement_cannot_happen_twice():
    db = FakeConnection()
    reservation = make_reservation(db, "run-3", "stage-3")
    reservation_id = reservation["reservation_id"]

    settle_stage_reservation(lambda: db, reservation_id, "0.50")

    with pytest.raises(RuntimeError, match="already resolved"):
        settle_stage_reservation(lambda: db, reservation_id, "0.50")


def test_released_reservation_cannot_be_settled():
    db = FakeConnection()
    reservation = make_reservation(db, "run-4", "stage-4")
    reservation_id = reservation["reservation_id"]

    release_stage_reservation(
        lambda: db, reservation_id, "Call not started"
    )

    with pytest.raises(RuntimeError, match="already resolved"):
        settle_stage_reservation(lambda: db, reservation_id, "0.50")


def test_empty_release_reason_is_rejected():
    db = FakeConnection()

    with pytest.raises(ValueError, match="release reason"):
        release_stage_reservation(lambda: db, "missing", "  ")


def test_negative_actual_cost_is_rejected():
    db = FakeConnection()

    with pytest.raises(ValueError, match="Actual cost"):
        settle_stage_reservation(lambda: db, "missing", "-0.10")
