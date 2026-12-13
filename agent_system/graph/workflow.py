"""Live incident detection, investigation, approval, and verification."""

import logging
import os
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pymongo.errors import DuplicateKeyError

from agent_system.adapters.azure import AzureRecoveryAdapter, AzureRecoveryError
from agent_system.adapters.render import RenderAdapter
from agent_system.agents.log_analysis import log_analysis
from agent_system.agents.monitoring import monitor
from agent_system.agents.recovery import (
    ACTIONABLE_ACTIONS,
    propose_recovery,
    recovery,
)
from agent_system.agents.root_cause import diagnose_local_demo_fault, root_cause
from agent_system.agents.verification import trace_verification, verification
from agent_system.graph.state import IncidentState
from agent_system.integrations.github_client import GitHubClient, GitHubClientError
from agent_system.services import MonitoredService

logger = logging.getLogger(__name__)
DIAGNOSIS_RETRY_INTERVAL = timedelta(minutes=2)


def prometheus_target(job: str) -> dict | None:
    base = os.getenv("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")
    response = httpx.get(f"{base}/api/v1/targets", timeout=5)
    response.raise_for_status()
    targets = [
        t for t in response.json()["data"]["activeTargets"]
        if t["labels"].get("job") == job
    ]
    if len(targets) == 1 and targets[0]["health"] == "up":
        return targets[0]
    return None


def scrape_target() -> str | None:
    target = prometheus_target("demo_app")
    return target["scrapeUrl"] if target else None


def service_target(service: MonitoredService) -> dict | None:
    target = prometheus_target(service.prometheus_job)
    if target and target["scrapeUrl"] == service.scrape_url and target["labels"].get("instance"):
        return target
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


def azure_adapter() -> AzureRecoveryAdapter:
    return AzureRecoveryAdapter(
        os.getenv("AZURE_SUBSCRIPTION_ID", ""),
        os.getenv("AZURE_RESOURCE_GROUP", ""),
        os.getenv("AZURE_APP_NAME", ""),
        os.getenv("AZURE_ROLLBACK_SLOT", ""),
    )


def investigate(state: IncidentState) -> IncidentState:
    service = MonitoredService.model_validate(state["service_config"]) if state.get("service_config") else None
    logs = []
    log_source_note = ""
    path = None if service else os.getenv("INCIDENT_LOG_FILE")
    if path:
        try:
            with Path(path).open("rb") as source:
                encoding = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}.get(source.read(2))
                start = max(2 if encoding else 0, source.seek(0, 2) - 64_000)
                if encoding and start % 2:
                    start += 1
                source.seek(start)
                content = source.read(64_000).decode(encoding or "utf-8", errors="replace")
                logs = [line for line in content.splitlines() if line.strip()][-200:]
        except OSError:
            log_source_note = "Could not read the configured INCIDENT_LOG_FILE."
    if not logs and (service or os.getenv("INCIDENT_PROVIDER") == "azure"):
        try:
            azure = service.adapter() if service else azure_adapter()
            logs = azure.get_application_logs(state["scrape_url"])
            log_source_note = "" if logs else "Azure returned no application console logs. Enable App Service filesystem logging."
        except (AzureRecoveryError, ValueError) as exc:
            log_source_note = f"Azure application logs unavailable. {exc} You can also set INCIDENT_LOG_FILE to an Azure log export."

    repository = service.github_repository if service else ""
    github_context = (
        GitHubClient(*repository.split("/", 1)) if repository
        else nullcontext() if service else GitHubClient()
    )
    with github_context as github:
        configured_github = github if github and github.owner and github.repo else None
        adapter = None if service else render_adapter(state["scrape_url"])
        if adapter is not None:
            with adapter:
                evidence = log_analysis(
                    {**state, "service_id": adapter.service_id, "logs": logs},
                    github_client=configured_github,
                    render_adapter=adapter,
                )
                return {**evidence, "service_id": adapter.service_id}
        try:
            evidence = log_analysis(
                {**state, "logs": logs},
                github_client=configured_github,
                fetch_render=False,
                fetch_github=not service,
            )
        except (GitHubClientError, httpx.HTTPError):
            logger.warning("Could not collect GitHub evidence for %s", state["incident_id"])
            evidence = log_analysis({**state, "logs": logs}, fetch_render=False, fetch_github=False)
        return {**evidence, "log_source_note": log_source_note}


