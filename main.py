import hashlib
import hmac
import os
import time
import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any
import threading
import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server import MCPServer
import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
# --------------------------------------------------
# 1. Server configuration
# --------------------------------------------------

mcp = MCPServer(
    "verified-delivery-harness",
    version="0.1.0",
    instructions="A software delivery harness implementing Factory contract v1."
)

# --------------------------------------------------
# World MCP connection helper
# --------------------------------------------------

async def call_world_tool(
    mcp_url: str,
    token: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call a tool on the Sim Hours world MCP server."""

    if not mcp_url or not token:
        raise ValueError("World MCP URL and token are required")

    headers = {
        "Authorization": f"Bearer {token}"
    }

    async with httpx2.AsyncClient(
        headers=headers,
        timeout=30.0
    ) as http_client:

        async with streamable_http_client(
            mcp_url,
            http_client=http_client
        ) as (read_stream, write_stream):

            async with ClientSession(
                read_stream,
                write_stream
            ) as session:

                await session.initialize()

                result = await session.call_tool(
                    tool_name,
                    arguments or {}
                )

                if result.is_error:
                    raise RuntimeError(
                        f"World tool '{tool_name}' failed: {result.content}"
                    )

                if result.structured_content is not None:
                    return result.structured_content

                text_parts = [
                    item.text
                    for item in result.content
                    if hasattr(item, "text")
                ]

                if len(text_parts) == 1:
                    try:
                        return json.loads(text_parts[0])
                    except json.JSONDecodeError:
                        return {"text": text_parts[0]}

                return {"content": text_parts}
# --------------------------------------------------
# 2. Persistent order storage
# --------------------------------------------------

DATABASE_PATH = Path(__file__).with_name("harness.db")


def get_connection():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection



def update_order_status(
    order_id: str,
    state: str,
    stage: str,
    note: str,
    release: dict[str, Any] | None = None
) -> None:
    """Update the processing status of an order."""

    with get_connection() as connection:
        connection.execute("""
            UPDATE orders
            SET state = ?,
                stage = ?,
                note = ?,
                release_json = ?
            WHERE order_id = ?
        """, (
            state,
            stage,
            note,
            json.dumps(release) if release is not None else None,
            order_id
        ))


def initialize_database():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                client_name TEXT NOT NULL,
                request_text TEXT NOT NULL,
                state TEXT NOT NULL,
                stage TEXT NOT NULL,
                note TEXT NOT NULL,
                release_json TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
                
        existing_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(orders)")
        }

        new_columns = {
            "world_json": "TEXT",
            "virtual_now": "TEXT",
            "model_gateway_json": "TEXT"
        }

        for column_name, column_type in new_columns.items():
            if column_name not in existing_columns:
                connection.execute(
                    f"ALTER TABLE orders ADD COLUMN {column_name} {column_type}"
                )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS deliveries (
                request_id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                virtual_now TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                served_by_version TEXT,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)



initialize_database()


# --------------------------------------------------
# 3. Tool: describe
# --------------------------------------------------

@mcp.tool()
def describe() -> dict:
    """Describe this harness to Sim Hours."""

    return {
        "contract_version": "1",
        "name": "Verified Delivery Harness",
        "version": "0.1.0",
       "repo_url": "https://github.com/samrawitsissay/verified-delivery-harness",
        "harnesses": [],
        "models": []
    }


# --------------------------------------------------
# 4. Tool: submit_order
# --------------------------------------------------

@mcp.tool()
def submit_order(
    order_id: str,
    run_id: str,
    kind: str,
    client_name: str,
    request_text: str,
    world: dict[str, Any],
    virtual_now: str,
    product_id: str = "",
    model_gateway: dict[str, Any] | None = None
) -> dict:
    """
    Accept a new product order or a change order.

    Repeated order IDs are treated as the same order.
    """

    if kind not in ("new_product", "change"):
        raise ValueError("kind must be 'new_product' or 'change'")

    if not order_id or not run_id or not client_name or not request_text:
        raise ValueError("Required order information is missing")

    if kind == "change" and not product_id:
        raise ValueError("A change order requires an existing product_id")

    # A new product receives an internal product ID.
    if kind == "new_product":
        product_id = f"product-{order_id}"

    with get_connection() as connection:

        existing = connection.execute(
            "SELECT product_id FROM orders WHERE order_id = ?",
            (order_id,)
        ).fetchone()

        # Do not create a second order for a repeated order ID.
        if existing:
            return {
                "accepted": True,
                "product_id": existing["product_id"],
                "message": "This order was already accepted."
            }

        connection.execute("""
            INSERT INTO orders (
                order_id,
                product_id,
                run_id,
                kind,
                client_name,
                request_text,
                state,
                stage,
                note,
                world_json,
                virtual_now,
                model_gateway_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id,
            product_id,
            run_id,
            kind,
            client_name,
            request_text,
            "queued",
            "queued",
            "Order accepted and waiting for processing.",
            json.dumps(world),
            virtual_now,
            json.dumps(model_gateway) if model_gateway is not None else None
        ))
    return {
        "accepted": True,
        "product_id": product_id,
        "message": "Order accepted and queued for processing."
    }


# --------------------------------------------------
# 5. Tool: order_status
# --------------------------------------------------

