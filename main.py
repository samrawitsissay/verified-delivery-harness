from release_gate import require_release_approval
from order_worker import process_queued_orders
import hashlib
import hmac
import os
import time
import asyncio
import json
import sqlite3
import psycopg
from psycopg.rows import dict_row
from pathlib import Path
from typing import Any,Mapping
import threading
from starlette.responses import JSONResponse
import httpx
import uvicorn

from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server import MCPServer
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

    async with httpx.AsyncClient(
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
            
def get_app_connection(order: Mapping[str, Any]) -> tuple[str, str]:
    """Get the live application connection from the stored order."""

    world = json.loads(order["world_json"] or "{}")

    mcp_url = world.get("mcp_url")
    app_token = world.get("app_token")

    if not mcp_url or not app_token:
        raise ValueError(
            "The order is missing its live application URL or app token."
        )

    if not order["release_json"]:
        raise ValueError("This product has no registered release.")

    return mcp_url, app_token

async def call_app_tool(
    order: Mapping[str, Any],
    tool_name: str,
    arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call a tool on the released Larkspur application."""

    mcp_url, app_token = get_app_connection(order)

    return await call_world_tool(
        mcp_url,
        app_token,
        tool_name,
        arguments or {}
    ) 
async def discover_app_tools(order: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Discover the tools exposed by the released application."""

    mcp_url, app_token = get_app_connection(order)

    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {app_token}"},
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
                result = await session.list_tools()

                return [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "input_schema": tool.inputSchema
                    }
                    for tool in result.tools
                ]              
# --------------------------------------------------
# 2. Persistent order storage
# --------------------------------------------------

DATABASE_PATH = Path(__file__).with_name("harness.db")


class DatabaseConnection:
    """Provide compatible SQL execution for SQLite and PostgreSQL."""

    def __init__(self, connection, is_postgres=False):
        self.connection = connection
        self.is_postgres = is_postgres

    def execute(self, sql, parameters=()):
        if self.is_postgres:
            sql = sql.replace("?", "%s")

        return self.connection.execute(sql, parameters)

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return self.connection.__exit__(
                exc_type, exc_value, traceback
            )
        finally:
            if not self.is_postgres:
                self.connection.close()


def get_connection():
    database_url = os.getenv("DATABASE_URL")

    if database_url:
        connection = psycopg.connect(
            database_url,
            row_factory=dict_row
        )
        return DatabaseConnection(connection, is_postgres=True)

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return DatabaseConnection(connection)
def store_webhook_event(
    webhook_id: str,
    event_type: str,
    body: dict[str, Any],
    event_id: str | None = None,
) -> bool:
    """Persist a Relay webhook once, using both available identities."""

    if not webhook_id:
        raise ValueError("Webhook is missing webhook_id")

    if not event_type:
        raise ValueError("Webhook is missing event type")

    body_json = json.dumps(body, ensure_ascii=False)

    with get_connection() as connection:
        result = connection.execute(
            """
            INSERT INTO webhook_events (
                webhook_id,
                event_type,
                body_json,
                event_id
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (webhook_id, event_type, body_json, event_id),
        )

        return result.rowcount == 1
def update_order_status(
    order_id: str,
    run_id: str,
    state: str,
    stage: str,
    note: str,
    release: dict[str, Any] | None = None
) -> None:
    """Update an order without crossing runs or erasing its release."""

    release_json = (
        json.dumps(release)
        if release is not None
        else None
    )

    with get_connection() as connection:
        connection.execute(
            """
            UPDATE orders
            SET state = ?,
                stage = ?,
                note = ?,
                release_json = COALESCE(?, release_json)
            WHERE order_id = ? AND run_id = ?
            """,
            (
                state,
                stage,
                note,
                release_json,
                order_id,
                run_id
            )
        )


def initialize_discovery_tables(connection):
    """Create persistent storage for discovery and product specifications."""

    connection.execute("""
        CREATE TABLE IF NOT EXISTS discovery_messages (
            message_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            persona_id TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS product_molds (
            mold_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            mold_json TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (run_id, order_id, version)
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS build_stage_runs (
            stage_run_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            harness TEXT,
            model TEXT,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd TEXT NOT NULL DEFAULT '0',
            cost_status TEXT NOT NULL DEFAULT 'unknown',
            started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            duration_ms INTEGER,
            outcome TEXT NOT NULL DEFAULT 'running',
            commit_sha TEXT,
            error TEXT
        )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_build_stage_runs_order
        ON build_stage_runs(run_id, order_id, stage)
    """)


def initialize_database():
    if os.getenv("DATABASE_URL"):
        with get_connection() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    request_text TEXT NOT NULL,
                    state TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    note TEXT NOT NULL,
                    release_json TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    world_json TEXT,
                    virtual_now TEXT,
                    model_gateway_json TEXT,
                    response_json TEXT,
                    PRIMARY KEY (run_id, order_id)
                )
            """)

            connection.execute("""
                ALTER TABLE orders
                ADD COLUMN IF NOT EXISTS world_json TEXT
            """)
            connection.execute("""
                ALTER TABLE orders
                ADD COLUMN IF NOT EXISTS virtual_now TEXT
            """)
            connection.execute("""
                ALTER TABLE orders
                ADD COLUMN IF NOT EXISTS model_gateway_json TEXT
            """)
            connection.execute("""
                ALTER TABLE orders
                ADD COLUMN IF NOT EXISTS response_json TEXT
            """)

            connection.execute("""
                CREATE TABLE IF NOT EXISTS webhook_events (
                    webhook_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    body_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'received',
                    result_json TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    event_id TEXT
                )
            """)

            connection.execute("""
                ALTER TABLE webhook_events
                ADD COLUMN IF NOT EXISTS event_id TEXT
            """)

            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS
                idx_webhook_events_event_identity
                ON webhook_events(event_type, event_id)
                WHERE event_id IS NOT NULL
            """)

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
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

            initialize_discovery_tables(connection)

            connection.execute("""
                ALTER TABLE build_stage_runs
                ADD COLUMN IF NOT EXISTS cost_status
                TEXT NOT NULL DEFAULT 'unknown'
            """)

        return

    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                client_name TEXT NOT NULL,
                request_text TEXT NOT NULL,
                state TEXT NOT NULL,
                stage TEXT NOT NULL,
                note TEXT NOT NULL,
                release_json TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (run_id, order_id)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS webhook_events (
                webhook_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                body_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'received',
                result_json TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        existing_webhook_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(webhook_events)"
            )
        }

        if "event_id" not in existing_webhook_columns:
            connection.execute(
                "ALTER TABLE webhook_events ADD COLUMN event_id TEXT"
            )

        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_webhook_events_event_identity
            ON webhook_events(event_type, event_id)
            WHERE event_id IS NOT NULL
        """)
                
        existing_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(orders)")
        }

        new_columns = {
            "world_json": "TEXT",
            "virtual_now": "TEXT",
            "model_gateway_json": "TEXT",
            "response_json": "TEXT"
        }

        for column_name, column_type in new_columns.items():
            if column_name not in existing_columns:
                connection.execute(
                    f"ALTER TABLE orders ADD COLUMN {column_name} {column_type}"
                )
        primary_keys = [
            row["name"]
            for row in connection.execute("PRAGMA table_info(orders)")
            if row["pk"]
        ]

        if primary_keys == ["order_id"]:
            connection.execute("""
                CREATE TABLE orders_new (
                    order_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    request_text TEXT NOT NULL,
                    state TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    note TEXT NOT NULL,
                    release_json TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    world_json TEXT,
                    virtual_now TEXT,
                    model_gateway_json TEXT,
                    response_json TEXT,
                    PRIMARY KEY (run_id, order_id)
                )
            """)

            connection.execute("""
                INSERT INTO orders_new
                SELECT order_id, product_id, run_id, kind,
                       client_name, request_text, state, stage,
                       note, release_json, created_at, world_json,
                       virtual_now, model_gateway_json, response_json
                FROM orders
            """)

            connection.execute("DROP TABLE orders")
            connection.execute("ALTER TABLE orders_new RENAME TO orders")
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

        initialize_discovery_tables(connection)

        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(build_stage_runs)"
            )
        }

        if "cost_status" not in columns:
            connection.execute("""
                ALTER TABLE build_stage_runs
                ADD COLUMN cost_status TEXT NOT NULL DEFAULT 'unknown'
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
    """Accept an order, using run-scoped duplicate protection."""

    if kind not in ("new_product", "change"):
        raise ValueError("kind must be 'new_product' or 'change'")

    if not order_id or not run_id or not client_name or not request_text:
        raise ValueError("Required order information is missing")

    if kind == "change" and not product_id:
        raise ValueError("A change order requires an existing product_id")

    if kind == "new_product":
        product_id = f"product-{run_id}-{order_id}"

    with get_connection() as connection:
        existing = connection.execute(
            """
            SELECT product_id, response_json
            FROM orders
            WHERE order_id = ? AND run_id = ?
            """,
            (order_id, run_id)
        ).fetchone()

        if existing:
            if existing["response_json"]:
                return json.loads(existing["response_json"])

            response = {
                "accepted": True,
                "product_id": existing["product_id"],
                "message": "Order accepted and queued for processing."
            }

            connection.execute(
                """
                UPDATE orders
                SET response_json = ?
                WHERE order_id = ? AND run_id = ?
                """,
                (json.dumps(response), order_id, run_id)
            )
            return response

        response = {
            "accepted": True,
            "product_id": product_id,
            "message": "Order accepted and queued for processing."
        }

        connection.execute(
            """
            INSERT INTO orders (
                order_id, product_id, run_id, kind,
                client_name, request_text, state, stage,
                note, world_json, virtual_now,
                model_gateway_json, response_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (run_id, order_id) DO NOTHING
            """,
            (
                order_id, product_id, run_id, kind,
                client_name, request_text, "queued", "queued",
                "Order accepted and waiting for processing.",
                json.dumps(world),
                virtual_now,
                json.dumps(model_gateway) if model_gateway is not None else None,
                json.dumps(response)
            )
        )
        saved_order = connection.execute(
            """
            SELECT response_json
            FROM orders
            WHERE order_id = ? AND run_id = ?
            """,
            (order_id, run_id)
        ).fetchone()

        if saved_order and saved_order["response_json"]:
            response = json.loads(saved_order["response_json"])
    return response

# --------------------------------------------------
# 5. Tool: order_status
# --------------------------------------------------


@mcp.tool()
def order_status(order_id: str) -> dict:
    """Return the current status of an accepted order."""

    with get_connection() as connection:
        order = connection.execute(
            "SELECT * FROM orders WHERE order_id = ? ORDER BY created_at DESC, run_id DESC, order_id DESC LIMIT 1",
            (order_id,)
        ).fetchone()

    if order is None:
        return {
            "order_id": order_id,
            "state": "failed",
            "stage": "not_found",
            "note": "No order with this ID was found."
        }

    result = {
        "order_id": order["order_id"],
        "state": order["state"],
        "stage": order["stage"],
        "note": order["note"]
    }

    if order["release_json"]:
        release_data = json.loads(order["release_json"])

        if isinstance(release_data, dict):
            version = release_data.get("version")
        else:
            version = release_data

        if isinstance(version, str) and version:
            result["release"] = version

    return result


# --------------------------------------------------
# Factory v1: Release and live-change registration
# --------------------------------------------------

def get_order_for_factory(order_id: str) -> Mapping[str, Any]:
    """Retrieve an order only when its ID identifies one run."""

    with get_connection() as connection:
        orders = connection.execute(
            """
            SELECT *
            FROM orders
            WHERE order_id = ?
            ORDER BY created_at DESC, run_id DESC, order_id DESC
            """,
            (order_id,)
        ).fetchall()

    if not orders:
        raise ValueError(f"Order not found: {order_id}")

    if len(orders) > 1:
        raise ValueError(
            f"Order ID '{order_id}' exists in multiple runs. "
            "A run-specific lookup is required."
        )

    return orders[0]
def get_released_order_for_product(
    product_id: str
) -> Mapping[str, Any] | None:
    """Find the released application associated with a product."""

    with get_connection() as connection:
        orders = connection.execute(
            """
            SELECT *
            FROM orders
            WHERE product_id = ?
              AND release_json IS NOT NULL
            ORDER BY created_at DESC, run_id DESC, order_id DESC
            """,
            (product_id,)
        ).fetchall()

    if not orders:
        return None

    if len(orders) > 1:
        raise ValueError(
            f"Product '{product_id}' has multiple released orders. "
            "A run-specific selection is required."
        )

    return orders[0]
def get_factory_connection(order: Mapping[str, Any]) -> tuple[str, str]:
    """Read the Factory URL and token from the saved world configuration."""

    world = json.loads(order["world_json"] or "{}")

    mcp_url = world.get("mcp_url")
    factory_token = world.get("factory_token")

    if not mcp_url or not factory_token:
        raise ValueError(
            "The order is missing its Factory MCP URL or factory token."
        )

    return mcp_url, factory_token


async def call_factory_tool(
    order: Mapping[str, Any],
    tool_name: str,
    arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call a tool on the Sim Hours Factory MCP server."""

    mcp_url, factory_token = get_factory_connection(order)

    return await call_world_tool(
        mcp_url,
        factory_token,
        tool_name,
        arguments or {}
    )


@mcp.tool()
async def mark_build_complete(
    order_id: str,
    release: dict[str, Any]
) -> dict:
    """Register a completed product release with Sim Hours."""

    order = get_order_for_factory(order_id)

    if order["kind"] != "new_product":
        raise ValueError(
            "mark_build_complete is only for new-product orders."
        )

    version = release.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("The release must contain a version.")

    release_data = dict(release)
    release_data.setdefault("product_id", order["product_id"])

    evaluation_id = require_release_approval(
        order["run_id"],
        order["product_id"],
    )

    release_data["acceptance_evaluation_id"] = evaluation_id

    mcp_url, factory_token = get_factory_connection(order)

    result = await call_world_tool(
        mcp_url,
        factory_token,
        "mark_build_complete",
        {
            "order_id": order_id,
            "release": release_data,
        }
    )

    update_order_status(
        order_id=order_id,
        run_id=order["run_id"],
        state="live",
        stage="released",
        note="Build completed and release registered with Sim Hours.",
        release=release_data,
    )

    return {
        "registered": True,
        "order_id": order_id,
        "product_id": order["product_id"],
        "release": release_data,
        "factory_result": result,
    }


@mcp.tool()
async def report_change_live(
    order_id: str,
    version: str,
    commit_sha: str = "",
    endpoints: list[dict[str, Any]] | None = None
) -> dict:
    """Register a live change with Sim Hours."""

    if not version.strip():
        raise ValueError("A version is required.")

    order = get_order_for_factory(order_id)

    if order["kind"] != "change":
        raise ValueError(
            "report_change_live is only for change orders."
        )

    mcp_url, factory_token = get_factory_connection(order)

    arguments: dict[str, Any] = {
        "order_id": order_id,
        "version": version,
    }

    if commit_sha:
        arguments["commit_sha"] = commit_sha

    if endpoints is not None:
        arguments["endpoints"] = endpoints

    result = await call_world_tool(
        mcp_url,
        factory_token,
        "report_change_live",
        arguments,
    )

    previous_release = {}
    if order["release_json"]:
        previous_release = json.loads(order["release_json"])

    if not isinstance(previous_release, dict):
        previous_release = {}

    previous_release.update({
        "version": version,
        "product_id": order["product_id"],
    })

    if commit_sha:
        previous_release["commit_sha"] = commit_sha

    if endpoints is not None:
        previous_release["endpoints"] = endpoints

    update_order_status(
        order_id=order_id,
        run_id=order["run_id"],
        state="live",
        stage="change_live",
        note="Change registered as live with Sim Hours.",
        release=previous_release,
    )

    return {
        "registered": True,
        "order_id": order_id,
        "product_id": order["product_id"],
        "version": version,
        "factory_result": result,
    }



@mcp.tool()
async def deliver(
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
        if hasattr(connection, "is_postgres") and not connection.is_postgres:
            connection.execute("BEGIN IMMEDIATE")

        existing = connection.execute(
            "SELECT * FROM deliveries WHERE request_id = ?",
            (request_id,)
        ).fetchone()

        if existing:
            response = {
                "request_id": existing["request_id"],
                "status": existing["status"],
                "summary": existing["summary"]
            }

            if existing["served_by_version"]:
                response["served_by_version"] = existing["served_by_version"]

            return response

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
            ON CONFLICT (request_id) DO NOTHING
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

        saved = connection.execute(
            "SELECT * FROM deliveries WHERE request_id = ?",
            (request_id,)
        ).fetchone()

        response = {
            "request_id": saved["request_id"],
            "status": saved["status"],
            "summary": saved["summary"]
        }

        if saved["served_by_version"]:
            response["served_by_version"] = saved["served_by_version"]
    return response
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
# --------------------------------------------------
# 6. Sim Hours Relay worker
# --------------------------------------------------

RELAY_URL = "https://simhours.10academy.org/api/mcp/relay"


async def relay_call(session, tool_name, arguments):
    result = await session.call_tool(tool_name, arguments)

    if result.is_error:
        raise RuntimeError(
            f"Relay tool {tool_name} returned an error: "
            f"{result.content}"
        )

    return result.structured_content or {}


async def execute_factory_tool(tool_name, arguments):
    tool = mcp._tool_manager.get_tool(tool_name)

    if tool is None:
        raise ValueError(f"Unknown Factory tool: {tool_name}")

    validated = tool.fn_metadata.validate_arguments(arguments)

    result = await tool.fn_metadata.call_fn(
        tool.fn,
        tool.is_async,
        validated,
        {},
    )

    if not isinstance(result, dict):
        raise TypeError(
            f"Factory tool {tool_name} did not return an object"
        )

    return result


async def handle_relay_message(session, item):
    message_id = item["message_id"]
    kind = item.get("kind")

    try:
        if kind in ("call", "health"):
            tool_name = item.get("tool")
            arguments = item.get("args") or {}

            if not tool_name:
                raise ValueError("Relay message has no tool name")

            tool_started = time.perf_counter()

            output = await execute_factory_tool(
                tool_name,
                arguments,
            )

            tool_elapsed = time.perf_counter() - tool_started
            print(
                f"TIMING tool={tool_name} "
                f"execution={tool_elapsed:.3f}s"
            )

        elif kind == "probe":
            print("Received Relay probe:", item.get("request"))
            output = {"ok": True}

        elif kind == "webhook":
            webhook_id = item.get("webhook_id")
            event_type = item.get("type")
            body = item.get("body") or {}

            if not isinstance(body, dict):
                raise ValueError("Webhook body must be a JSON object")

            event_data = body.get("data") or {}

            if not isinstance(event_data, dict):
                raise ValueError("Webhook data must be a JSON object")

            event_id = (
                event_data.get("approval_id")
                or event_data.get("refund_id")
                or event_data.get("event_id")
                or body.get("event_id")
            )

            stored = store_webhook_event(
                webhook_id=webhook_id,
                event_type=event_type,
                body=body,
                event_id=str(event_id) if event_id is not None else None,
            )

            print(
                "Relay webhook:",
                event_type,
                "stored:" if stored else "duplicate:",
                webhook_id,
                "event_id:",
                event_id,
            )

            # Relay requires an empty object for webhook replies.
            output = {}

        else:
            raise ValueError(f"Unsupported Relay message kind: {kind}")

        encoded = json.dumps(output, ensure_ascii=False).encode("utf-8")

        if b"\x00" in encoded:
            raise ValueError("Reply contains a NUL character")

        if len(encoded) > 65536:
            raise ValueError("Reply exceeds the 64 KiB limit")

        reply = await relay_call(
            session,
            "endpoint_reply",
            {
                "message_id": message_id,
                "output": output,
            },
        )

        print("Reply status:", reply)

    except Exception as exc:
        print(f"Message {message_id} failed: {exc}")

        try:
            reply = await relay_call(
                session,
                "endpoint_reply",
                {
                    "message_id": message_id,
                    "error": {
                        "code": "handler_error",
                        "message": str(exc)[:500],
                    },
                },
            )
            print("Error reply status:", reply)

        except Exception as reply_error:
            print("Could not send error reply:", reply_error)


async def run_relay():
    relay_key = os.environ.get("SIMHOURS_RELAY_KEY")

    if not relay_key:
        raise RuntimeError(
            "SIMHOURS_RELAY_KEY environment variable is missing"
        )

    headers = {
        "Authorization": f"Bearer {relay_key}"
    }

    while True:
        try:
            print("Connecting to Sim Hours Relay...")

            async with httpx.AsyncClient(
                headers=headers,
                timeout=30,
            ) as client:

                async with streamable_http_client(
                    RELAY_URL,
                    http_client=client,
                ) as (read_stream, write_stream):

                    async with ClientSession(
                        read_stream,
                        write_stream,
                    ) as session:

                        await session.initialize()
                        print("Relay connection established.")

                        while True:
                            response = await relay_call(
                                session,
                                "endpoint_inbox_next",
                                {"wait_s": 20},
                            )

                            item = response.get("item")

                            if item is None:
                                continue

                            message_id = item.get("message_id")

                            if not message_id:
                                print("Received message without message_id")
                                continue

                            print(
                                "Received message:",
                                item.get("kind"),
                                item.get("tool"),
                                message_id,
                            )

                            ack_started = time.perf_counter()

                            ack = await relay_call(
                                session,
                                "endpoint_inbox_ack",
                                {"message_id": message_id},
                            )
                            

                            ack_elapsed = time.perf_counter() - ack_started
                            print(f"TIMING acknowledgement={ack_elapsed:.3f}s")

                            print("Acknowledgement:", ack)

                            if not ack.get("acked", False):
                                print("Message was not acknowledged.")
                                continue

                            await handle_relay_message(
                                session,
                                item,
                            )

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            print("Relay connection error:", exc)
            print("Retrying in 3 seconds...")
            await asyncio.sleep(3)


async def health(request):
    return JSONResponse({"status": "ok"})


async def main():
    app = mcp.streamable_http_app(
        host="0.0.0.0",
        streamable_http_path="/mcp",
    )
    app.add_route("/health", health, methods=["GET"])

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level=mcp.settings.log_level.lower(),
    )
    server = uvicorn.Server(config)

    await asyncio.gather(
        server.serve(),
        run_relay(),
        process_queued_orders(),
    )


if __name__ == "__main__":
    asyncio.run(main())

