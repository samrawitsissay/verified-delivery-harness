from larkspur_policy import evaluate_box_request, can_close_ticket


def test_missing_meal_refunds_card_at_meal_price():
    result = evaluate_box_request("missing_meal", meal_price="12.50")
    assert result["action"] == "refund_original_card"
    assert result["refund_amount"] == "12.50"
    assert result["move_money"] is True


def test_spoiled_meal_without_photo_does_not_move_money():
    result = evaluate_box_request("spoiled_meal", photo_provided=False)
    assert result["status"] == "awaiting_evidence"
    assert result["move_money"] is False


def test_spoiled_meal_requires_accounts_confirmation():
    result = evaluate_box_request("spoiled_meal", photo_provided=True)
    assert result["status"] == "needs_accounts"
    assert result["move_money"] is False


def test_unresolved_request_requires_human_review():
    result = evaluate_box_request("skip")
    assert result["status"] == "needs_human_review"
    assert result["move_money"] is False


def test_ticket_cannot_close_while_kitchen_action_pending():
    assert can_close_ticket(
        kitchen_action_required=True,
        kitchen_action_complete=False
    ) is False


def test_ticket_cannot_close_while_accounts_action_pending():
    assert can_close_ticket(
        accounts_action_required=True,
        accounts_action_complete=False
    ) is False


def test_ticket_can_close_after_required_actions_complete():
    assert can_close_ticket(
        kitchen_action_required=True,
        kitchen_action_complete=True,
        accounts_action_required=True,
        accounts_action_complete=True
    ) is True
