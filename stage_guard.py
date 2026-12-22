import os


def check_stage_permission(run_id: str) -> None:
    """Reject model execution when the global or run-level guard is active."""

    if os.getenv("MODEL_EXECUTION_ENABLED", "false").lower() != "true":
        raise PermissionError(
            "Model execution is disabled. Explicit opt-in is required."
        )

    if os.getenv("MODEL_KILL_SWITCH", "false").lower() == "true":
        raise PermissionError("Model execution disabled by kill switch.")

    blocked_runs = {
        item.strip()
        for item in os.getenv("BLOCKED_MODEL_RUNS", "").split(",")
        if item.strip()
    }

    if run_id in blocked_runs:
        raise PermissionError(
            f"Model execution disabled for run {run_id}."
        )


def enforce_stage_limit(stage_count: int, maximum: int = 4) -> None:
    if maximum < 1:
        raise ValueError("Stage limit must be at least 1.")

    if stage_count >= maximum:
        raise PermissionError(
            f"Stage limit reached: {stage_count}/{maximum}."
        )
