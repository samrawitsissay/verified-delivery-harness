import asyncio
import json
import logging

logger = logging.getLogger("order_worker")


def claim_next_order(get_connection):
    """Atomically claim the oldest queued order that has a saved product mold."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            WITH next_order AS (
                SELECT o.run_id, o.order_id
                FROM orders AS o
                WHERE o.state = 'queued'
                  AND EXISTS (
                      SELECT 1
                      FROM product_molds AS pm
                      WHERE pm.run_id = o.run_id
                        AND pm.order_id = o.order_id
                  )
                ORDER BY o.created_at, o.run_id, o.order_id
                LIMIT 1
            )
            UPDATE orders
            SET state = 'discovering',
                stage = 'discovering',
                note = 'Order claimed for product discovery.'
            WHERE (run_id, order_id) = (
                SELECT run_id, order_id FROM next_order
            )
            AND state = 'queued'
            RETURNING *
            """
        )

        order = cursor.fetchone()
        return dict(order) if order else None


def evaluate_discovery_mold(get_connection, order):
    """Allow progress only when every unresolved requirement has a safe default."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT mold_json
            FROM product_molds
            WHERE run_id = ? AND order_id = ?
            ORDER BY version DESC
            LIMIT 1
            """,
            (order["run_id"], order["order_id"])
        ).fetchone()

        if row is None:
            raise RuntimeError("Claimed order has no product mold.")

        mold = json.loads(row["mold_json"])
        unresolved = mold.get("unresolved_requirements", [])
        defaults = mold.get("defaults", [])

        default_types = {
            item.get("requirement"): item
            for item in defaults
            if item.get("type") == "conservative_operational_default"
            and item.get("decision")
            and item.get("source")
        }

        coverage = {
            "Skip request policy": "Skip requests",
            "Pause request policy": "Pause requests",
            "Cancellation policy": "Cancellation requests",
            "Address change approval and cutoff policy": "Address changes and meal swaps",
            "Meal swap approval and cutoff policy": "Address changes and meal swaps",
            "Customer-care ticket closure conditions": "Ticket closure",
            "Exact box contents and permitted substitutions": "Box contents and substitutions",
        }

        uncovered = [
            requirement
            for requirement in unresolved
            if requirement not in coverage
            or coverage[requirement] not in default_types
        ]

        if uncovered:
            connection.execute(
                """
                UPDATE orders
                SET state = 'discovering',
                    stage = 'discovery_blocked',
                    note = ?
                WHERE run_id = ? AND order_id = ?
                """,
                (
                    f"Discovery blocked. {len(uncovered)} requirements "
                    "lack documented conservative defaults.",
                    order["run_id"],
                    order["order_id"]
                )
            )
            return False

        connection.execute(
            """
            UPDATE orders
            SET state = 'discovering',
                stage = 'discovery_ready',
                note = ?
            WHERE run_id = ? AND order_id = ?
            """,
            (
                f"Discovery ready with {len(defaults)} documented "
                f"conservative defaults. {len(unresolved)} original "
                "business requirements remain unconfirmed.",
                order["run_id"],
                order["order_id"]
            )
        )
        return True


def mark_build_waiting(get_connection, order):
    """Move a discovery-ready order out of the claimable queue."""
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE orders
            SET state = 'build_waiting',
                stage = 'build_waiting',
                note = ?
            WHERE run_id = ?
              AND order_id = ?
              AND state = 'discovering'
              AND stage = 'discovery_ready'
            """,
            (
                "Discovery passed with conservative defaults. "
                "Build execution is waiting for verified budget, "
                "approval, and model-execution safeguards. "
                "No model call or release has occurred.",
                order["run_id"],
                order["order_id"],
            )
        )


async def process_queued_orders():
    """Claim eligible orders and enforce the discovery completeness gate."""
    from main import get_connection

    logger.info("Order worker started.")

    while True:
        try:
            order = claim_next_order(get_connection)

            if order is None:
                await asyncio.sleep(5)
                continue

            logger.info(
                "Claimed order %s for run %s.",
                order["order_id"],
                order["run_id"]
            )

            ready = evaluate_discovery_mold(get_connection, order)

            if not ready:
                logger.warning(
                    "Order %s is blocked: discovery is incomplete.",
                    order["order_id"]
                )
            else:
                mark_build_waiting(get_connection, order)
                logger.info(
                    "Order %s passed discovery and is waiting for "
                    "verified execution safeguards.",
                    order["order_id"]
                )

        except asyncio.CancelledError:
            logger.info("Order worker stopped.")
            raise
        except Exception:
            logger.exception("Order worker encountered an error.")
            await asyncio.sleep(5)


