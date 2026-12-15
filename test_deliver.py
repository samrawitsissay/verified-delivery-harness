
import asyncio

from mcp import Client


async def main():
    server_url = "http://127.0.0.1:8000/mcp"

    async with Client(server_url) as client:

        # Test 1: Unknown product
        print("\n===== TEST 1: UNKNOWN PRODUCT =====")

        unknown = await client.call_tool(
            "deliver",
            {
                "product_id": "unknown-product",
                "request_id": "delivery-101",
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T12:00:00Z",
                "payload": {
                    "ticket_id": "ticket-001",
                    "message": "I need help with my order."
                }
            }
        )

        print(unknown)

        # Test 2: Create a product
        print("\n===== SETUP: CREATE PRODUCT =====")

        order = await client.call_tool(
            "submit_order",
            {
                "order_id": "delivery-test-order-101",
                "run_id": "delivery-test-run-101",
                "kind": "new_product",
                "client_name": "Delivery Test Client",
                "request_text": "Build a customer support application.",
                "world": {},
                "virtual_now": "2026-12-14T12:00:00Z"
            }
        )

        print(order)

        # Extract the product ID from the tool result
        import json

        product_data = json.loads(order.content[0].text)
        product_id = product_data["product_id"]

        # Test 3: Deliver to an accepted product
        print("\n===== TEST 2: ACCEPTED PRODUCT =====")

        first = await client.call_tool(
            "deliver",
            {
                "product_id": product_id,
                "request_id": "delivery-102",
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T12:00:00Z",
                "payload": {
                    "ticket_id": "ticket-002",
                    "message": "My package has not arrived."
                }
            }
        )

        print(first)

        # Test 4: Repeat the same request ID
        print("\n===== TEST 3: DUPLICATE DELIVERY =====")

        duplicate = await client.call_tool(
            "deliver",
            {
                "product_id": product_id,
                "request_id": "delivery-102",
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T12:00:00Z",
                "payload": {
                    "ticket_id": "ticket-002",
                    "message": "This is a different message."
                }
            }
        )

        print(duplicate)


if __name__ == "__main__":
    asyncio.run(main())