@mcp.tool()
def order_status(order_id: str) -> dict:
    """Return the current status of an accepted order."""

    with get_connection() as connection:
        order = connection.execute(
            "SELECT * FROM orders WHERE order_id = ?",
            (order_id,)
        ).fetchone()

    if order is None:
        return {
            "order_id": order_id,
            "state": "failed",
            "stage": "not_found",
            "note": "No order with this ID was found.",
            "release": None
        }

    release = None

    if order["release_json"]:
        release = json.loads(order["release_json"])

    return {
        "order_id": order["order_id"],
        "state": order["state"],
        "stage": order["stage"],
        "note": order["note"],
        "release": release
    }



@mcp.tool()
def deliver(
    product_id: str,
    request_id: str,
    kind: str,
    virtual_now: str,
    payload: dict[str, Any]
) -> dict:
    """Receive a delivery with atomic duplicate protection."""

    if not product_id or not request_id or not kind:
        raise ValueError("product_id, request_id and kind are required")

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")

    payload_json = json.dumps(payload, sort_keys=True)

    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")

        existing = connection.execute(
            "SELECT * FROM deliveries WHERE request_id = ?",
            (request_id,)
        ).fetchone()

        if existing:
            return {
                "request_id": existing["request_id"],
                "status": existing["status"],
                "served_by_version": existing["served_by_version"],
                "summary": existing["summary"]
            }

        product = connection.execute(
            """
            SELECT product_id
            FROM orders
            WHERE product_id = ?
            LIMIT 1
            """,
            (product_id,)
        ).fetchone()

        if product is None:
            status = "rejected"
            served_by_version = None
            summary = "Unknown product. No delivery was processed."
        else:
            status = "deferred"
            served_by_version = None
            summary = (
                "Delivery recorded, but no released application "
                "is available for this product yet."
            )

        connection.execute("""
            INSERT INTO deliveries (
                request_id,
                product_id,
                kind,
                virtual_now,
                payload_json,
                status,
                served_by_version,
                summary
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request_id,
            product_id,
            kind,
            virtual_now,
            payload_json,
            status,
            served_by_version,
            summary
        ))

    return {
        "request_id": request_id,
        "status": status,
        "served_by_version": served_by_version,
        "summary": summary
    }
# --------------------------------------------------
# 6. Factory v1 request authentication
# --------------------------------------------------

class RegistrationAuthMiddleware:
    """Validate Sim Hours bearer authentication and HMAC signatures."""

    def __init__(self, app):
        self.app = app
        self.secret = os.getenv("SIMHOURS_REGISTRATION_SECRET")
        self.max_clock_skew = int(
            os.getenv("SIMHOURS_MAX_CLOCK_SKEW", "300")
        )
        self.max_body_size = 4 * 1024 * 1024

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {
            key.lower(): value
            for key, value in scope.get("headers", [])
        }

        def reject(status, message):
            async def response():
                body = json.dumps({"error": message}).encode()
                await send({
                    "type": "http.response.start",
                    "status": status,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                })
                await send({
                    "type": "http.response.body",
                    "body": body,
                })
            return response()

        if not self.secret:
            await reject(503, "Registration secret is not configured")
            return

        authorization = headers.get(b"authorization", b"").decode(
            "latin-1"
        )

        if not hmac.compare_digest(
            authorization,
            f"Bearer {self.secret}"
        ):
            await reject(401, "Invalid bearer token")
            return

        signature_header = headers.get(
            b"x-simhours-signature", b""
        ).decode("latin-1")

        try:
            parts = dict(
                item.split("=", 1)
                for item in signature_header.split(",")
            )
            timestamp_text = parts["t"]
            supplied_signature = parts["v1"]

            if not timestamp_text.isdigit():
                raise ValueError("Invalid timestamp")

            timestamp = int(timestamp_text)

            if len(supplied_signature) != 64:
                raise ValueError("Invalid signature length")

            int(supplied_signature, 16)

        except (ValueError, KeyError):
            await reject(401, "Invalid signature header")
            return

        if abs(time.time() - timestamp) > self.max_clock_skew:
            await reject(401, "Request timestamp expired")
            return

        body = bytearray()

        while True:
            message = await receive()

            if message["type"] == "http.disconnect":
                return

            if message["type"] != "http.request":
                continue

            body.extend(message.get("body", b""))

            if len(body) > self.max_body_size:
                await reject(413, "Request body too large")
                return

            if not message.get("more_body", False):
                break

        signed_content = timestamp_text.encode() + b"." + bytes(body)

        expected_signature = hmac.new(
            self.secret.encode(),
            signed_content,
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            expected_signature,
            supplied_signature.lower()
        ):
            await reject(401, "Invalid request signature")
            return

        # Replay the original request body to the MCP application.
        body_sent = False

        async def replay_receive():
            nonlocal body_sent

            if not body_sent:
                body_sent = True
                return {
                    "type": "http.request",
                    "body": bytes(body),
                    "more_body": False,
                }

            return await receive()

        await self.app(scope, replay_receive, send)
# --------------------------------------------------
# 6. Start the MCP server
# --------------------------------------------------

if __name__ == "__main__":
    app = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1:*",
                "localhost:*",
                "lucky-comics-reply.loca.lt",
                "lucky-comics-reply.loca.lt:*",
            ],
            allowed_origins=[
                "http://127.0.0.1:*",
                "http://localhost:*",
                "https://lucky-comics-reply.loca.lt",
            ],
        ),
        host="127.0.0.1",
    )
    app = RegistrationAuthMiddleware(app)
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
    )