import pytest

from budget_guard import set_run_budget, check_run_budget


class FakeConnection:
    def __init__(self):
        self.budgets = {}
        self.stages = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        normalized = " ".join(query.split()).lower()

        if normalized.startswith("insert into run_budgets"):
            self.budgets[params[0]] = params[1]

        elif "select budget_usd" in normalized:
            budget = self.budgets.get(params[0])
            return FakeCursor({"budget_usd": budget}) if budget is not None else FakeCursor()

        elif "select cost_usd, cost_status" in normalized:
            return FakeRows(self.stages)

        elif "select estimated_cost_usd" in normalized:
            return FakeRows([])

        return FakeCursor()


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


def test_budget_allows_stage_within_limit():
    db = FakeConnection()

    set_run_budget(lambda: db, "run-1", "2.00")
    db.stages.append({
        "cost_usd": "0.50",
        "cost_status": "known",
    })

    result = check_run_budget(lambda: db, "run-1")

    assert result["remaining_usd"] == "1.50"


def test_unknown_cost_blocks_next_stage():
    db = FakeConnection()

    set_run_budget(lambda: db, "run-2", "2.00")
    db.stages.append({
        "cost_usd": "0",
        "cost_status": "unknown",
    })

    with pytest.raises(PermissionError, match="unknown cost"):
        check_run_budget(lambda: db, "run-2")


def test_missing_budget_blocks_stage():
    db = FakeConnection()

    with pytest.raises(PermissionError, match="No budget configured"):
        check_run_budget(lambda: db, "run-3")


def test_exhausted_budget_blocks_stage():
    db = FakeConnection()

    set_run_budget(lambda: db, "run-4", "1.00")
    db.stages.append({
        "cost_usd": "1.00",
        "cost_status": "known",
    })

    with pytest.raises(PermissionError, match="budget exhausted"):
        check_run_budget(lambda: db, "run-4")



