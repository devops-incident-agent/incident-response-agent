from datetime import datetime

import httpx
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agent_system.adapters.base import PlatformAdapter
from agent_system.adapters.render import RenderAdapter, RenderClientError
from agent_system.agents import log_analysis as log_analysis_module
from agent_system.agents import monitoring as monitoring_module
from agent_system.agents import recovery as recovery_module
from agent_system.agents import root_cause as root_cause_module
from agent_system.agents.recovery import (
    VALID_ACTIONS,
    approval_gate,
    execute_recovery,
    explain_recovery_decision,
    is_action_approved,
    propose_recovery,
    recovery,
    select_recovery_action,
)
from agent_system.agents.root_cause import RootCauseResult
from agent_system.graph.state import IncidentState


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            {
                "root_cause": "Recent deploy introduced KeyError in /checkout.",
                "failure_type": "bad_deployment",
                "confidence": 0.9,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Uncaught TypeError in order total calculation.",
                "failure_type": "code_bug",
                "confidence": 0.85,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Worker memory usage reached limit and stalled.",
                "failure_type": "resource_exhaustion",
                "confidence": 0.8,
            },
            "restart",
        ),
        (
            {
                "root_cause": "Database connection pool exhausted after network blip.",
                "failure_type": "dependency_failure",
                "confidence": 0.75,
            },
            "restart",
        ),
        (
            {
                "root_cause": "The DB_URL environment variable is missing.",
                "failure_type": "configuration",
                "suspect_commit": "a1b2c3d4",
                "confidence": 0.95,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Missing STRIPE_API_KEY secret in Render dashboard.",
                "failure_type": "configuration",
                "suspect_commit": "",
                "confidence": 0.9,
            },
            "none",
        ),
        (
            {
                "root_cause": "Logs do not show a clear failure.",
                "failure_type": "unknown",
                "confidence": 0.6,
            },
            "none",
        ),
    ],
)
def test_select_recovery_action_by_failure_type(state, expected):
    action, reason = explain_recovery_decision(state)
    assert action == expected
    assert action in VALID_ACTIONS
    assert reason


@pytest.mark.parametrize(
    ("root_cause", "expected"),
    [
        ("Bad deployment caused 500 errors on /checkout", "rollback"),
        ("Regression introduced in commit a1b2c3d4", "rollback"),
        ("Memory leak caused worker crash", "restart"),
        ("Slow responses and request timeout under load", "restart"),
        ("Upstream payment provider outage", "none"),
    ],
)
def test_select_recovery_action_text_fallback(root_cause, expected):
    assert select_recovery_action({"root_cause": root_cause}) == expected


@pytest.mark.parametrize(
    "bad_state",
    [
        {},
        {"root_cause": ""},
        {"root_cause": "   "},
        {"root_cause": None},
        {"root_cause": 123},
        {"root_cause": "Unable to determine the root cause from the available evidence."},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 0.49},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": True},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": "high"},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": float("nan")},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 1.2},
        {"root_cause": "Bad deploy", "failure_type": "not_a_real_type", "confidence": 0.9},
        "not-a-mapping",
    ],
)
def test_select_recovery_action_invalid_or_uncertain_returns_none(bad_state):
    action, reason = explain_recovery_decision(bad_state)
    assert action == "none"
    assert reason


def test_select_recovery_action_accepts_confidence_boundary():
    assert (
        select_recovery_action(
            {
                "root_cause": "Faulty release on checkout",
                "failure_type": "bad_deployment",
                "confidence": 0.5,
            }
        )
        == "rollback"
    )


def test_propose_recovery_rollback_and_restart_do_not_set_approval_or_call_render(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("RenderAdapter must not be called during recommendation")

    monkeypatch.setattr(RenderAdapter, "__init__", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "rollback", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "restart", fail_if_called)

    rollback_update = propose_recovery(
        {
            "root_cause": "Latest deploy broke /checkout.",
            "failure_type": "bad_deployment",
            "confidence": 0.9,
        }
    )
    assert rollback_update["proposed_action"] == "rollback"
    assert rollback_update["recovery_reason"]
    assert "approved" not in rollback_update

    restart_update = propose_recovery(
        {
            "root_cause": "Worker memory exhausted under load.",
            "failure_type": "resource_exhaustion",
            "confidence": 0.85,
        }
    )
    assert restart_update["proposed_action"] == "restart"
    assert restart_update["recovery_reason"]
    assert "approved" not in restart_update


@pytest.mark.parametrize(
    "state",
    [
        {},
        {"root_cause": "Unable to determine root cause.", "failure_type": "unknown"},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 0.2},
    ],
)
def test_propose_recovery_none_skips_render_and_records_reason(monkeypatch, state):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("RenderAdapter must not be called when action is none")

    monkeypatch.setattr(RenderAdapter, "__init__", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "rollback", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "restart", fail_if_called)

    update = propose_recovery(state)
    assert update["proposed_action"] == "none"
    assert update["action_result"].startswith("No recovery action taken:")
    assert "approved" not in update
    assert "approved_at" not in update


