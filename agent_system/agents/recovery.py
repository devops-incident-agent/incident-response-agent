"""Recovery Agent contract and deterministic action-selection policy."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Literal

from agent_system.graph.state import IncidentState

RecoveryAction = Literal["rollback", "restart", "none"]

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
