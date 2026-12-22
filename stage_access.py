from acceptance_store import get_acceptance_checks_for_evaluator


def get_stage_acceptance_checks(
    stage,
    run_id,
    product_id,
):
    if stage != "evaluate":
        raise PermissionError(
            "Hidden acceptance checks are only available to the evaluator."
        )

    return get_acceptance_checks_for_evaluator(
        run_id,
        product_id,
    )
