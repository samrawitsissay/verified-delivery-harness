
import asyncio

from mcp import Client
from main import mcp


async def main():
    async with Client(mcp) as client:

        result = await client.call_tool(
            "describe",
            {}
        )

        print("DESCRIBE TOOL RESULT:")
        print(result)


if __name__ == "__main__":
    asyncio.run(main())
