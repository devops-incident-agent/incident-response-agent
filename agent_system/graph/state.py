from typing import Literal, TypedDict


class IncidentState(TypedDict, total=False):
    incident_id: str
    severity: Literal["low", "medium", "high", "critical"]
    metrics: dict            # from Monitoring Agent
    logs: list[str]
    commits: list[dict]      # from GitHub
    deployment: dict         # from Render
    error_summary: str       # Log Analysis Agent
    root_cause: str          # Root Cause Agent
    evidence: list[str]
    proposed_action: Literal["rollback", "restart", "none"]
    approved: bool | None # human-in-the-loop
    action_result: str
    verified: bool | None # Verification Agent
    retries: int