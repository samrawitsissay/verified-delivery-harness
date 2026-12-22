import asyncio
import json
import os
import sqlite3
import tempfile
from pathlib import Path

import main

os.environ.pop("DATABASE_URL", None)

class FakeSession:
    pass

async def fake_relay_call(session, tool_name, arguments):
    assert tool_name == "endpoint_reply"
    assert arguments["output"] == {}
    return {"status": "accepted"}

async def run_test():
    original_database_path = main.DATABASE_PATH
    with tempfile.TemporaryDirectory() as folder:
        main.DATABASE_PATH = Path(folder) / "handler_test.db"

        db = sqlite3.connect(main.DATABASE_PATH)
        try:
            db.execute("""
                CREATE TABLE webhook_events (
                    webhook_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    body_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'received',
                    result_json TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    event_id TEXT
                )
            """)
            db.execute("""
                CREATE UNIQUE INDEX idx_webhook_events_event_identity
                ON webhook_events(event_type, event_id)
                WHERE event_id IS NOT NULL
            """)
            db.commit()
        finally:
            db.close()

        original_relay_call = main.relay_call
        main.relay_call = fake_relay_call

        try:
            item = {
                "message_id": "message-test-001",
                "kind": "webhook",
                "type": "approval.decided",
                "webhook_id": "relay-test-001",
                "body": {
                    "type": "approval.decided",
                    "timestamp": "2026-12-20T00:00:00Z",
                    "data": {
                        "approval_id": "approval-test-001",
                        "decision": "approved"
                    }
                }
            }

            await main.handle_relay_message(FakeSession(), item)
            await main.handle_relay_message(FakeSession(), item)

            with main.get_connection() as connection:
                rows = connection.execute(
                    "SELECT webhook_id, event_type, event_id, status FROM webhook_events"
                ).fetchall()

            print("Stored event count:", len(rows))
            print("Stored event:", dict(rows[0]))

            assert len(rows) == 1
            assert rows[0]["status"] == "received"
            assert rows[0]["event_id"] == "approval-test-001"

            print("Relay handler webhook test passed.")

        finally:
            main.relay_call = original_relay_call
            main.DATABASE_PATH = original_database_path

asyncio.run(run_test())
