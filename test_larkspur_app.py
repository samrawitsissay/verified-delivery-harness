from larkspur_app import handle_customer_request, evaluate_ticket_closure


def test_missing_meal_without_price_does_not_move_money():
    result = handle_customer_request({
        "request_type": "missing_meal"
    })
    assert result["status"] == "needs_accounts"
    assert result["decision"]["move_money"] is False


def test_spoiled_meal_without_photo_does_not_move_money():
    result = handle_customer_request({
        "request_type": "spoiled_meal",
        "photo_provided": False
    })
    assert result["status"] == "awaiting_evidence"
    assert result["decision"]["move_money"] is False


def test_unknown_cancellation_policy_requires_human_review():
    result = handle_customer_request({
        "request_type": "cancellation"
    })
    assert result["status"] == "needs_human_review"
    assert result["decision"]["move_money"] is False


def test_ticket_cannot_close_before_kitchen_action():
    result = evaluate_ticket_closure(
        kitchen_action_required=True,
        kitchen_action_complete=False
    )
    assert result["ticket_closable"] is False


def test_ticket_closes_after_all_required_actions():
    result = evaluate_ticket_closure(
        kitchen_action_required=True,
        kitchen_action_complete=True,
        accounts_action_required=True,
        accounts_action_complete=True
    )
    assert result["ticket_closable"] is True
