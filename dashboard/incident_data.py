"""Data access and calculations for the incident dashboard """
from __future__ import annotations

import os
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import httpx

API_URL = os.getenv("INCIDENT_API_URL", "http://127.0.0.1:8765").rstrip("/")


def load_incidents() -> list[dict[str, Any]]:
    """Read live incidents from the workflow API."""
    response = httpx.get(f"{API_URL}/incidents", timeout=5)
    response.raise_for_status()
    return response.json()


def load_services() -> list[dict[str, Any]]:
    response = httpx.get(f"{API_URL}/services", timeout=5)
    response.raise_for_status()
    return response.json()


def load_service_health(service_id: str) -> dict[str, Any]:
    response = httpx.get(f"{API_URL}/services/{service_id}/health", timeout=12)
    response.raise_for_status()
    return response.json()


def register_service(settings: dict[str, Any]) -> None:
    response = httpx.post(f"{API_URL}/services", json=settings, timeout=195)
    response.raise_for_status()


def update_recovery_policy(service_id: str, policy: dict[str, Any]) -> None:
    response = httpx.patch(f"{API_URL}/services/{service_id}/recovery-policy", json=policy, timeout=5)
    response.raise_for_status()


def record_decision(incident_id: str, approved: bool) -> None:
    response = httpx.post(
        f"{API_URL}/incidents/{incident_id}/decision",
        json={"approved": approved},
        timeout=375,
    )
    response.raise_for_status()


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
                "Service": str(incident.get("service_name", "Legacy monitor")),
                "Environment": str(incident.get("environment", "—")),
                "Severity": str(incident.get("severity", "—")),
                "Status": str(incident.get("status", "—")),
                "Detected": str(incident.get("detected_at", "—")),
                "Action": str(incident.get("proposed_action", "—")),
                "Verified": verified_text.get(incident.get("verified"), "—"),
                "Time to resolve": format_duration(time_to_resolve(incident)),
            }
        )
    return rows
