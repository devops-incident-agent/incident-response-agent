import httpx
import pytest

from agent_system.agents import verification as verification_module
from agent_system.agents.verification import verification


@pytest.mark.parametrize("error_rate", [0.0, 0.01, 0.05])
def test_healthy_rate_resolves(monkeypatch, error_rate):
    monkeypatch.setattr(verification_module, "get_error_rate", lambda: error_rate)

    result = verification({}, wait_seconds=0)

    assert result["verified"] is True
    assert result["status"] == "resolved"
    assert result["resolved_at"]


@pytest.mark.parametrize("error_rate", [0.06, 0.12, None])
def test_bad_or_missing_rate_fails(monkeypatch, error_rate):
    monkeypatch.setattr(verification_module, "get_error_rate", lambda: error_rate)

    result = verification({}, attempts=2, wait_seconds=0)

    assert result == {"verified": False, "status": "failed", "verification_error_rate": error_rate}


def test_prometheus_error_counts_as_failed(monkeypatch):
    def broken():
        raise httpx.ConnectError("prometheus is down")

    monkeypatch.setattr(verification_module, "get_error_rate", broken)

    result = verification({}, attempts=2, wait_seconds=0)

    assert result == {"verified": False, "status": "failed", "verification_error_rate": None}


def test_recovers_on_second_check(monkeypatch):
    readings = iter([0.12, 0.01])  # bad first, then good
    monkeypatch.setattr(verification_module, "get_error_rate", lambda: next(readings))

    result = verification({}, attempts=3, wait_seconds=0)

    assert result["verified"] is True
    assert result["status"] == "resolved"
