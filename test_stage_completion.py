from unittest.mock import patch

from stage_runner import execute_recorded_stage


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        if "COUNT(*)" in query:
            return FakeCursor()
        return FakeCursor()


class FakeCursor:
    rowcount = 1

    def fetchone(self):
        return {"total": 0}


def test_successful_model_stage_is_completed(monkeypatch):
    monkeypatch.setenv('MODEL_EXECUTION_ENABLED', 'true')
    records = {}

    def fake_start(*args, **kwargs):
        return {
            "stage_run_id": "test-stage",
            "started_clock": 0,
        }

    def fake_finish(*args, **kwargs):
        records.update(kwargs)

    def fake_model(*args, **kwargs):
        return {
            "stage": "analyse",
            "model": "test-model",
            "output": "Analysis complete",
            "input_tokens": 10,
            "output_tokens": 20,
            "cost_status": "unknown",
            "cost_usd": None,
        }

    def fake_reserve(*args, **kwargs):
        return {"reservation_id": "test-reservation", "status": "reserved"}

    with (
        patch("build_pipeline.start_stage", fake_start),
        patch("build_pipeline.finish_stage", fake_finish),
        patch("stage_guard.check_stage_permission"),
        patch("stage_guard.enforce_stage_limit"),
        patch("budget_guard.reserve_stage_budget", fake_reserve),
        patch("stage_runner.run_model_stage", fake_model),
    ):
        result = execute_recorded_stage(
            lambda: FakeConnection(),
            "test-run",
            "test-order",
            "test-product",
            "analyse",
            "test context",
            estimated_cost_usd="0.10",
        )

    assert result["outcome"] == "completed"
    assert records["outcome"] == "completed"
    assert records["cost_status"] == "unknown"
    assert records["reservation_id"] == "test-reservation"
    assert result["reservation_status"] == "reserved"


def test_completed_is_valid_ledger_outcome():
    from build_pipeline import VALID_OUTCOMES

    assert "completed" in VALID_OUTCOMES
    assert "passed" in VALID_OUTCOMES

def test_budget_reservation_failure_blocks_stage_before_model_call(monkeypatch):
    monkeypatch.setenv('MODEL_EXECUTION_ENABLED', 'true')
    records = {}

    def fake_start(*args, **kwargs):
        return {
            "stage_run_id": "blocked-stage",
            "started_clock": 0,
        }

    def fake_finish(*args, **kwargs):
        records.update(kwargs)

    def reject_reservation(*args, **kwargs):
        raise RuntimeError("Budget exceeded")

    def model_must_not_run(*args, **kwargs):
        raise AssertionError("Model must not run without a reservation")

    with (
        patch("build_pipeline.start_stage", fake_start),
        patch("build_pipeline.finish_stage", fake_finish),
        patch("stage_guard.check_stage_permission"),
        patch("stage_guard.enforce_stage_limit"),
        patch("budget_guard.reserve_stage_budget", reject_reservation),
        patch("stage_runner.run_model_stage", model_must_not_run),
    ):
        try:
            execute_recorded_stage(
                lambda: FakeConnection(),
                "test-run",
                "test-order",
                "test-product",
                "analyse",
                "test context",
                estimated_cost_usd="0.10",
            )
            assert False, "Expected budget reservation to fail"
        except RuntimeError as exc:
            assert "Budget exceeded" in str(exc)

    assert records["outcome"] == "blocked"
    assert records["cost_status"] == "known"
    assert records["cost_usd"] == "0"

def test_over_budget_stage_creates_pending_approval_request(monkeypatch):
    monkeypatch.setenv("MODEL_EXECUTION_ENABLED", "true")
    records = {}
    requests = []

    def fake_start(*args, **kwargs):
        return {"stage_run_id": "approval-stage", "started_clock": 0}

    def fake_finish(*args, **kwargs):
        records.update(kwargs)

    def reject_reservation(*args, **kwargs):
        raise PermissionError("Estimated cost exceeds remaining budget")

    def fake_approval(*args, **kwargs):
        requests.append(kwargs)
        return {"request_id": "approval-request-1", "status": "pending"}

    with (
        patch("build_pipeline.start_stage", fake_start),
        patch("build_pipeline.finish_stage", fake_finish),
        patch("stage_guard.check_stage_permission"),
        patch("stage_guard.enforce_stage_limit"),
        patch("budget_guard.reserve_stage_budget", reject_reservation),
        patch(
            "budget_approval.request_budget_increase_for_stage",
            fake_approval,
        ),
        patch("stage_runner.run_model_stage") as model,
    ):
        try:
            execute_recorded_stage(
                lambda: FakeConnection(),
                "test-run",
                "test-order",
                "test-product",
                "analyse",
                "test context",
                estimated_cost_usd="0.10",
            )
            assert False, "Expected budget reservation to fail"
        except PermissionError as exc:
            assert "exceeds remaining budget" in str(exc)

    assert len(requests) == 1
    assert records["outcome"] == "blocked"
    assert "approval-request-1" in records["error"]
    model.assert_not_called()
