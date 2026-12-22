import sqlite3
from contextlib import contextmanager

from order_worker import mark_build_waiting, claim_next_order


def make_database():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row

    connection.executescript("""
        CREATE TABLE orders (
            run_id TEXT,
            order_id TEXT,
            state TEXT,
            stage TEXT,
            note TEXT,
            created_at TEXT
        );

        CREATE TABLE product_molds (
            run_id TEXT,
            order_id TEXT
        );
    """)

    @contextmanager
    def get_connection():
        with connection:
            yield connection

    return connection, get_connection


def insert_order(connection, state, stage):
    connection.execute(
        """
        INSERT INTO orders
        (run_id, order_id, state, stage, note, created_at)
        VALUES ('run-1', 'order-1', ?, ?, 'test', '2026-12-22')
        """,
        (state, stage),
    )


def test_discovery_ready_order_moves_to_build_waiting():
    connection, get_connection = make_database()
    insert_order(connection, "discovering", "discovery_ready")

    mark_build_waiting(
        get_connection,
        {"run_id": "run-1", "order_id": "order-1"},
    )

    order = connection.execute(
        "SELECT state, stage, note FROM orders"
    ).fetchone()

    assert order["state"] == "build_waiting"
    assert order["stage"] == "build_waiting"
    assert "No model call or release" in order["note"]


def test_blocked_order_does_not_move_to_build_waiting():
    connection, get_connection = make_database()
    insert_order(connection, "discovering", "discovery_blocked")

    mark_build_waiting(
        get_connection,
        {"run_id": "run-1", "order_id": "order-1"},
    )

    order = connection.execute(
        "SELECT state, stage FROM orders"
    ).fetchone()

    assert order["state"] == "discovering"
    assert order["stage"] == "discovery_blocked"


def test_build_waiting_order_is_not_claimed_again():
    connection, get_connection = make_database()
    insert_order(connection, "build_waiting", "build_waiting")

    connection.execute(
        "INSERT INTO product_molds (run_id, order_id) "
        "VALUES ('run-1', 'order-1')"
    )

    claimed = claim_next_order(get_connection)

    assert claimed is None

    order = connection.execute(
        "SELECT state, stage FROM orders"
    ).fetchone()

    assert order["state"] == "build_waiting"
    assert order["stage"] == "build_waiting"