def test_approval_gate_pending_and_non_bool_do_not_approve():
    pending = approval_gate({"proposed_action": "rollback"})
    assert pending["approved"] is None
    assert "awaiting human approval" in pending["action_result"]
    assert "approved_at" not in pending
    assert not is_action_approved({"proposed_action": "rollback", **pending})

    for truthy_non_bool in ("yes", 1, "true"):
        malformed = approval_gate({"proposed_action": "restart", "approved": truthy_non_bool})
        assert malformed["approved"] is None
        assert "approved_at" not in malformed
        assert not is_action_approved({"proposed_action": "restart", "approved": truthy_non_bool})


def test_approval_gate_rejected_never_records_approved_at():
    update = approval_gate({"proposed_action": "rollback", "approved": False})
    assert update["approved"] is False
    assert "rejected" in update["action_result"]
    assert "approved_at" not in update
    assert not is_action_approved({"proposed_action": "rollback", **update})


def test_approval_gate_approved_records_iso_utc_timestamp():
    update = approval_gate({"proposed_action": "restart", "approved": True})
    assert update["approved"] is True
    parsed = datetime.fromisoformat(update["approved_at"])
    assert parsed.tzinfo is not None
    assert is_action_approved({"proposed_action": "restart", **update})


def test_approval_gate_skips_when_action_is_none():
    existing = {"proposed_action": "none", "action_result": "No recovery action taken: test"}
    assert approval_gate(existing) == {}
    assert not is_action_approved({"proposed_action": "none", "approved": True})


