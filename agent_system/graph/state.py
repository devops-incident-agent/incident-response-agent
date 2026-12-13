from typing import Literal, TypedDict


class IncidentState(TypedDict, total=False):
    # Monitoring Agent
    incident_id: str
    severity: Literal["low", "medium", "high", "critical"]
    metrics: dict
    status: Literal["open", "awaiting_approval", "resolved", "failed"]
    scrape_url: str
    monitored_service_id: str
    service_name: str
    environment: str
    prometheus_job: str
    prometheus_instance: str
    error_threshold: float
    service_config: dict
    stage_note: str
    log_source_note: str
    diagnosis_attempted_at: str
    investigation_status: Literal["pending", "running", "completed", "failed"]
    langsmith_run_id: str
    langsmith_verification_run_id: str
    verification_error_rate: float | None
    detected_at: str  # ISO time

    # Log Analysis Agent
    logs: list[str]
    commits: list[dict]
    deployment: dict
    error_summary: str

    # Root Cause Agent
    root_cause: str
    evidence: list[str]
    demo_fault_mode: Literal["errors"]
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
    recovery_reason: str
    service_id: str
    provider: Literal["manual", "azure", "render"]
    rollback_slot: str
    approved: bool | None
    approved_at: str  # ISO time
    action_result: str

    # Verification Agent
    verified: bool | None
    resolved_at: str  # ISO time

    # LangGraph routing
    retries: int
