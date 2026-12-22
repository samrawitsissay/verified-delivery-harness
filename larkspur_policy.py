from decimal import Decimal, InvalidOperation


UNRESOLVED_REQUESTS = {
    "skip",
    "pause",
    "cancellation",
    "address_change",
    "meal_swap",
}


def evaluate_box_request(
    request_type,
    photo_provided=False,
    meal_price=None,
    store_credit_amount=None,
):
    """Apply only confirmed Larkspur Pantry rules."""

    request_type = request_type.strip().lower().replace("-", "_")

    if request_type == "missing_meal":
        if meal_price is None:
            return {
                "status": "needs_accounts",
                "action": "confirm_missing_meal_price",
                "move_money": False,
            }

        try:
            amount = Decimal(str(meal_price))
        except (InvalidOperation, ValueError):
            raise ValueError("Invalid meal price.")

        if not amount.is_finite() or amount <= 0:
            raise ValueError("Meal price must be a positive amount.")

        return {
            "status": "approved",
            "action": "refund_original_card",
            "refund_amount": str(amount),
            "move_money": True,
        }

    if request_type == "spoiled_meal":
        if not photo_provided:
            return {
                "status": "awaiting_evidence",
                "action": "request_customer_photo",
                "move_money": False,
            }

        if store_credit_amount is None:
            return {
                "status": "needs_accounts",
                "action": "confirm_store_credit_amount",
                "move_money": False,
            }

        try:
            amount = Decimal(str(store_credit_amount))
        except (InvalidOperation, ValueError):
            raise ValueError("Invalid store credit amount.")

        if not amount.is_finite() or amount <= 0:
            raise ValueError("Store credit amount must be positive.")

        return {
            "status": "approved",
            "action": "issue_store_credit",
            "credit_amount": str(amount),
            "move_money": True,
        }

    if request_type in UNRESOLVED_REQUESTS:
        return {
            "status": "needs_human_review",
            "action": "do_not_apply_unconfirmed_policy",
            "move_money": False,
        }

    raise ValueError(f"Unsupported request type: {request_type}")


def can_close_ticket(
    kitchen_action_required=False,
    kitchen_action_complete=False,
    accounts_action_required=False,
    accounts_action_complete=False,
):
    """Prevent closure while required downstream actions remain incomplete."""

    return (
        (not kitchen_action_required or kitchen_action_complete)
        and
        (not accounts_action_required or accounts_action_complete)
    )
