from types import SimpleNamespace
from uuid import UUID
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from agent_system.adapters.azure import AzureRecoveryAdapter
from agent_system.agents import monitoring
from agent_system.agents import verification as verification_module
from agent_system.api.main import app
from agent_system.graph import workflow
from agent_system.services import MonitoredService


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_investigation_reads_local_log_encodings(monkeypatch, tmp_path, encoding):
    source = tmp_path / "application.log"
    source.write_text("ERROR checkout failed\n", encoding=encoding)
    for key in ("GITHUB_REPOSITORY", "GITHUB_OWNER", "GITHUB_REPO"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("INCIDENT_PROVIDER", "manual")
    monkeypatch.setenv("INCIDENT_LOG_FILE", str(source))

    evidence = workflow.investigate({"incident_id": "test", "scrape_url": "http://localhost/metrics/"})

    assert evidence["logs"] == ["ERROR checkout failed"]


@pytest.mark.parametrize(
    ("rate", "status"), [(0.02, "healthy"), (0.05, "healthy"), (0.06, "elevated"), (None, "no_traffic")]
)
def test_service_health_uses_the_registered_threshold(monkeypatch, rate, status):
    from agent_system.api import main

    service = {
        "id": "movie", "name": "Movie", "environment": "Development", "prometheus_job": "movie",
        "error_threshold": 0.05, "azure_subscription": "1e5622aa-799d-4507-b1e3-41d0051c6b54",
        "azure_resource_group": "movie-group", "azure_app_name": "movie",
        "azure_resource": "subscription/movie-group/movie", "scrape_url": "https://movie.test/metrics/",
    }

    def read_rate(job, instance):
        assert (job, instance) == ("movie", "movie.test:443")
        return rate

    monkeypatch.setattr(app.state, "store", SimpleNamespace(get_service=lambda id: service), raising=False)
    monkeypatch.setattr(main, "service_target", lambda service: {"labels": {"instance": "movie.test:443"}})
    monkeypatch.setattr(main, "get_error_rate", read_rate)
    response = TestClient(app).get("/services/movie/health")
    assert response.status_code == 200
    assert response.json() == {"status": status, "error_rate": rate, "threshold": 0.05}


def test_pending_recovery_can_resolve_without_executing_action(monkeypatch):
    incident = {"incident_id": "incident-1", "status": "awaiting_approval", "approved": None}
    result = {"verified": True, "status": "resolved"}
    resolutions = []
    traces = []

    def resolve(incident_id, verification):
        resolutions.append((incident_id, verification))
        return True

    store = SimpleNamespace(
        active_incident=lambda target: incident,
        resolve_pending_recovery=resolve,
    )
    monkeypatch.setattr(workflow, "scrape_target", lambda: "https://example.test/metrics/")
    monkeypatch.setattr(workflow, "verification", lambda state, **kwargs: result)
    monkeypatch.setattr(workflow, "save_verification_trace", lambda store, state, result: traces.append(state))
    workflow.scan(store)
    assert resolutions == [("incident-1", result)]
    assert traces == [incident]


def test_investigation_attaches_langsmith_run_to_incident(monkeypatch):
    incident = {"incident_id": "incident-1", "monitored_service_id": "service-1"}
    updates = {}

    def stream(state, config, stream_mode):
        assert stream_mode == "updates"
        assert config["metadata"] == {
            "incident_id": "incident-1",
            "monitored_service_id": "service-1",
        }
        assert config["run_id"] == UUID(updates["langsmith_run_id"])
        yield {"propose": {"proposed_action": "none"}}

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "local-test-fixture")
    monkeypatch.setattr(workflow, "investigation_graph", SimpleNamespace(stream=stream))
    store = SimpleNamespace(update=lambda incident_id, fields: updates.update(fields))
    workflow.run_investigation(store, incident)
    assert updates["proposed_action"] == "none"