def test_approval_gate_pauses_and_resumes_in_langgraph(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("RenderAdapter must not be called during approval gate")

    monkeypatch.setattr(RenderAdapter, "__init__", fail_if_called)

    builder = StateGraph(IncidentState)
    builder.add_node("propose", propose_recovery)
    builder.add_node("approve", approval_gate)
    builder.add_edge(START, "propose")
    builder.add_edge("propose", "approve")
    builder.add_edge("approve", END)
    graph = builder.compile(checkpointer=MemorySaver())

    initial_state: IncidentState = {
        "incident_id": "INC-101",
        "root_cause": "Bad deploy broke /checkout",
        "failure_type": "bad_deployment",
        "confidence": 0.9,
    }

    approved_config = {"configurable": {"thread_id": "thread-approve"}}
    paused = graph.invoke(initial_state, config=approved_config)
    assert paused["proposed_action"] == "rollback"
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["proposed_action"] == "rollback"
    assert "approved_at" not in paused

    resumed_approved = graph.invoke(Command(resume=True), config=approved_config)
    assert resumed_approved["approved"] is True
    assert datetime.fromisoformat(resumed_approved["approved_at"]).tzinfo is not None

    rejected_config = {"configurable": {"thread_id": "thread-reject"}}
    graph.invoke(initial_state, config=rejected_config)
    resumed_rejected = graph.invoke(Command(resume={"approved": False}), config=rejected_config)
    assert resumed_rejected["approved"] is False
    assert "rejected" in resumed_rejected["action_result"]
    assert "approved_at" not in resumed_rejected


class _FakeAdapter:
    def __init__(self, deployments=None, rollback_error=None, restart_error=None):
        self.service_id = "srv-1"
        self.deployments = deployments if deployments is not None else []
        self.rollback_error = rollback_error
        self.restart_error = restart_error
        self.calls = []

    def get_deployments(self, service_id: str) -> list[dict]:
        self.calls.append(("get_deployments", service_id))
        return list(self.deployments)

    def rollback(self, service_id: str, deploy_id: str) -> dict:
        self.calls.append(("rollback", service_id, deploy_id))
        if self.rollback_error:
            raise self.rollback_error
        return {"id": "dep-rollback-1", "status": "created"}

    def restart(self, service_id: str) -> dict:
        self.calls.append(("restart", service_id))
        if self.restart_error:
            raise self.restart_error
        return {"status": "accepted"}


def test_execute_recovery_never_calls_adapter_unless_approved():
    adapter = _FakeAdapter()

    pending = execute_recovery(
        {"proposed_action": "rollback", "approved": None},
        render_adapter=adapter,
    )
    rejected = execute_recovery(
        {"proposed_action": "restart", "approved": False},
        render_adapter=adapter,
    )
    none_action = execute_recovery(
        {"proposed_action": "none", "approved": True},
        render_adapter=adapter,
    )

    assert "cannot execute without approval" in pending["action_result"]
    assert "rejected" in rejected["action_result"]
    assert "No recovery action taken" in none_action["action_result"]
    assert adapter.calls == []


def test_execute_recovery_rollback_picks_previous_non_failed_deploy():
    adapter = _FakeAdapter(
        deployments=[
            {"id": "dep-3", "status": "live"},
            {"id": "dep-2", "status": "build_failed"},
            {"id": "dep-1", "status": "deactivated"},
        ]
    )

    update = execute_recovery(
        {
            "proposed_action": "rollback",
            "approved": True,
            "deployment": {"id": "dep-3", "status": "live"},
        },
        render_adapter=adapter,
    )

    assert adapter.calls == [
        ("get_deployments", "srv-1"),
        ("rollback", "srv-1", "dep-1"),
    ]
    assert "Rollback triggered successfully" in update["action_result"]
    assert "target_deploy_id=dep-1" in update["action_result"]
    assert datetime.fromisoformat(update["approved_at"]).tzinfo is not None


def test_execute_recovery_uses_explicit_rollback_deploy_id():
    adapter = _FakeAdapter()

    update = execute_recovery(
        {
            "proposed_action": "rollback",
            "approved": True,
            "approved_at": "2026-12-10T10:00:00+00:00",
            "deployment": {"id": "dep-3", "rollback_deploy_id": "dep-1"},
        },
        render_adapter=adapter,
    )

    assert adapter.calls == [("rollback", "srv-1", "dep-1")]
    assert "target_deploy_id=dep-1" in update["action_result"]
    assert "approved_at" not in update


def test_execute_recovery_reports_failures_honestly():
    no_prev_adapter = _FakeAdapter(deployments=[{"id": "dep-1", "status": "live"}])
    no_prev_result = execute_recovery(
        {
            "proposed_action": "rollback",
            "approved": True,
            "deployment": {"id": "dep-1"},
        },
        render_adapter=no_prev_adapter,
    )
    assert "failed:" in no_prev_result["action_result"]
    assert "No previous deployment found" in no_prev_result["action_result"]

    error_adapter = _FakeAdapter(restart_error=RenderClientError("Render API 503"))
    error_result = execute_recovery(
        {"proposed_action": "restart", "approved": True},
        render_adapter=error_adapter,
    )
    assert error_result["action_result"] == "Recovery action 'restart' failed: Render API 503"


def test_recovery_end_to_end_in_langgraph_with_mocked_render(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-1")

    seen_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, request.url.path))
        if request.url.path.endswith("/deploys"):
            return httpx.Response(
                200,
                json=[
                    {"id": "dep-2", "status": "live"},
                    {"id": "dep-1", "status": "deactivated"},
                ],
            )
        if request.url.path.endswith("/rollback"):
            return httpx.Response(201, json={"id": "dep-3", "status": "created"})
        return httpx.Response(202)

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    builder = StateGraph(IncidentState)
    builder.add_node("recovery", lambda state: recovery(state, render_adapter=adapter))
    builder.add_edge(START, "recovery")
    builder.add_edge("recovery", END)
    graph = builder.compile(checkpointer=MemorySaver())

    initial_state: IncidentState = {
        "incident_id": "INC-202",
        "root_cause": "Latest deploy introduced KeyError in /checkout",
        "failure_type": "bad_deployment",
        "confidence": 0.92,
        "deployment": {"id": "dep-2", "status": "live"},
    }

    reject_cfg = {"configurable": {"thread_id": "e2e-reject"}}
    paused = graph.invoke(initial_state, config=reject_cfg)
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["proposed_action"] == "rollback"
    assert seen_requests == []

    rejected = graph.invoke(Command(resume=False), config=reject_cfg)
    assert rejected["proposed_action"] == "rollback"
    assert rejected["approved"] is False
    assert "rejected" in rejected["action_result"]
    assert seen_requests == []

    approve_cfg = {"configurable": {"thread_id": "e2e-approve"}}
    graph.invoke(initial_state, config=approve_cfg)
    approved = graph.invoke(Command(resume=True), config=approve_cfg)
    assert approved["proposed_action"] == "rollback"
    assert approved["approved"] is True
    assert "Rollback triggered successfully" in approved["action_result"]
    assert seen_requests == [
        ("GET", "/v1/services/srv-1/deploys"),
        ("POST", "/v1/services/srv-1/rollback"),
    ]


def test_render_adapter_implements_platform_adapter_contract():
    assert issubclass(RenderAdapter, PlatformAdapter)


def test_execute_recovery_default_adapter_uses_context_manager(monkeypatch):
    events: list[str] = []

    class _ManagedFakeAdapter:
        service_id = "srv-1"

        def __enter__(self):
            events.append("enter")
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            events.append("exit")

        def restart(self, service_id: str) -> dict:
            events.append(f"restart:{service_id}")
            return {"status": "accepted"}

    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-1")
    monkeypatch.setattr(recovery_module, "RenderAdapter", _ManagedFakeAdapter)

    result = execute_recovery({"proposed_action": "restart", "approved": True})
    assert events == ["enter", "restart:srv-1", "exit"]
    assert "Service restart triggered successfully" in result["action_result"]


