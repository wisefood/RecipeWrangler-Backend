"""Refuse request bodies over a size limit before they are read whole (RW-5).

Nothing bounded a body: the edge allows 1920 MB, and FastAPI reads the whole
body into memory and parses it before any field limit runs, in a pod with no
memory limit. ``RW_MAX_BODY_BYTES`` (default 4 MB, well above the largest
real request: a /profile response sent back to /adapt) caps it here. A
declared Content-Length over the cap is refused at once; a chunked body is
counted as it arrives.
"""

from __future__ import annotations

import json
import os

from recipe_wrangler.api.exceptions import APIException

DEFAULT_MAX_BODY_BYTES = 4 * 1024 * 1024


def max_body_bytes() -> int:
    try:
        return max(1024, int(os.getenv("RW_MAX_BODY_BYTES", str(DEFAULT_MAX_BODY_BYTES))))
    except ValueError:
        return DEFAULT_MAX_BODY_BYTES


class _TooLarge(APIException):
    """Raised from receive(): FastAPI re-raises HTTP exceptions from body parsing as they are,
    so the app's own handler renders it as a 413."""

    def __init__(self, limit: int):
        super().__init__(413, f"The request body is larger than {limit} bytes.",
                         code="request/too_large", extra={"title": "PayloadTooLarge"})


class BodySizeLimitMiddleware:
    """Pure ASGI, so it costs nothing on requests without a body."""

    def __init__(self, app):
        self.app = app

    async def _refuse(self, send, limit: int) -> None:
        body = json.dumps({
            "success": False,
            "error": {
                "title": "PayloadTooLarge",
                "detail": f"The request body is larger than {limit} bytes.",
                "code": "request/too_large",
            },
        }).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = max_body_bytes()
        for key, value in scope.get("headers") or []:
            if key == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > limit:
                    await self._refuse(send, limit)
                    return
                break

        received = 0
        started = False

        async def counting_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    raise _TooLarge(limit)
            return message

        async def tracking_send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _TooLarge:
            if not started:
                await self._refuse(send, limit)