def test_register_service_validates_target_and_creates_service(monkeypatch):
    from agent_system.api import main

    saved = []
    target = "https://checkout.example.com/metrics/"

    def update_policy(service_id, policy):
        assert service_id == saved[0]["id"]
        saved[0].update(policy)
        return saved[0]

    store = SimpleNamespace(add_service=saved.append, update_service_policy=update_policy)
    monkeypatch.setattr(app.state, "store", store, raising=False)
    monkeypatch.setattr(main, "prometheus_target", lambda job: {
        "scrapeUrl": target, "labels": {"instance": "checkout.example.com:443"},
    })
    monkeypatch.setattr(AzureRecoveryAdapter, "_run", lambda self, *args: "checkout.example.com")
    client = TestClient(app)
    payload = {
        "name": "Checkout", "environment": "Staging", "prometheus_job": "checkout",
        "error_threshold": 0.1, "azure_subscription": "1e5622aa-799d-4507-b1e3-41d0051c6b54",
        "azure_resource_group": "client-group", "azure_app_name": "checkout",
    }
    response = client.post("/services", json=payload)
    assert response.status_code == 201
    assert saved[0]["scrape_url"] == target
    assert saved[0]["allowed_actions"] == []
    assert client.post("/services", json={**payload, "allowed_actions": ["rollback"]}).status_code == 422
    policy_url = f"/services/{saved[0]['id']}/recovery-policy"
    assert client.patch(policy_url, json={"allowed_actions": ["rollback"]}).status_code == 422
    assert client.patch(policy_url, json={"allowed_actions": ["restart"]}).status_code == 200
    assert saved[0]["allowed_actions"] == ["restart"]

    monkeypatch.setattr(AzureRecoveryAdapter, "_run", lambda self, *args: "unrelated.example.com")
    assert client.post("/services", json=payload).status_code == 409
    assert len(saved) == 1


def test_registered_incident_uses_its_job_threshold_and_action_policy(monkeypatch):
    service = MonitoredService(
        id="client-checkout", name="Checkout", environment="Staging", prometheus_job="checkout",
        error_threshold=0.10, azure_subscription="1e5622aa-799d-4507-b1e3-41d0051c6b54",
        azure_resource_group="client-group", azure_app_name="checkout",
        azure_resource="subscription/client-group/checkout", scrape_url="https://checkout.test/metrics/",
    )
    rates = iter([0.08, 0.12, 0.08])
    monitored_series = []

    def get_rate(job, instance):
        monitored_series.append((job, instance))
        return next(rates)

    records = []
    store = SimpleNamespace(
        active_incident=lambda target: records[0] if records else None,
        create=records.append,
        update=lambda incident_id, updates: records[0].update(updates),
        get=lambda incident_id: records[0],
        get_service=lambda service_id: service.model_dump(),
    )
    monkeypatch.setattr(workflow, "prometheus_target", lambda job: {
        "scrapeUrl": service.scrape_url, "labels": {"instance": "checkout.test:443"},
    })
    monkeypatch.setattr(monitoring, "get_error_rate", get_rate)
    monkeypatch.setattr(verification_module, "get_error_rate", get_rate)
    monkeypatch.setattr(
        workflow, "investigation_graph",
        SimpleNamespace(stream=lambda *args, **kwargs: iter([{"propose": {"proposed_action": "restart"}}])),
    )
    workflow.scan(store, service)
    assert not records
    workflow.scan(store, service)
    assert records[0]["monitored_service_id"] == service.id
    assert records[0]["status"] == "open"
    assert "does not allow" in records[0]["action_result"]
    records[0]["status"] = "awaiting_approval"
    with pytest.raises(ValueError, match="not allowed"):
        workflow.decide(store, records[0]["incident_id"], True)
    records[0]["status"] = "open"
    workflow.scan(store, service)
    assert records[0]["status"] == "resolved"
    assert monitored_series == [("checkout", "checkout.test:443")] * 3


def test_azure_download_reads_application_console_logs(monkeypatch):
    adapter = AzureRecoveryAdapter("subscription", "group", "test-app")
    commands = []

    def run(*args, **kwargs):
        commands.append(args)
        if args[0] == "show":
            return "example.test"
        with ZipFile(args[3], "w") as archive:
            archive.writestr("LogFiles/2026_12_12_10-30-0-109_docker.log", "ERROR checkout failed\n")
            archive.writestr("LogFiles/kudu/trace/platform.log", "Platform startup\n")
        return ""

    monkeypatch.setattr(adapter, "_run", run)
    assert adapter.get_application_logs("https://example.test/metrics/") == ["ERROR checkout failed"]
    assert [args[0] for args in commands] == ["show", "log"]


