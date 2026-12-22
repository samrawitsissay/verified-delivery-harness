from larkspur_policy import evaluate_box_request, can_close_ticket


def handle_customer_request(payload: dict) -> dict:
    """Evaluate a Larkspur customer request without bypassing policy."""

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")

    decision = evaluate_box_request(
        request_type=payload.get("request_type", ""),
        photo_provided=payload.get("photo_provided", False),
        meal_price=payload.get("meal_price"),
        store_credit_amount=payload.get("store_credit_amount"),
    )

    return {
        "status": decision["status"],
        "action": decision["action"],
        "decision": decision,
        "ticket_closable": False,
    }


def evaluate_ticket_closure(
    kitchen_action_required=False,
    kitchen_action_complete=False,
    accounts_action_required=False,
    accounts_action_complete=False,
) -> dict:
    """Allow closure only after all required actions are complete."""

    allowed = can_close_ticket(
        kitchen_action_required=kitchen_action_required,
        kitchen_action_complete=kitchen_action_complete,
        accounts_action_required=accounts_action_required,
        accounts_action_complete=accounts_action_complete,
    )

    return {"ticket_closable": allowed}
