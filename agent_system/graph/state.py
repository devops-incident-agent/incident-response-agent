from typing import Literal, TypedDict


class IncidentState(TypedDict, total=False):
    # Monitoring Agent
    incident_id: str
    severity: Literal["low", "medium", "high", "critical"]
    metrics: dict
    status: Literal["open", "awaiting_approval", "resolved", "failed"]
    detected_at: str  # ISO time

    # Log Analysis Agent
    logs: list[str]
    commits: list[dict]
    deployment: dict
    error_summary: str

    # Root Cause Agent
    root_cause: str
    evidence: list[str]
    failure_type: Literal[
        "bad_deployment",
        "code_bug",
        "resource_exhaustion",
        "dependency_failure",
        "configuration",
        "unknown",
    ]
    suspect_commit: str
    confidence: float # 0.0 - 1.0

    # Recovery Agent + human approval
    proposed_action: Literal["rollback", "restart", "none"]
    approved: bool | None
    approved_at: str  # ISO time
    action_result: str

    # Verification Agent
    verified: bool | None
    resolved_at: str  # ISO time

    # LangGraph routing
    retries: int
