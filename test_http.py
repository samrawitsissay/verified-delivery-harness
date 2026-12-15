
import asyncio

from mcp import Client


async def main():
    server_url = "https://lucky-comics-reply.loca.lt/mcp"

    async with Client(server_url) as client:

        print("\n===== HTTP CONNECTION SUCCESSFUL =====")

        # Check which tools the server exposes
        tools = await client.list_tools()

        print("\n===== AVAILABLE TOOLS =====")

        for tool in tools.tools:
            print("-", tool.name)

        # Call describe through HTTP
        print("\n===== DESCRIBE THROUGH HTTP =====")

        result = await client.call_tool("describe", {})

        print(result)


if __name__ == "__main__":
    asyncio.run(main())
