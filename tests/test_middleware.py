"""Tests for API middleware — covers #1228 (auth on docs/OpenAPI endpoints)."""

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from src.api.middleware import AuthMiddleware, _is_protected_path


def _make_app(routes):
    app = Starlette(routes=routes)
    app.add_middleware(AuthMiddleware)
    return app


class TestProtectedPaths:
    """#1228: Documentation and OpenAPI paths must require authentication."""

    def test_api_v2_paths_are_protected(self):
        assert _is_protected_path("/api/v2/agents") is True
        assert _is_protected_path("/api/v2/agents/count") is True

    def test_auth_token_path_is_not_protected(self):
        assert _is_protected_path("/api/v2/auth/token") is False

    def test_docs_paths_are_protected(self):
        assert _is_protected_path("/api/docs") is True
        assert _is_protected_path("/api/redoc") is True
        assert _is_protected_path("/openapi.json") is True

    def test_docs_subpath_are_protected(self):
        assert _is_protected_path("/api/docs/oauth2-redirect") is True

    def test_public_paths_not_protected(self):
        assert _is_protected_path("/health") is False
        assert _is_protected_path("/") is False


class TestAuthMiddleware:
    @pytest.fixture
    def ok_handler(self):
        async def handler(request):
            return PlainTextResponse("ok")
        return handler

    def test_api_endpoint_without_token_returns_401(self, ok_handler):
        app = _make_app([Route("/api/v2/agents", ok_handler)])
        client = TestClient(app)
        resp = client.get("/api/v2/agents")
        assert resp.status_code == 401

    def test_api_endpoint_with_token_passes(self, ok_handler):
        app = _make_app([Route("/api/v2/agents", ok_handler)])
        client = TestClient(app)
        resp = client.get(
            "/api/v2/agents",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200

    def test_docs_endpoint_without_token_returns_401(self, ok_handler):
        """#1228: OpenAPI docs must require auth."""
        app = _make_app([Route("/api/docs", ok_handler)])
        client = TestClient(app)
        resp = client.get("/api/docs")
        assert resp.status_code == 401

    def test_openapi_json_without_token_returns_401(self):
        async def schema(request):
            return JSONResponse({})
        app = _make_app([Route("/openapi.json", schema)])
        client = TestClient(app)
        resp = client.get("/openapi.json")
        assert resp.status_code == 401

    def test_health_endpoint_public(self):
        async def health(request):
            return PlainTextResponse("ok")
        app = _make_app([Route("/health", health)])
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