def diagnose(state: IncidentState) -> IncidentState:
    demo = diagnose_local_demo_fault(state)
    if demo:
        return {**demo, "stage_note": ""}
    rate = state.get("metrics", {}).get("error_rate")
    evidence = [f"Prometheus measured a {rate:.0%} HTTP 5xx rate at detection."] if rate is not None else []
    inconclusive = {
        "root_cause": "Insufficient evidence to determine the cause of the HTTP errors.",
        "evidence": evidence,
        "failure_type": "unknown",
        "confidence": 0.0,
    }
    if not state.get("logs") and not state.get("deployment"):
        return {
            **inconclusive,
            "stage_note": state.get("log_source_note") or "No application logs or deployment evidence were collected.",
        }
    if not os.getenv("GROQ_API_KEY"):
        return {**inconclusive, "stage_note": "Set GROQ_API_KEY to enable live root-cause analysis."}
    try:
        return {"stage_note": "", **root_cause(state)}
    except Exception:
        logger.exception("Root-cause analysis failed")
        return {**inconclusive, "stage_note": "The diagnosis request failed. See the Incident API logs."}


builder = StateGraph(IncidentState)
builder.add_node("investigate", investigate)
builder.add_node("diagnose", diagnose)
builder.add_node("propose", propose_recovery)
builder.add_edge(START, "investigate")
builder.add_edge("investigate", "diagnose")
builder.add_edge("diagnose", "propose")
builder.add_edge("propose", END)
investigation_graph = builder.compile()


def scan(store, service: MonitoredService | None = None):
    """Check one live scrape target and persist any incident update."""
    settings = {}
    if service:
        monitored = service_target(service)
        if not monitored:
            return
        target = service.scrape_url
        settings = {
            "monitored_service_id": service.id,
            "service_name": service.name,
            "environment": service.environment,
            "prometheus_job": service.prometheus_job,
            "prometheus_instance": monitored["labels"]["instance"],
            "error_threshold": service.error_threshold,
            "service_config": service.model_dump(),
        }
    else:
        target = scrape_target()
    if not target:
        return
    active = store.active_incident(target)
    if active:
        if active.get("recovery_started"):
            return
        if service and not active.get("monitored_service_id"):
            store.update(active["incident_id"], settings)
            active.update(settings)
        if active["status"] == "awaiting_approval":
            result = verification(active, attempts=1)
            if result["verified"] and store.resolve_pending_recovery(active["incident_id"], result):
                save_verification_trace(store, active, result)
            return
        completed_recovery = active.get("approved") is True and active["status"] == "open"
        result = verification(active) if completed_recovery else verification(active, attempts=1)
        if result["verified"] or completed_recovery:
            store.update(active["incident_id"], {**result, "active": not result["verified"]})
            save_verification_trace(store, active, result)
        elif (
            active["status"] == "open"
            and active.get("approved") is None
            and (
                active.get("investigation_status") == "failed"
                or (
                    (not active.get("root_cause") or active.get("stage_note"))
                    and active.get("proposed_action") not in ACTIONABLE_ACTIONS
                )
            )
        ):
            previous = active.get("diagnosis_attempted_at")
            if not previous or datetime.now(UTC) - datetime.fromisoformat(previous) >= DIAGNOSIS_RETRY_INTERVAL:
                run_investigation(store, active)
        return

    detected = monitor(settings)
    if not detected:
        return
    incident = {
        **detected, **settings, "scrape_url": target, "active": True, "investigation_status": "pending",
    }
    try:
        store.create(incident)
    except DuplicateKeyError:
        return
    run_investigation(store, incident)


def save_verification_trace(store, incident: IncidentState, result: IncidentState) -> None:
    if run_id := trace_verification(incident, result):
        store.update(incident["incident_id"], {"langsmith_verification_run_id": run_id})


