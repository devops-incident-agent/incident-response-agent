import pytest

from agent_system.adapters.render import RenderAdapter
from agent_system.agents.recovery import (
    VALID_ACTIONS,
    explain_recovery_decision,
    propose_recovery,
    select_recovery_action,
)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            {
                "root_cause": "Recent deploy introduced KeyError in /checkout.",
                "failure_type": "bad_deployment",
                "confidence": 0.9,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Uncaught TypeError in order total calculation.",
                "failure_type": "code_bug",
                "confidence": 0.85,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Worker memory usage reached limit and stalled.",
                "failure_type": "resource_exhaustion",
                "confidence": 0.8,
            },
            "restart",
        ),
        (
            {
                "root_cause": "Database connection pool exhausted after network blip.",
                "failure_type": "dependency_failure",
                "confidence": 0.75,
            },
            "restart",
        ),
        (
            {
                "root_cause": "The DB_URL environment variable is missing.",
                "failure_type": "configuration",
                "suspect_commit": "a1b2c3d4",
                "confidence": 0.95,
            },
            "rollback",
        ),
        (
            {
                "root_cause": "Missing STRIPE_API_KEY secret in Render dashboard.",
                "failure_type": "configuration",
                "suspect_commit": "",
                "confidence": 0.9,
            },
            "none",
        ),
        (
            {
                "root_cause": "Logs do not show a clear failure.",
                "failure_type": "unknown",
                "confidence": 0.6,
            },
            "none",
        ),
    ],
)
def test_select_recovery_action_by_failure_type(state, expected):
    action, reason = explain_recovery_decision(state)
    assert action == expected
    assert action in VALID_ACTIONS
    assert reason


@pytest.mark.parametrize(
    ("root_cause", "expected"),
    [
        ("Bad deployment caused 500 errors on /checkout", "rollback"),
        ("Regression introduced in commit a1b2c3d4", "rollback"),
        ("Memory leak caused worker crash", "restart"),
        ("Slow responses and request timeout under load", "restart"),
        ("Upstream payment provider outage", "none"),
    ],
)
def test_select_recovery_action_text_fallback(root_cause, expected):
    assert select_recovery_action({"root_cause": root_cause}) == expected


@pytest.mark.parametrize(
    "bad_state",
    [
        {},
        {"root_cause": ""},
        {"root_cause": "   "},
        {"root_cause": None},
        {"root_cause": 123},
        {"root_cause": "Unable to determine the root cause from the available evidence."},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 0.49},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": True},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": "high"},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": float("nan")},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 1.2},
        {"root_cause": "Bad deploy", "failure_type": "not_a_real_type", "confidence": 0.9},
        "not-a-mapping",
    ],
)
def test_select_recovery_action_invalid_or_uncertain_returns_none(bad_state):
    action, reason = explain_recovery_decision(bad_state)
    assert action == "none"
    assert reason


def test_select_recovery_action_accepts_confidence_boundary():
    assert (
        select_recovery_action(
            {
                "root_cause": "Faulty release on checkout",
                "failure_type": "bad_deployment",
                "confidence": 0.5,
            }
        )
        == "rollback"
    )


def test_propose_recovery_rollback_and_restart_do_not_set_approval_or_call_render(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("RenderAdapter must not be called during recommendation")

    monkeypatch.setattr(RenderAdapter, "__init__", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "rollback", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "restart", fail_if_called)

    rollback_update = propose_recovery(
        {
            "root_cause": "Latest deploy broke /checkout.",
            "failure_type": "bad_deployment",
            "confidence": 0.9,
        }
    )
    assert rollback_update == {"proposed_action": "rollback"}

    restart_update = propose_recovery(
        {
            "root_cause": "Worker memory exhausted under load.",
            "failure_type": "resource_exhaustion",
            "confidence": 0.85,
        }
    )
    assert restart_update == {"proposed_action": "restart"}


@pytest.mark.parametrize(
    "state",
    [
        {},
        {"root_cause": "Unable to determine root cause.", "failure_type": "unknown"},
        {"root_cause": "Bad deploy", "failure_type": "bad_deployment", "confidence": 0.2},
    ],
)
def test_propose_recovery_none_skips_render_and_records_reason(monkeypatch, state):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("RenderAdapter must not be called when action is none")

    monkeypatch.setattr(RenderAdapter, "__init__", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "rollback", fail_if_called)
    monkeypatch.setattr(RenderAdapter, "restart", fail_if_called)

    update = propose_recovery(state)
    assert update["proposed_action"] == "none"
    assert update["action_result"].startswith("No recovery action taken:")
    assert "approved" not in update
    assert "approved_at" not in update
