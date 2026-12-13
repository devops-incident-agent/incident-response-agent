from datetime import UTC, datetime
from uuid import uuid4

from agent_system.graph.state import IncidentState
from agent_system.integrations.prometheus_client import get_error_rate

ERROR_RATE_THRESHOLD = 0.05


def monitor(state: IncidentState) -> IncidentState:
    """Return the state fields to update after one monitoring check."""
    if state.get("status") in {"open", "awaiting_approval"}:
        return {}

    job = state.get("prometheus_job")
    error_rate = get_error_rate(job, state.get("prometheus_instance")) if job else get_error_rate()
    if error_rate is None or error_rate <= state.get("error_threshold", ERROR_RATE_THRESHOLD):
        return {}

    return {
        "incident_id": str(uuid4()),
        "severity": "high",
        "metrics": {"error_rate": error_rate},
        "detected_at": datetime.now(UTC).isoformat(),
        "status": "open",
    }