def run_investigation(store, incident: IncidentState):
    incident_id = incident["incident_id"]
    metadata = {"incident_id": incident_id}
    if service_id := incident.get("monitored_service_id"):
        metadata["monitored_service_id"] = service_id
    config: RunnableConfig = {
        "run_name": "Incident investigation",
        "tags": ["incident-response"],
        "metadata": metadata,
    }
    attempt = {
        "diagnosis_attempted_at": datetime.now(UTC).isoformat(),
        "investigation_status": "running",
    }
    if (
        os.getenv("LANGSMITH_TRACING", "").strip().lower() == "true"
        and os.getenv("LANGSMITH_API_KEY", "").strip()
    ):
        run_id = uuid4()
        config["run_id"] = run_id
        attempt["langsmith_run_id"] = str(run_id)
    store.update(incident_id, attempt)
    try:
        result = {}
        for step in investigation_graph.stream(incident, config=config, stream_mode="updates"):
            for update in step.values():
                if update:
                    result.update(update)
                    store.update(incident_id, update)
        if result.get("proposed_action") in ACTIONABLE_ACTIONS:
            service = MonitoredService.model_validate(incident["service_config"]) if incident.get("service_config") else None
            provider = "azure" if service else os.getenv("INCIDENT_PROVIDER", "manual")
            if provider == "azure":
                azure = service.adapter() if service else azure_adapter()
                result.update(provider=provider, service_id=azure.service_id)
                if service and result["proposed_action"] not in service.allowed_actions:
                    result["action_result"] = "Recommendation recorded. This service does not allow the agent to execute this action."
                elif result["proposed_action"] == "rollback" and not azure.rollback_slot:
                    result["action_result"] = "Redeploy the previous known-good package in Azure, or configure a rollback slot."
                else:
                    if result["proposed_action"] == "rollback":
                        result["rollback_slot"] = azure.rollback_slot
                    result.update(status="awaiting_approval", approved=None)
            elif provider == "render":
                result.update(status="awaiting_approval", approved=None, provider=provider)
            else:
                result["action_result"] = "Apply recovery on the monitored service. Prometheus will verify it."
        store.update(incident_id, {**result, "investigation_status": "completed"})
    except Exception:
        logger.exception("Incident investigation failed")
        store.update(incident_id, {
            "stage_note": "Investigation failed. See the Incident API logs.",
            "investigation_status": "failed",
        })


def decide(store, incident_id: str, approved: bool):
    """Claim one decision and execute at most one approved provider request."""
    active = store.get(incident_id)
    if not active or active["status"] != "awaiting_approval":
        return None
    if active.get("proposed_action") not in ACTIONABLE_ACTIONS:
        raise ValueError("Incident has no actionable recovery proposal")

    adapter = None
    azure = None
    if approved:
        provider = active.get("provider", "render")
        service = None
        if active.get("monitored_service_id"):
            registered = store.get_service(active["monitored_service_id"])
            if not registered:
                raise ValueError("This incident's service is no longer registered")
            service = MonitoredService.model_validate(registered)
            if active["proposed_action"] not in service.allowed_actions or provider != "azure":
                raise ValueError("This action is not allowed for the registered service")
            monitored = prometheus_target(service.prometheus_job)
            target = monitored["scrapeUrl"] if monitored else None
            if target != service.scrape_url or (
                monitored and monitored["labels"].get("instance") != active.get("prometheus_instance")
            ):
                raise ValueError("The registered Prometheus target changed")
        elif provider != os.getenv("INCIDENT_PROVIDER", "manual"):
            raise ValueError("The configured recovery provider changed after investigation")
        else:
            target = scrape_target()
            if hasattr(store, "list_services") and any(
                item["scrape_url"] == active["scrape_url"] for item in store.list_services()
            ):
                raise ValueError("This proposal predates service registration. Reject it and review a new incident.")
        if target != active["scrape_url"]:
            raise ValueError("The original Prometheus target is unavailable or has changed")
        if provider == "azure":
            azure = service.adapter() if service else azure_adapter()
            if azure.service_id != active.get("service_id"):
                raise ValueError("The configured Azure app changed after investigation")
            if active["proposed_action"] == "rollback" and (
                not azure.rollback_slot or azure.rollback_slot != active.get("rollback_slot")
            ):
                raise ValueError("The Azure rollback slot changed after investigation")
            azure.validate_target(target)
        else:
            adapter = render_adapter(target)
            if adapter is None:
                raise ValueError("Render recovery is disabled")

    try:
        if adapter is not None and active.get("service_id") not in (None, adapter.service_id):
            raise ValueError("The configured Render service changed after investigation")
        state = store.claim_decision(incident_id, approved)
        if state is None:
            return None
        result = recovery(state, render_adapter=adapter, azure_adapter=azure)
        updates = {**result, "recovery_started": False}
        store.update(incident_id, updates)
        return {**state, **updates}
    finally:
        if adapter is not None:
            adapter.close()