def test_open_incident_retries_diagnosis_when_it_lacked_logs(monkeypatch):
    incident = {
        "incident_id": "open-incident",
        "status": "open",
        "proposed_action": "none",
        "metrics": {"error_rate": 0.37},
    }
    attempts = []
    store = SimpleNamespace(active_incident=lambda target: incident)
    monkeypatch.setattr(workflow, "scrape_target", lambda: "https://example.test/metrics/")
    monkeypatch.setattr(workflow, "verification", lambda state, **kwargs: {"verified": False})
    monkeypatch.setattr(workflow, "run_investigation", lambda store, state: attempts.append(state))
    workflow.scan(store)
    assert attempts == [incident]
    diagnosis = workflow.diagnose(incident)
    assert diagnosis["failure_type"] == "unknown"
    assert diagnosis["evidence"] == ["Prometheus measured a 37% HTTP 5xx rate at detection."]


@pytest.mark.parametrize(
    ("provider", "action"), [("render", "restart"), ("azure", "restart"), ("azure", "rollback")]
)
def test_live_recovery_waits_for_dashboard_decision(monkeypatch, provider, action):
    records = {}

    class Store:
        def active_incident(self, target):
            return next((record for record in records.values() if record["active"]), None)

        def get(self, incident_id):
            return records.get(incident_id)

        def create(self, incident):
            records[incident["incident_id"]] = dict(incident)

        def update(self, incident_id, fields):
            records[incident_id].update(fields)

        def claim_decision(self, incident_id, approved):
            record = records[incident_id]
            assert record["status"] == "awaiting_approval"
            record.update(approved=approved, status="open", recovery_started=True)
            return dict(record)

    class Adapter:
        service_id = "srv-test"

        def restart(self, service_id):
            requests.append(service_id)
            return {"status": "accepted"}

        def close(self):
            pass

    requests = []
    store = Store()
    monkeypatch.setattr(app.state, "store", store, raising=False)
    monkeypatch.setenv("INCIDENT_PROVIDER", provider)
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "subscription")
    monkeypatch.setenv("AZURE_RESOURCE_GROUP", "group")
    monkeypatch.setenv("AZURE_APP_NAME", "test-app")
    monkeypatch.setenv("AZURE_ROLLBACK_SLOT", "previous")
    monkeypatch.setattr(workflow, "scrape_target", lambda: "https://example.test/metrics/")
    monkeypatch.setattr(workflow, "render_adapter", lambda target: Adapter())
    monkeypatch.setattr(workflow, "monitor", lambda state: {"incident_id": "incident-1"})

    def azure_command(self, *arguments):
        if arguments[0] == "show":
            return "example.test"
        requests.append(arguments)
        return ""

    monkeypatch.setattr(AzureRecoveryAdapter, "_run", azure_command)

    def stream(incident, config, stream_mode):
        assert config["metadata"]["incident_id"] == incident["incident_id"]
        proposal = workflow.propose_recovery({
            "root_cause": "Worker memory leak" if action == "restart" else "Faulty release",
            "failure_type": "resource_exhaustion" if action == "restart" else "bad_deployment",
            "confidence": 0.9,
        })
        yield {"propose": proposal}

    monkeypatch.setattr(workflow, "investigation_graph", SimpleNamespace(stream=stream))
    client = TestClient(app)
    endpoint = "/incidents/incident-1/decision"

    workflow.scan(store)
    assert records["incident-1"]["status"] == "awaiting_approval"
    assert records["incident-1"]["recovery_reason"]
    assert client.post(endpoint, json={"approved": "true"}).status_code == 422
    assert requests == []

    rejected = client.post(endpoint, json={"approved": False})
    assert rejected.status_code == 200
    assert "rejected" in rejected.json()["action_result"]
    assert requests == []
    assert client.post(endpoint, json={"approved": True}).status_code == 409

    records.clear()
    workflow.scan(store)
    approved = client.post(endpoint, json={"approved": True})
    assert approved.status_code == 200
    assert approved.json()["approved_at"]
    assert client.post(endpoint, json={"approved": True}).status_code == 409
    if provider == "render":
        assert "restart triggered successfully" in approved.json()["action_result"]
        assert requests == ["srv-test"]
    elif action == "restart":
        assert "restart requested successfully" in approved.json()["action_result"]
        assert requests == [("restart", "--output", "none")]
    else:
        assert "swapped into production" in approved.json()["action_result"]
        assert requests == [
            ("deployment", "slot", "swap", "--slot", "previous",
             "--target-slot", "production", "--output", "none")
        ]
