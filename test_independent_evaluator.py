import uuid

from acceptance_store import (
    save_acceptance_check,
    get_acceptance_checks_for_evaluator,
)
from stage_access import get_stage_acceptance_checks
from independent_evaluator import evaluate_release
import pytest


def test_builder_cannot_access_hidden_checks():
    with pytest.raises(PermissionError):
        get_stage_acceptance_checks(
            "implement",
            "test-run",
            "test-product",
        )


def test_evaluator_can_access_checks():
    suffix = str(uuid.uuid4())
    run_id = "automated-evaluator-run-" + suffix
    product_id = "automated-evaluator-product-" + suffix

    save_acceptance_check(
        run_id,
        product_id,
        "Test requirement",
        "assertion",
        {"expected": True},
    )

    checks = get_stage_acceptance_checks(
        "evaluate",
        run_id,
        product_id,
    )

    assert len(checks) == 1


def test_failed_mandatory_check_blocks_release():
    run_id = "mandatory-failure-run"
    product_id = "mandatory-failure-product"

    check_id = save_acceptance_check(
        run_id,
        product_id,
        "Mandatory requirement",
        "assertion",
        {"approved": True},
        mandatory=True,
    )

    result = evaluate_release(
        run_id,
        product_id,
        {check_id: {"approved": False}},
    )

    assert result["outcome"] == "failed"


def test_missing_checks_block_release():
    result = evaluate_release(
        "empty-evaluator-run",
        "empty-evaluator-product",
        {},
    )

    assert result["outcome"] == "blocked"
