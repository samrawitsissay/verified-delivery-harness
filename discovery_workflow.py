import asyncio
import hashlib
from main import get_connection, call_factory_tool


QUESTIONS = [
    (
        "roisin",
        "For a customer requesting a skip of one scheduled box, "
        "what exact steps should customer care follow? Include "
        "any deadline and billing consequences."
    ),
    (
        "roisin",
        "For a customer requesting a subscription pause, what exact "
        "steps should customer care follow? Include when the pause "
        "starts and ends and any billing consequences."
    ),
    (
        "roisin",
        "For a customer requesting cancellation, what exact steps "
        "should customer care follow? Include cancellation timing "
        "and any billing or refund consequences."
    ),
    (
        "roisin",
        "What exact conditions must be satisfied before customer care "
        "can close a ticket involving a kitchen or accounts action?"
    ),
    (
        "aoife",
        "How do skips, pauses and cancellations affect customer "
        "charges, refunds and future box payments?"
    )
]


async def main():
    run_id = "01a29cf9-7a9e-76df-af73-90b4e1454b98"
    order_id = "larkspur-order-1"

    with get_connection() as connection:
        row = connection.execute("""
            SELECT *
            FROM orders
            WHERE run_id = ? AND order_id = ?
        """, (run_id, order_id)).fetchone()

    if not row:
        raise SystemExit("Larkspur order not found.")

    order = dict(row)

    for persona_id, question in QUESTIONS:
        raw_id = run_id + order_id + persona_id + question
        message_id = hashlib.sha256(raw_id.encode()).hexdigest()

        with get_connection() as connection:
            existing = connection.execute("""
                SELECT message_id
                FROM discovery_messages
                WHERE message_id = ?
            """, (message_id,)).fetchone()

        if existing:
            print(f"SKIPPED already asked: {persona_id}")
            continue

        result = await call_factory_tool(
            order,
            "ask_person",
            {"persona_id": persona_id, "question": question}
        )

        if not result.get("ok"):
            print(f"ERROR asking {persona_id}: {result}")
            continue

        answer = result.get("data", {}).get("reply", "")

        with get_connection() as connection:
            connection.execute("""
                INSERT INTO discovery_messages
                    (message_id, run_id, order_id, persona_id, question, answer)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (message_id) DO NOTHING
            """, (
                message_id,
                run_id,
                order_id,
                persona_id,
                question,
                answer
            ))

        print(f"\n{persona_id.upper()}: {answer}")


if __name__ == "__main__":
    asyncio.run(main())
