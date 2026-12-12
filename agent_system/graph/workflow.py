"""Live incident detection, investigation, approval, and verification."""

import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from langgraph.graph import END, START, StateGraph
from pymongo.errors import DuplicateKeyError

from agent_system.adapters.render import RenderAdapter
from agent_system.agents.log_analysis import log_analysis
from agent_system.agents.monitoring import monitor
from agent_system.agents.recovery import (
    approval_gate,
    execute_recovery,
    propose_recovery,
)

from agent_system.agents.root_cause import diagnose_local_demo_fault, root_cause
from agent_system.agents.verification import verification
from agent_system.graph.state import IncidentState
from agent_system.integrations.github_client import GitHubClient

logger = logging.getLogger(__name__)


def scrape_target() -> str | None:
    base = os.getenv("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")
    response = httpx.get(f"{base}/api/v1/targets", timeout=5)
    response.raise_for_status()
    targets = [
        t for t in response.json()["data"]["activeTargets"]
        if t["labels"].get("job") == "demo_app"
    ]

    if len(targets) == 1 and targets[0]["health"] == "up":
        return targets[0]["scrapeUrl"]
    return None


def render_adapter(target: str) -> RenderAdapter | None:
    """Bind provider operations to the application that emitted the metrics."""
    if os.getenv("INCIDENT_PROVIDER", "manual") != "render":
        return None
    
    adapter = RenderAdapter()
    try:
        if not adapter.service_id:
            raise ValueError("RENDER_SERVICE_ID is required")
        
        deployed_url = adapter.get_service_url(adapter.service_id)
        monitored = urlsplit(target)
        deployed = urlsplit(deployed_url)
        if monitored.scheme != "https" or monitored.hostname != deployed.hostname:
            raise ValueError("Render service URL does not match the Prometheus target")
    except Exception:
        adapter.close()
        raise
    return adapter


def investigate(state: IncidentState) -> IncidentState:
    print("API working directory:", os.getcwd())
    print("Log file absolute path:", Path(os.getenv("INCIDENT_LOG_FILE", "")).resolve())
    
    logs = []
    path = os.getenv("INCIDENT_LOG_FILE")

    if path:
        with Path(path).open("rb") as source:
            # Check encoding using the beginning of the file.
            source.seek(0)
            bom = source.read(2)

            # Find the last 64 KB.
            source.seek(0, 2)
            file_size = source.tell()
            start = max(2, file_size - 64_000)

            # Keep UTF-16 reads aligned to two-byte characters.
            if bom == b"\xff\xfe" and (start - 2) % 2:
                start += 1

            source.seek(start)
            raw_logs = source.read(64_000)

            if bom == b"\xff\xfe":
                decoded_logs = raw_logs.decode("utf-16-le", errors="replace")
            else:
                decoded_logs = raw_logs.decode("utf-8", errors="replace")

            logs = decoded_logs.splitlines()[-200:]

    with GitHubClient() as github:
        configured_github = github if github.owner and github.repo else None
        adapter = render_adapter(state["scrape_url"])
        if adapter is not None:
            with adapter:
                return log_analysis(
                    {**state, "service_id": adapter.service_id, "logs": logs},
                    github_client=configured_github,
                    render_adapter=adapter,
                )
        return log_analysis(
            {**state, "logs": logs},
            github_client=configured_github,
            fetch_render=False,
        )


def diagnose(state: IncidentState) -> IncidentState:
    demo = diagnose_local_demo_fault(state)
    if demo:
        return demo
    if not os.getenv("GROQ_API_KEY"):
        return {"stage_note": "Set GROQ_API_KEY to enable live root-cause analysis."}
    if not state.get("logs") and not state.get("deployment"):
        return {"stage_note": "Application logs were unavailable for diagnosis."}
    return root_cause(state)


builder = StateGraph(IncidentState)
builder.add_node("investigate", investigate)
builder.add_node("diagnose", diagnose)
builder.add_node("propose", propose_recovery)
builder.add_edge(START, "investigate")
builder.add_edge("investigate", "diagnose")
builder.add_edge("diagnose", "propose")
builder.add_edge("propose", END)
investigation_graph = builder.compile()


def run_investigation(store, incident):
    incident_id = incident["incident_id"]

    store.update(
        incident_id,
        {"investigation_status": "running"}
    )

    try:
        result = {}

        for step in investigation_graph.stream(
            incident, 
            stream_mode="updates"
        ):
            for update in step.values():
                if update:
                    result.update(update)
                    store.update(incident_id, update)

        if result.get("proposed_action") in {"restart", "rollback"}:
            if os.getenv("INCIDENT_PROVIDER", "manual") == "render":
                result.update(status="awaiting_approval", approved=None)
            else:
                result["action_result"] = (
                    "Apply recovery on the monitored service. "
                    "Prometheus will verify it."
                )

        store.update(
            incident_id,
            {
                **result,
                "investigation_status": "completed"
            }
        )

    except Exception:
        logger.exception("Incident investigation failed")
        store.update(
            incident_id,
            {
                "stage_note": "Investigation failed. See the Incident API logs.",
                "investigation_status": "failed"
            }
        )

def scan(store):
    """Check one live scrape target and persist any incident update."""
    target = scrape_target()

    if not target:
        return
    
    active = store.active_incident(target)

    if active:
        if active["status"] == "awaiting_approval":
            return
        if active.get("recovery_started"):
            return

        investigation_failed = (
            active.get("investigation_status") == "failed"
            or (
                active.get("investigation_status") is None
                and active.get("stage_note") == "Investigation failed. See the Incident API logs."
            )
        )

        if investigation_failed:
            run_investigation(store, active)
            return
        
        completed_recovery = active.get("approved") is True and active["status"] == "open"

        result = verification(active) if completed_recovery else verification(active, attempts=1)

        if result["verified"] or completed_recovery:
            store.update(active["incident_id"], {**result, "active": not result["verified"]})
            
        return

    detected = monitor({})

    if not detected:
        return
    
    incident = {
        **detected, 
        "scrape_url": target, 
        "active": True,
        "investigation_status": "pending"
    }

    incident_id = incident["incident_id"]

    try:
        store.create(incident)
    except DuplicateKeyError:
        return

    run_investigation(store, incident)


def decide(store, incident_id: str, approved: bool):
    """Claim one decision and execute at most one approved provider request."""
    active = store.get(incident_id)
    if not active or active["status"] != "awaiting_approval":
        return None

    adapter = None
    if approved:
        target = scrape_target()
        if target != active["scrape_url"]:
            raise ValueError("The original Prometheus target is unavailable or has changed")
        adapter = render_adapter(target)
        if adapter is None:
            raise ValueError("Render recovery is disabled")

    try:
        state = store.claim_decision(incident_id, approved)
        if state is None:
            return None
        gate = approval_gate(state)
        store.update(
            incident_id,
            {**gate, "action_result": "Recovery decision recorded. Execution may be in progress."},
        )
        result = execute_recovery({**state, **gate}, adapter) if approved else gate
        store.update(incident_id, {**result, "recovery_started": False})
        return {**state, **gate, **result, "recovery_started": False}
    finally:
        if adapter is not None:
            adapter.close()
