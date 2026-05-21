"""API middleware components."""

import logging
import time
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

# ── #1228: Documentation and schema paths that must be auth-protected ──
_DOCS_PATHS = frozenset({
    "/api/docs",
    "/api/redoc",
    "/openapi.json",
})


def _is_protected_path(path: str) -> bool:
    """Return True if *path* requires authentication.

    Covers API routes (always protected) and documentation/schema
    endpoints that would otherwise leak internal route information.
    """
    if path.startswith("/api/v2") and path != "/api/v2/auth/token":
        return True
    # Exact match or prefix match for docs paths (handles /api/docs/oauth2-redirect etc.)
    if path in _DOCS_PATHS or path.startswith("/api/docs/") or path.startswith("/api/redoc/"):
        return True
    return False


class AuthMiddleware(BaseHTTPMiddleware):
    """Enforce Bearer-token authentication on protected paths.

    #1228: Documentation/OpenAPI endpoints are now protected alongside
    API routes to prevent leakage of internal route schemas.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if _is_protected_path(request.url.path):
            token = request.headers.get("Authorization", "")
            if not token.startswith("Bearer "):
                logger.warning(
                    "auth.denied path=%s reason=missing_or_malformed_token",
                    request.url.path,
                )
                return Response(status_code=401, content="Unauthorized")
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_requests: int = 100, window: int = 60):
        super().__init__(app)
        self.max_requests = max_requests
        self.window = window
        self._requests = {}

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()

        if client_ip not in self._requests:
            self._requests[client_ip] = []

        self._requests[client_ip] = [
            t for t in self._requests[client_ip] if now - t < self.window
        ]

        if len(self._requests[client_ip]) >= self.max_requests:
            return Response(status_code=429, content="Too many requests")

        self._requests[client_ip].append(now)
        return await call_next(request)


class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start = time.time()
        response = await call_next(request)
        duration = time.time() - start
        logger.info(
            "%s %s %s %.3fs",
            request.method,
            request.url.path,
            response.status_code,
            duration,
        )
        return response