def test_multi_agent_langgraph_pipeline_monitoring_to_recovery(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("RENDER_API_KEY", "test-key")
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-1")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GITHUB_OWNER", raising=False)
    monkeypatch.delenv("GITHUB_REPO", raising=False)

    monkeypatch.setattr(monitoring_module, "get_error_rate", lambda: 0.25)

    render_requests: list[tuple[str, str]] = []

    def render_handler(request: httpx.Request) -> httpx.Response:
        render_requests.append((request.method, request.url.path))
        if request.url.path.endswith("/logs"):
            return httpx.Response(
                200,
                json={
                    "hasMore": False,
                    "logs": [{"message": "ERROR KeyError 'discount_code' on /checkout"}],
                },
            )
        if request.url.path.endswith("/deploys"):
            return httpx.Response(
                200,
                json=[
                    {"id": "dep-2", "status": "live"},
                    {"id": "dep-1", "status": "deactivated"},
                ],
            )
        if request.url.path.endswith("/rollback"):
            return httpx.Response(201, json={"id": "dep-3", "status": "created"})
        return httpx.Response(202)

    adapter = RenderAdapter(
        api_key="test-key",
        service_id="srv-1",
        owner_id="owner-1",
        client=httpx.Client(transport=httpx.MockTransport(render_handler)),
    )

    class _FakeGitHub:
        def get_commits(self, limit: int = 20):
            return [
                {
                    "sha": "abc12345",
                    "message": "Update checkout discount logic",
                    "changed_files": [{"filename": "demo_app/main.py"}],
                }
            ]

    diagnosis_box = {
        "result": RootCauseResult(
            root_cause="Deploy dep-2 introduced KeyError in checkout.",
            evidence=["ERROR KeyError 'discount_code' on /checkout", "abc12345"],
            failure_type="bad_deployment",
            suspect_commit="abc12345",
            confidence=0.9,
        )
    }

    class _FakeRootCauseAgent:
        def invoke(self, payload):
            return {"structured_response": diagnosis_box["result"]}

    monkeypatch.setattr(root_cause_module, "_build_agent", lambda state: _FakeRootCauseAgent())

    builder = StateGraph(IncidentState)
    builder.add_node("monitor", monitoring_module.monitor)
    builder.add_node(
        "log_analysis",
        lambda s: log_analysis_module.log_analysis(
            s,
            github_client=_FakeGitHub(),
            render_adapter=adapter,
        ),
    )
    builder.add_node("root_cause", root_cause_module.root_cause)
    builder.add_node("propose_recovery", propose_recovery)
    builder.add_node("approval_gate", approval_gate)
    builder.add_node(
        "execute_recovery",
        lambda s: execute_recovery(s, render_adapter=adapter),
    )

    builder.add_edge(START, "monitor")
    builder.add_edge("monitor", "log_analysis")
    builder.add_edge("log_analysis", "root_cause")
    builder.add_edge("root_cause", "propose_recovery")
    builder.add_conditional_edges(
        "propose_recovery",
        lambda s: "approval_gate" if s.get("proposed_action") in {"rollback", "restart"} else END,
    )
    builder.add_conditional_edges(
        "approval_gate",
        lambda s: "execute_recovery" if is_action_approved(s) else END,
    )
    builder.add_edge("execute_recovery", END)

    graph = builder.compile(checkpointer=MemorySaver())

    rollback_cfg = {"configurable": {"thread_id": "pipeline-rollback"}}
    paused = graph.invoke({}, config=rollback_cfg)
    assert paused["status"] == "open"
    assert paused["proposed_action"] == "rollback"
    assert "__interrupt__" in paused
    assert not any(method == "POST" for method, _ in render_requests)

    completed = graph.invoke(Command(resume=True), config=rollback_cfg)
    assert completed["approved"] is True
    assert datetime.fromisoformat(completed["approved_at"]).tzinfo is not None
    assert "Rollback triggered successfully" in completed["action_result"]
    assert ("POST", "/v1/services/srv-1/rollback") in render_requests

    render_requests.clear()
    diagnosis_box["result"] = RootCauseResult(
        root_cause="Insufficient evidence to determine cause.",
        evidence=["No conclusive error correlation"],
        failure_type="unknown",
        suspect_commit=None,
        confidence=0.2,
    )
    none_cfg = {"configurable": {"thread_id": "pipeline-none"}}
    none_result = graph.invoke({}, config=none_cfg)
    assert none_result["proposed_action"] == "none"
    assert "No recovery action taken" in none_result["action_result"]
    assert "__interrupt__" not in none_result
    assert not any(method == "POST" for method, _ in render_requests)
