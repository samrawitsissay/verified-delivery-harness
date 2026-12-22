from typing import Any

from groq_client import groq_chat_completion


VALID_STAGES = {"analyse", "plan", "implement", "evaluate"}

STAGE_INSTRUCTIONS = {
    "analyse": (
        "Analyse the supplied product requirements. "
        "Identify confirmed facts, unknowns, risks, and constraints."
    ),
    "plan": (
        "Create an implementation plan based only on the supplied "
        "analysis and requirements. Identify files and tests needed."
    ),
    "implement": (
        "Propose implementation changes. Return proposed code as text. "
        "Do not execute commands or claim that code was applied."
    ),
    "evaluate": (
        "Evaluate the supplied implementation evidence against the "
        "provided requirements. Identify failures and missing evidence."
    ),
}


def run_model_stage(
    stage: str,
    context: str,
    model: str | None = None,
) -> dict[str, Any]:
    if stage not in VALID_STAGES:
        raise ValueError(f"Invalid stage: {stage}")

    if not isinstance(context, str) or not context.strip():
        raise ValueError("Stage context cannot be empty.")

    messages = [
        {"role": "system", "content": STAGE_INSTRUCTIONS[stage]},
        {"role": "user", "content": context},
    ]

    import os

    if os.getenv("MODEL_EXECUTION_ENABLED", "false").lower() != "true":
        raise RuntimeError(
            "Model execution is disabled. Set MODEL_EXECUTION_ENABLED=true "
            "only after budget and release safeguards are verified."
        )

    response = groq_chat_completion(messages)
    choices = response.get("choices", [])

    if not choices:
        raise RuntimeError("Model returned no choices.")

    message = choices[0].get("message", {})
    content = message.get("content")

    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Model returned empty stage output.")

    usage = response.get("usage", {})

    return {
        "stage": stage,
        "model": response.get("model", model or "unknown"),
        "output": content,
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "cost_status": "unknown",
        "cost_usd": None,
    }


def execute_recorded_stage(
    get_connection,
    run_id: str,
    order_id: str,
    product_id: str,
    stage: str,
    context: str,
    estimated_cost_usd: str,
    harness: str = "groq",
    model: str | None = None,
    maximum_stages: int = 4,
) -> dict[str, Any]:
    import os

    if os.getenv("MODEL_EXECUTION_ENABLED", "false").lower() != "true":
        raise RuntimeError(
            "Model execution is disabled. No stage or budget reservation was created."
        )

    from build_pipeline import start_stage, finish_stage
    from stage_guard import check_stage_permission, enforce_stage_limit
    from budget_guard import reserve_stage_budget
    from budget_approval import request_budget_increase_for_stage

    check_stage_permission(run_id)

    with get_connection() as connection:
        row = connection.execute("""
            SELECT COUNT(*) AS total
            FROM build_stage_runs
            WHERE run_id = ?
        """, (run_id,)).fetchone()

    enforce_stage_limit(row["total"], maximum_stages)

    started = start_stage(
        get_connection,
        run_id,
        order_id,
        product_id,
        stage,
        harness=harness,
        model=model,
    )

    try:
        reservation = reserve_stage_budget(
            get_connection,
            run_id,
            started["stage_run_id"],
            estimated_cost_usd,
        )
    except Exception as exc:
        approval_request = None

        if "exceeds remaining budget" in str(exc).lower():
            try:
                approval_request = request_budget_increase_for_stage(
                    get_connection,
                    run_id,
                    started["stage_run_id"],
                    estimated_cost_usd,
                )
            except Exception as approval_error:
                print(
                    "Could not create budget approval request:",
                    approval_error,
                )

        error_message = f"Budget reservation failed: {str(exc)[:1400]}"
        if approval_request:
            error_message += (
                f" Pending approval request: "
                f"{approval_request['request_id']}"
            )

        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            outcome="blocked",
            cost_usd="0",
            cost_status="known",
            error=error_message[:1800],
        )
        raise

    reservation_id = reservation["reservation_id"]

    try:
        result = run_model_stage(stage, context, model=model)

        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            outcome="completed",
            input_tokens=result["input_tokens"],
            output_tokens=result["output_tokens"],
            cost_status="unknown",
            reservation_id=reservation_id,
        )

        result["stage_run_id"] = started["stage_run_id"]
        result["outcome"] = "completed"
        result["reservation_id"] = reservation_id
        result["reservation_status"] = "reserved"
        return result

    except Exception as exc:
        finish_stage(
            get_connection,
            started["stage_run_id"],
            started["started_clock"],
            outcome="failed",
            cost_status="unknown",
            error=str(exc)[:2000],
            reservation_id=reservation_id,
        )
        raise
