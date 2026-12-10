import pytest

from agent_system.agents import log_analysis as log_analysis_module
from agent_system.agents.log_analysis import log_analysis


@pytest.fixture(autouse=True)
def isolate_provider_configuration(monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name in ("GITHUB_REPOSITORY", "GITHUB_OWNER", "GITHUB_REPO", "RENDER_SERVICE_ID"):
        monkeypatch.delenv(name, raising=False)


class FakeGitHubClient:
    def get_commits(self, limit):
        assert limit == 20
        return [
            {
                "sha": "abcdef123456",
                "message": "Fix checkout timeout",
                "changed_files": [{"filename": "demo_app/main.py"}],
            }
        ]


class FakeRenderAdapter:
    def get_logs(self, service_id):
        assert service_id == "srv-1"
        return [{"message": "ERROR checkout failed with status 500"}]

    def get_deployments(self, service_id):
        assert service_id == "srv-1"
        return [{"id": "dep-1", "status": "live"}]


def test_log_analysis_collects_and_summarizes_evidence():
    result = log_analysis(
        {"incident_id": "incident-1", "service_id": "srv-1"},
        github_client=FakeGitHubClient(),
        render_adapter=FakeRenderAdapter(),
    )

    assert result["logs"] == [{"message": "ERROR checkout failed with status 500"}]
    assert result["commits"][0]["sha"] == "abcdef123456"
    assert result["deployment"] == {"id": "dep-1", "status": "live"}
    assert "1 error log(s)" in result["error_summary"]
    assert "Fix checkout timeout" in result["error_summary"]
    assert "dep-1" in result["error_summary"]


def test_log_analysis_preserves_mock_data_without_external_clients():
    result = log_analysis(
        {
            "incident_id": "incident-1",
            "logs": ["All requests completed successfully"],
            "commits": [],
        }
    )

    assert result["logs"] == ["All requests completed successfully"]
    assert "No explicit error markers" in result["error_summary"]


def test_log_analysis_loads_dotenv_before_reading_configuration(monkeypatch):
    calls = []

    def fake_load_dotenv():
        calls.append(True)

    monkeypatch.setattr(log_analysis_module, "load_dotenv", fake_load_dotenv)

    log_analysis({"logs": ["All requests completed successfully"], "commits": []})

    assert calls == [True]
