
from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime
from functools import lru_cache
from uuid import uuid4

import httpx
from langsmith import Client, trace, tracing_context
from langsmith.utils import LangSmithError

from agent_system.agents.monitoring import ERROR_RATE_THRESHOLD
from agent_system.graph.state import IncidentState
from agent_system.integrations.prometheus_client import get_error_rate

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 4
WAIT_SECONDS = 15


@lru_cache(maxsize=1)
def _verification_trace_client() -> Client:
    # Only the explicitly selected status and numeric fields below enter this client.
    return Client(hide_inputs=False, hide_outputs=False, auto_batch_tracing=False, timeout_ms=5000)


def trace_verification(
    state: IncidentState, result: IncidentState, *, name: str = "Incident verification"
) -> str | None:
    if (
        os.getenv("LANGSMITH_TRACING", "").strip().lower() != "true"
        or not os.getenv("LANGSMITH_API_KEY", "").strip()
    ):
        return None

    run_id = uuid4()
    metadata = {"incident_id": state["incident_id"]}
    if investigation_id := state.get("langsmith_run_id"):
        metadata["investigation_run_id"] = investigation_id
    try:
        with tracing_context(
            enabled=True,
            client=_verification_trace_client(),
            project_name=os.getenv("LANGSMITH_PROJECT", "incident-agent"),
        ), trace(
            name,
            run_id=run_id,
            tags=["incident-response", "verification"],
            metadata=metadata,
            inputs={
                "incident_id": state["incident_id"],
                "prometheus_job": state.get("prometheus_job", "demo_app"),
                "error_threshold": state.get("error_threshold", ERROR_RATE_THRESHOLD),
            },
        ) as run:
            run.end(outputs={
                "measured_error_rate": result.get("verification_error_rate"),
                "verified": result.get("verified"),
                "status": result.get("status"),
            })
    except (LangSmithError, ValueError, OSError) as error:
        logger.warning("Could not submit verification trace for %s: %s", state["incident_id"], type(error).__name__)
        return None
    return str(run_id)


def _read_error_rate(state: IncidentState) -> float | None:
    try:
        if job := state.get("prometheus_job"):
            return get_error_rate(job, state.get("prometheus_instance"))
        return get_error_rate()
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("Could not read error rate from Prometheus: %s", exc)
        return None


def verification(
    state: IncidentState,
    *,
    attempts: int = MAX_ATTEMPTS,
    wait_seconds: float = WAIT_SECONDS,
) -> IncidentState:
    rate = None
    for attempt in range(attempts):
        rate = _read_error_rate(state)
        if rate is not None and rate <= state.get("error_threshold", ERROR_RATE_THRESHOLD):
            return {
                "verified": True,
                "status": "resolved",
                "resolved_at": datetime.now(UTC).isoformat(),
                "verification_error_rate": rate,
            }
        if attempt < attempts - 1:
            time.sleep(wait_seconds)

    return {"verified": False, "status": "failed", "verification_error_rate": rate}


def verify(state: IncidentState) -> IncidentState:
    
    return verification(state)
