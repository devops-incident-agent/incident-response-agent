"""Recovery Agent contract and deterministic action-selection policy."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.types import interrupt

from agent_system.graph.state import IncidentState

RecoveryAction = Literal["rollback", "restart", "none"]

ACTIONABLE_ACTIONS: frozenset[str] = frozenset({"rollback", "restart"})
VALID_ACTIONS: frozenset[str] = frozenset({"rollback", "restart", "none"})
VALID_FAILURE_TYPES: frozenset[str] = frozenset(
    {
        "bad_deployment",
        "code_bug",
        "resource_exhaustion",
        "dependency_failure",
        "configuration",
        "unknown",
    }
)
MIN_CONFIDENCE = 0.5

_INCONCLUSIVE_MARKERS = (
    "unknown",
    "unable to determine",
    "insufficient",
    "inconclusive",
    "cannot determine",
    "undetermined",
)
_ROLLBACK_KEYWORDS = (
    "bad deployment",
    "bad deploy",
    "deployment",
    "deploy",
    "release",
    "commit",
    "regression",
    "code bug",
    "keyerror",
    "traceback",
    "syntaxerror",
    "introduced in",
)
_RESTART_KEYWORDS = (
    "memory leak",
    "out of memory",
    "oom",
    "resource exhaustion",
    "cpu",
    "hung",
    "deadlock",
    "connection pool",
    "timeout",
    "slow",
    "latency",
    "worker",
    "crash",
)


def explain_recovery_decision(state: IncidentState | Mapping[str, Any]) -> tuple[RecoveryAction, str]:
    """Validate diagnosis fields in state and return `(action, reason)`.

    Policy:
    - Missing, malformed, inconclusive, or low-confidence diagnoses -> `"none"`.
    - `bad_deployment` or `code_bug` -> `"rollback"`.
    - `resource_exhaustion` or `dependency_failure` -> `"restart"`.
    - `configuration` with a `suspect_commit` -> `"rollback"`; otherwise `"none"`.
    - When `failure_type` is omitted, infer conservatively from `root_cause` text.
    """
    if not isinstance(state, Mapping):
        return "none", "Incident state must be a mapping."

    raw_root_cause = state.get("root_cause")
    if not isinstance(raw_root_cause, str) or not raw_root_cause.strip():
        return "none", "Root cause is missing or empty."

    root_cause_text = raw_root_cause.strip()
    lowered = root_cause_text.lower()

    if any(marker in lowered for marker in _INCONCLUSIVE_MARKERS):
        return "none", "Root cause is inconclusive."

    confidence_error = _validate_confidence(state.get("confidence"))
    if confidence_error is not None:
        return "none", confidence_error

    raw_failure_type = state.get("failure_type")
    if raw_failure_type is not None:
        return _decide_from_failure_type(raw_failure_type, state.get("suspect_commit"))

    return _decide_from_text(lowered)


def select_recovery_action(state: IncidentState | Mapping[str, Any]) -> RecoveryAction:
    """Return the recommended recovery action (`rollback`, `restart`, or `none`)."""
    action, _ = explain_recovery_decision(state)
    return action


def propose_recovery(state: IncidentState) -> IncidentState:
    """Return the proposed recovery state update without external side effects.

    Writes `proposed_action` (`rollback`, `restart`, or `none`). When the action
    is `none`, also records `action_result` explaining why no recovery is proposed.
    """
    action, reason = explain_recovery_decision(state)
    if action == "none":
        return {
            "proposed_action": "none",
            "action_result": f"No recovery action taken: {reason}",
        }
    return {"proposed_action": action}


def is_action_approved(state: IncidentState | Mapping[str, Any]) -> bool:
    """Return True only when an actionable recovery is explicitly approved."""
    return (
        isinstance(state, Mapping)
        and state.get("proposed_action") in ACTIONABLE_ACTIONS
        and state.get("approved") is True
    )


def approval_gate(state: IncidentState) -> IncidentState:
    """Pause for human approval before an actionable recovery can proceed.

    Never defaults `approved` to True and never triggers Render calls. Records
    `approved_at` in UTC ISO-8601 format only when approval is explicitly granted.
    """
    if not isinstance(state, Mapping):
        return {
            "proposed_action": "none",
            "action_result": "No recovery action taken: Incident state must be a mapping.",
        }

    proposed_action = state.get("proposed_action")
    if proposed_action not in ACTIONABLE_ACTIONS:
        if proposed_action == "none" and state.get("action_result"):
            return {}
        return {
            "proposed_action": "none",
            "action_result": "No recovery action taken: no actionable recovery proposed.",
        }

    approved = state.get("approved")
    if approved is True:
        existing_ts = state.get("approved_at")
        approved_at = (
            existing_ts
            if isinstance(existing_ts, str) and existing_ts.strip()
            else datetime.now(UTC).isoformat()
        )
        return {"approved": True, "approved_at": approved_at}

    if approved is False:
        return _rejected_update(proposed_action)

    if approved is not None:
        return {
            "approved": None,
            "action_result": (
                f"Recovery action '{proposed_action}' is awaiting explicit boolean approval."
            ),
        }

    payload = {
        "incident_id": state.get("incident_id"),
        "proposed_action": proposed_action,
        "root_cause": state.get("root_cause", ""),
        "failure_type": state.get("failure_type", "unknown"),
        "confidence": state.get("confidence"),
        "suspect_commit": state.get("suspect_commit", ""),
    }
    try:
        decision = interrupt(payload)
    except RuntimeError as exc:
        if "outside of a runnable context" not in str(exc):
            raise
        return _pending_update(proposed_action)

    parsed = _parse_approval_decision(decision)
    if parsed is True:
        return {"approved": True, "approved_at": datetime.now(UTC).isoformat()}
    if parsed is False:
        return _rejected_update(proposed_action)
    return _pending_update(proposed_action)


def _pending_update(proposed_action: str) -> IncidentState:
    return {
        "approved": None,
        "action_result": f"Recovery action '{proposed_action}' is awaiting human approval.",
    }


def _rejected_update(proposed_action: str) -> IncidentState:
    return {
        "approved": False,
        "action_result": f"Recovery action '{proposed_action}' rejected by human operator.",
    }


def _parse_approval_decision(decision: Any) -> bool | None:
    if isinstance(decision, bool):
        return decision
    if isinstance(decision, Mapping):
        approved = decision.get("approved")
        if isinstance(approved, bool):
            return approved
    return None


def _validate_confidence(confidence: Any) -> str | None:
    if confidence is None:
        return None
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return "Diagnosis confidence is malformed."
    if not math.isfinite(confidence) or not (0.0 <= confidence <= 1.0):
        return "Diagnosis confidence is out of range [0.0, 1.0]."
    if confidence < MIN_CONFIDENCE:
        return f"Diagnosis confidence {confidence:.2f} is below {MIN_CONFIDENCE:.2f}."
    return None


def _decide_from_failure_type(
    failure_type: Any,
    suspect_commit: Any,
) -> tuple[RecoveryAction, str]:
    if not isinstance(failure_type, str) or failure_type not in VALID_FAILURE_TYPES:
        return "none", "Diagnosis failure_type is unrecognized."
    if failure_type in {"bad_deployment", "code_bug"}:
        return "rollback", f"Failure type '{failure_type}' indicates a faulty release or code change."
    if failure_type in {"resource_exhaustion", "dependency_failure"}:
        return "restart", f"Failure type '{failure_type}' is a candidate for service restart."
    if failure_type == "configuration":
        if isinstance(suspect_commit, str) and suspect_commit.strip():
            return (
                "rollback",
                "Configuration regression linked to suspect commit; rollback recommended.",
            )
        return (
            "none",
            "Configuration issue without a suspect commit requires manual configuration update.",
        )
    return "none", "Failure type 'unknown' does not support automated recovery."


def _decide_from_text(lowered_root_cause: str) -> tuple[RecoveryAction, str]:
    if any(keyword in lowered_root_cause for keyword in _ROLLBACK_KEYWORDS):
        return "rollback", "Root cause text indicates a deployment or code regression."
    if any(keyword in lowered_root_cause for keyword in _RESTART_KEYWORDS):
        return "restart", "Root cause text indicates transient runtime degradation."
    return "none", "Root cause text does not match an automated recovery rule."
