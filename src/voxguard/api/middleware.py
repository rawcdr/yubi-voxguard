"""ASGI middleware for request correlation IDs and structured access logging."""

import logging
import time
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from voxguard.core.logging import reset_correlation_id, set_correlation_id

logger = logging.getLogger("voxguard.http")

CORRELATION_HEADER = b"x-correlation-id"
REQUEST_ID_HEADER = b"x-request-id"


class CorrelationIdMiddleware:
    """Propagates or generates correlation IDs and emits structured request logs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Attach correlation ID to request lifecycle and response headers."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        raw_cid = headers.get(CORRELATION_HEADER) or headers.get(REQUEST_ID_HEADER)
        correlation_id = raw_cid.decode("latin-1").strip() if raw_cid else ""
        if not correlation_id:
            correlation_id = str(uuid4())

        token = set_correlation_id(correlation_id)
        start_time = time.perf_counter()
        status_code = 500

        async def send_with_correlation(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_headers = list(message.get("headers", []))
                response_headers.append((CORRELATION_HEADER, correlation_id.encode("latin-1")))
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_correlation)
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            logger.info(
                "HTTP request completed",
                extra={
                    "event": "http.request.completed",
                    "method": scope.get("method", ""),
                    "path": scope.get("path", ""),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
            reset_correlation_id(token)
