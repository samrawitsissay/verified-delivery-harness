import pytest

from stage_runner import run_model_stage


def test_model_execution_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("MODEL_EXECUTION_ENABLED", raising=False)

    with pytest.raises(RuntimeError, match="Model execution is disabled"):
        run_model_stage("analyse", "test context")


def test_model_execution_rejects_false(monkeypatch):
    monkeypatch.setenv("MODEL_EXECUTION_ENABLED", "false")

    with pytest.raises(RuntimeError, match="Model execution is disabled"):
        run_model_stage("analyse", "test context")
from stage_runner import execute_recorded_stage


def test_disabled_execution_does_not_access_database(monkeypatch):
    monkeypatch.delenv("MODEL_EXECUTION_ENABLED", raising=False)

    def forbidden_database_access():
        raise AssertionError("Database must not be accessed.")

    with pytest.raises(RuntimeError, match="No stage or budget reservation was created"):
        execute_recorded_stage(
            forbidden_database_access,
            "test-run",
            "test-order",
            "test-product",
            "analyse",
            "test context",
            "0.01",
        )
