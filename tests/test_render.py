import httpx
import pytest

from agent_system.adapters.render import RenderAdapter, RenderConfigurationError


def test_render_reads_logs_and_deployments():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/deploys"):
            return httpx.Response(200, json=[{"id": "dep-1", "status": "live"}])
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
