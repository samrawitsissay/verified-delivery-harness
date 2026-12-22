import pytest
from main import get_connection
from build_pipeline import start_stage, finish_stage


def create_stage(stage="analyse"):
    return start_stage(
        get_connection,
        "automated-test-run",
        "automated-test-order",
        "automated-test-product",
        stage,
        harness="pytest",
        model="test-model",
    )


def test_stage_completes_once():
    started = create_stage()

    result = finish_stage(
        get_connection,
        started["stage_run_id"],
        started["started_clock"],
        "passed",
        input_tokens=100,
        output_tokens=50,
    )

    assert result["outcome"] == "passed"

    with pytest.raises(RuntimeError):
        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            "passed",
        )


def test_invalid_stage_rejected():
    with pytest.raises(ValueError):
        create_stage("invalid-stage")


def test_negative_tokens_rejected():
    started = create_stage("plan")

    with pytest.raises(ValueError):
        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            "passed",
            input_tokens=-1,
        )


def test_unknown_cost_cannot_have_amount():
    started = create_stage("implement")

    with pytest.raises(ValueError):
        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            "passed",
            cost_usd="0.01",
            cost_status="unknown",
        )
