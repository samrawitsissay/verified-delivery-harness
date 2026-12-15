import asyncio
import hashlib
import hmac
import json
import os
import time

from main import RegistrationAuthMiddleware


SECRET = os.getenv("SIMHOURS_REGISTRATION_SECRET")
BODY = b'{"test":"authentication"}'


async def run_test(valid_signature=True):
    timestamp = str(int(time.time()))

    signature = hmac.new(
        SECRET.encode(),
        timestamp.encode() + b"." + BODY,
        hashlib.sha256
    ).hexdigest()

    if not valid_signature:
        signature = "0" * 64

    headers = [
        (b"authorization", f"Bearer {SECRET}".encode()),
        (
            b"x-simhours-signature",
            f"t={timestamp},v1={signature}".encode()
        ),
    ]

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
        "headers": headers,
    }

    messages = [
        {"type": "http.request", "body": BODY, "more_body": False}
    ]

    async def receive():
        return messages.pop(0)

    responses = []
    received_body = b""

    async def send(message):
        nonlocal received_body

        responses.append(message)

    async def app(scope, receive, send):
        nonlocal received_body
        message = await receive()
        received_body = message.get("body", b"")

        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [],
        })
        await send({
            "type": "http.response.body",
            "body": b"OK",
        })

    middleware = RegistrationAuthMiddleware(app)
    await middleware(scope, receive, send)

    status = next(
        (r["status"] for r in responses
         if r["type"] == "http.response.start"),
        None
    )

    return status, received_body


async def main():
    if not SECRET:
        print("ERROR: Test secret is missing.")
        return

    valid_status, received = await run_test(True)
    invalid_status, _ = await run_test(False)

    print("Valid signature status:", valid_status)
    print("Invalid signature status:", invalid_status)
    print("Request body delivered correctly:", received == BODY)


asyncio.run(main())