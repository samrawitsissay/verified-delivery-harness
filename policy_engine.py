from datetime import date, datetime


CHANGE_ORDER_ID = "CHG-V9CPRH"

CHANGE_ORDER_START = date(2026, 11, 15)
CHANGE_ORDER_END = date(2026, 12, 31)

ORIGINAL_POLICY = {
    "version": "1",
    "return_window_days": 30,
    "approval_threshold": 250.00,
    "late_return_start_day": 31,
    "late_return_end_day": 60,
    "label_fee": 8.00,
    "incomplete_return_deduction": 0.15,
    "late_credit_bonus": 0.00,
}

UPDATED_POLICY = {
    "version": "2",
    "change_order_id": CHANGE_ORDER_ID,
    "return_window_days": 45,
    "approval_threshold": 150.00,
    "late_return_start_day": 46,
    "late_return_end_day": 60,
    "label_fee": 8.00,
    "incomplete_return_deduction": 0.15,
    "late_credit_bonus": 0.10,
}


def parse_date(value):
    """Convert an ISO date or datetime string into a date."""

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    if not isinstance(value, str):
        raise ValueError("Date must be a date, datetime, or ISO string")

    return date.fromisoformat(value[:10])


def get_policy(delivery_date):
    """
    Select the policy applicable to an order.

    The change order applies only to orders delivered
    from November 15 through December 31, 2026.
    """

    delivered = parse_date(delivery_date)

    if CHANGE_ORDER_START <= delivered <= CHANGE_ORDER_END:
        return UPDATED_POLICY.copy()

    return ORIGINAL_POLICY.copy()


def calculate_days_since_delivery(delivery_date, return_date):
    """Calculate elapsed calendar days. Delivery day is day zero."""

    delivered = parse_date(delivery_date)
    returned = parse_date(return_date)

    if returned < delivered:
        raise ValueError("Return date cannot precede delivery date")

    return (returned - delivered).days


def requires_approval(amount, policy):
    """Check whether a refund or credit requires approval."""

    if amount < 0:
        raise ValueError("Amount cannot be negative")

    return amount > policy["approval_threshold"]
