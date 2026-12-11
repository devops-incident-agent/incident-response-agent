"""Data access and calculations for the incident dashboard """
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

# Sample incidents in the same shape as IncidentState (agent_system/graph/state.py).
SAMPLE_INCIDENTS: list[dict[str, Any]] = [
    {
        "incident_id": "d5d1650e-41d8-4fe9-a002-156e698bcffc",
        "severity": "high",
        "status": "resolved",
        "detected_at": "2026-12-10T10:00:00+00:00",
        "metrics": {"error_rate": 0.12},
        "error_summary": "Detected 3 error log(s): KeyError 'discount_code' in apply_discount().",
        "logs": ["ERROR Checkout failed: KeyError 'discount_code' in apply_discount()"],
        "root_cause": "A recent commit broke discount handling in the checkout code.",
        "evidence": ["KeyError 'discount_code' in logs", "Commit a1b2c3d4 changed demo_app/main.py"],
        "failure_type": "bad_deployment",
        "suspect_commit": "a1b2c3d4",
        "confidence": 0.92,
        "proposed_action": "rollback",
        "approved": True,
        "approved_at": "2026-12-10T10:03:00+00:00",
        "action_result": "Rollback triggered successfully (status=created).",
        "verified": True,
        "resolved_at": "2026-12-10T10:06:30+00:00",
    },
    {
        "incident_id": "9b2f4c1a-7e55-4d0a-8c3b-1a2b3c4d5e6f",
        "severity": "critical",
        "status": "failed",
        "detected_at": "2026-12-11T14:20:00+00:00",
        "metrics": {"error_rate": 0.31},
        "error_summary": "Detected 5 error log(s): database connection timeout.",
        "logs": ["ERROR Database connection timeout after 30 seconds."],
        "root_cause": "The service ran out of database connections.",
        "evidence": ["Repeated connection timeout errors"],
        "failure_type": "resource_exhaustion",
        "suspect_commit": "",
        "confidence": 0.71,
        "proposed_action": "restart",
        "approved": True,
        "approved_at": "2026-12-11T14:23:00+00:00",
        "action_result": "Service restart triggered successfully (status=accepted).",
        "verified": False,
    },
    {
        "incident_id": "3c7e8d90-1f2a-4b6c-9d8e-0a1b2c3d4e5f",
        "severity": "high",
        "status": "awaiting_approval",
        "detected_at": "2026-12-12T08:45:00+00:00",
        "metrics": {"error_rate": 0.08},
        "error_summary": "Detected 2 error log(s): HTTP 500 on /checkout.",
        "logs": ["ERROR HTTP 500 Internal Server Error on /checkout."],
        "root_cause": "A configuration change caused checkout failures.",
        "evidence": ["HTTP 500 on /checkout after the latest deployment"],
        "failure_type": "configuration",
        "suspect_commit": "f1e2d3c4",
        "confidence": 0.64,
        "proposed_action": "rollback",
        "approved": None,
        "action_result": "Recovery action 'rollback' is awaiting human approval.",
    },
]


def load_incidents() -> list[dict[str, Any]]:
    """Return all incidents.

    TODO: replace the sample data with the real source (FastAPI endpoint or
    MongoDB) once the workflow owner has built it.
    """
    return list(SAMPLE_INCIDENTS)


def parse_time(value: Any) -> datetime | None:
    """Turn an ISO time string into a datetime, or None if it is missing or invalid."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def time_to_resolve(incident: dict[str, Any]) -> timedelta | None:
    """Time between detection and resolution, or None if either time is missing."""
    detected = parse_time(incident.get("detected_at"))
    resolved = parse_time(incident.get("resolved_at"))
    if detected is None or resolved is None:
        return None
    return resolved - detected


def format_duration(duration: timedelta | None) -> str:
    """Show a duration as '3m 30s'. Missing durations show as a dash."""
    if duration is None:
        return "—"
    total_seconds = int(duration.total_seconds())
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}m {seconds}s"


def summarize(incidents: list[dict[str, Any]]) -> dict[str, Any]:
    """Count incidents by status and compute the average time to resolve."""
    counts = Counter(incident.get("status", "unknown") for incident in incidents)
    durations = [d for d in (time_to_resolve(i) for i in incidents) if d is not None]
    average = sum(durations, timedelta()) / len(durations) if durations else None
    return {
        "total": len(incidents),
        "active": counts["open"] + counts["awaiting_approval"],
        "resolved": counts["resolved"],
        "failed": counts["failed"],
        "average_time_to_resolve": average,
    }


def to_rows(incidents: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Build the table rows shown on the overview page."""
    verified_text = {True: "Yes", False: "No"}
    rows = []
    for incident in incidents:
        rows.append(
            {
                "Incident": str(incident.get("incident_id", ""))[:8],
                "Severity": str(incident.get("severity", "—")),
                "Status": str(incident.get("status", "—")),
                "Detected": str(incident.get("detected_at", "—")),
                "Action": str(incident.get("proposed_action", "—")),
                "Verified": verified_text.get(incident.get("verified"), "—"),
                "Time to resolve": format_duration(time_to_resolve(incident)),
            }
        )
    return rows