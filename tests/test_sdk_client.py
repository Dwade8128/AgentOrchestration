"""Regression tests for SDK client — covers #1196 (base_url normalization)."""

from src.sdk.client import OrchestratorClient


class TestOrchestratorClient:
    def test_default_base_url(self):
        client = OrchestratorClient()
        assert client.base_url == "https://api.agent-orchestrator.io"

    def test_base_url_with_trailing_slash(self):
        """#1196: Trailing slash must be stripped so _request() does not
        produce a double-slash URL like //api/v2/agents."""
        client = OrchestratorClient(base_url="https://api.example.com/")
        assert client.base_url == "https://api.example.com"
        assert not client.base_url.endswith("/")

    def test_base_url_without_trailing_slash(self):
        client = OrchestratorClient(base_url="https://api.example.com")
        assert client.base_url == "https://api.example.com"

    def test_base_url_with_multiple_trailing_slashes(self):
        """Multiple trailing slashes should all be stripped."""
        client = OrchestratorClient(base_url="https://api.example.com///")
        assert client.base_url == "https://api.example.com"

    def test_base_url_path_preserved(self):
        """Only trailing slashes are stripped; path segments before the end are kept."""
        client = OrchestratorClient(base_url="https://api.example.com/v1/")
        assert client.base_url == "https://api.example.com/v1"

    def test_custom_port_preserved(self):
        client = OrchestratorClient(base_url="http://localhost:8080/")
        assert client.base_url == "http://localhost:8080"
