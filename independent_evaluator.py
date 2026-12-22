from stage_access import get_stage_acceptance_checks


def evaluate_release(
    run_id,
    product_id,
    evidence,
):
    if not isinstance(evidence, dict):
        raise ValueError("Evidence must be a dictionary.")

    checks = get_stage_acceptance_checks(
        "evaluate",
        run_id,
        product_id,
    )

    if not checks:
        return {
            "outcome": "blocked",
            "reason": "No independent acceptance checks exist.",
            "results": [],
        }

    results = []

    for check in checks:
        check_id = check["check_id"]
        check_type = check["check_type"]
        expected = check["expected_value"]

        actual = evidence.get(check_id)

        if check_type == "manual":
            passed = actual is True
        elif check_type in {"assertion", "health"}:
            passed = actual == expected
        else:
            passed = False

        results.append({
            "check_id": check_id,
            "description": check["description"],
            "mandatory": check["mandatory"],
            "passed": passed,
        })

    mandatory_failures = [
        result for result in results
        if result["mandatory"] and not result["passed"]
    ]

    return {
        "outcome": "passed" if not mandatory_failures else "failed",
        "reason": (
            "All mandatory acceptance checks passed."
            if not mandatory_failures
            else "One or more mandatory acceptance checks failed."
        ),
        "results": results,
    }
