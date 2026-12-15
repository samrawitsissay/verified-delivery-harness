
import asyncio

from mcp import Client
from main import mcp


async def main():
    async with Client(mcp) as client:

        # Test 1: Submit a new product order
        print("\n===== TEST 1: SUBMIT ORDER =====")

        order = await client.call_tool(
            "submit_order",
            {
                "order_id": "test-order-001",
                "run_id": "test-run-001",
                "kind": "new_product",
                "client_name": "Test Client",
                "request_text": "Build a simple appointment booking application.",
                "world": {},
                "virtual_now": "2026-12-14T12:00:00Z"
            }
        )

        print(order)

        # Test 2: Retrieve the order status
        print("\n===== TEST 2: ORDER STATUS =====")

        status = await client.call_tool(
            "order_status",
            {
                "order_id": "test-order-001"
            }
        )

        print(status)

        # Test 3: Submit the same order again
        print("\n===== TEST 3: DUPLICATE ORDER =====")

        duplicate = await client.call_tool(
            "submit_order",
            {
                "order_id": "test-order-001",
                "run_id": "test-run-001",
                "kind": "new_product",
                "client_name": "Test Client",
                "request_text": "Build a different application.",
                "world": {},
                "virtual_now": "2026-12-14T12:00:00Z"
            }
        )

        print(duplicate)


if __name__ == "__main__":
    asyncio.run(main())
