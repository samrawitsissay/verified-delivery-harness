import os
import sqlite3
import tempfile
from pathlib import Path

import main

os.environ.pop("DATABASE_URL", None)

original_database_path = main.DATABASE_PATH

with tempfile.TemporaryDirectory() as folder:
    main.DATABASE_PATH = Path(folder) / "webhook_test.db"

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

    body = {
        "type": "approval.decided",
        "timestamp": "2026-12-20T00:00:00Z",
        "data": {"approval_id": "test-approval-001"}
    }

    first = main.store_webhook_event(
        "relay-test-001", "approval.decided", body, "test-approval-001"
    )
    same_relay_id = main.store_webhook_event(
        "relay-test-001", "approval.decided", body, "test-approval-001"
    )
    same_event_id = main.store_webhook_event(
        "relay-test-002", "approval.decided", body, "test-approval-001"
    )

    print("First event stored:", first)
    print("Duplicate Relay ID rejected:", not same_relay_id)
    print("Duplicate event ID rejected:", not same_event_id)

    assert first is True
    assert same_relay_id is False
    assert same_event_id is False

print("Webhook persistence tests passed.")
main.DATABASE_PATH = original_database_path
