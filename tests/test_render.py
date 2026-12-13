import json

import httpx
import pytest

from agent_system.adapters.render import (
    RenderAdapter,
    RenderClientError,
    RenderConfigurationError,
)


def test_render_reads_logs_and_deployments():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/deploys"):
            return httpx.Response(
                200, json=[{"deploy": {"id": "dep-1", "status": "live"}, "cursor": "next"}]
            )
        assert request.url.path.endswith("/logs")
        assert request.url.params["ownerId"] == "owner-1"
        assert request.url.params["resource"] == "srv-1"
        return httpx.Response(
            200,
            json={
                "hasMore": False,
                "logs": [{"message": "ERROR checkout failed"}, {"message": "retrying"}],
            },
        )

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        owner_id="owner-1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert adapter.get_logs(limit=2) == ["ERROR checkout failed", "retrying"]
    assert adapter.get_deployments() == [{"id": "dep-1", "status": "live"}]


def test_render_requires_api_key():
    adapter = RenderAdapter(service_id="srv-1", owner_id="owner-1", client=httpx.Client())

    with pytest.raises(RenderConfigurationError, match="API key is not configured"):
        adapter.get_logs()


def test_render_rollback_posts_deploy_id():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/services/srv-1/rollback"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {"deployId": "dep-1"}
        return httpx.Response(201, json={"id": "dep-2", "status": "created", "trigger": "rollback"})

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    result = adapter.rollback("srv-1", "dep-1")
    assert result == {"id": "dep-2", "status": "created", "trigger": "rollback"}


def test_render_restart_handles_empty_and_json_responses():
    responses = [
        httpx.Response(202),
        httpx.Response(200, json={"status": "restarting"}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/services/srv-1/restart"
        return responses.pop(0)

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert adapter.restart("srv-1") == {"status": "accepted"}
    assert adapter.restart("srv-1") == {"status": "restarting"}


def test_render_rollback_validates_deploy_id_and_handles_http_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="internal failure")

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(ValueError, match="deploy_id"):
        adapter.rollback("srv-1", " ")

    with pytest.raises(RenderClientError, match="HTTP 500"):
        adapter.rollback("srv-1", "dep-1")

    with pytest.raises(RenderClientError, match="HTTP 500"):
        adapter.restart("srv-1")


def test_render_recovery_requires_service_id(monkeypatch):
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    adapter = RenderAdapter(api_key="test-key", service_id="", client=httpx.Client())

    with pytest.raises(RenderConfigurationError, match="service is not configured"):
        adapter.restart()
