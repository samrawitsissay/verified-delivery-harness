import pytest

from budget_approval import create_budget_approval_request
from budget_guard import set_run_budget


class Cursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class FakeDB:
    def __init__(self):
        self.budgets = {}
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        sql = " ".join(query.split()).lower()

        if sql.startswith("insert into run_budgets"):
            self.budgets[params[0]] = params[1]

        elif "select budget_usd" in sql:
            value = self.budgets.get(params[0])
            return Cursor({"budget_usd": value} if value else None)

        elif sql.startswith("insert into budget_approval_requests"):
            self.requests.append({
                "request_id": params[0],
                "run_id": params[1],
                "current_budget_usd": params[2],
                "requested_budget_usd": params[3],
                "reason": params[4],
                "status": "pending",
            })

        return Cursor()


def test_budget_increase_request_stays_pending():
    db = FakeDB()
    set_run_budget(lambda: db, "run-1", "2.00")

    result = create_budget_approval_request(
        lambda: db, "run-1", "5.00", "Additional verified work"
    )

    assert result["status"] == "pending"
    assert db.requests[0]["status"] == "pending"
    assert result["current_budget_usd"] == "2.00"
    assert result["requested_budget_usd"] == "5.00"


def test_request_without_configured_budget_is_rejected():
    db = FakeDB()

    with pytest.raises(PermissionError, match="No budget configured"):
        create_budget_approval_request(
            lambda: db, "run-2", "5.00", "Need more budget"
        )


def test_invalid_or_non_increasing_budget_is_rejected():
    db = FakeDB()
    set_run_budget(lambda: db, "run-3", "2.00")

    with pytest.raises(ValueError):
        create_budget_approval_request(
            lambda: db, "run-3", "2.00", "No increase"
        )

    with pytest.raises(ValueError):
        create_budget_approval_request(
            lambda: db, "run-3", "0", "Invalid amount"
        )


def test_request_requires_reason():
    db = FakeDB()
    set_run_budget(lambda: db, "run-4", "2.00")

    with pytest.raises(ValueError, match="reason"):
        create_budget_approval_request(
            lambda: db, "run-4", "5.00", " "
        )
