import pytest

from agent_system.agents import monitoring


@pytest.mark.parametrize("error_rate", [0.0, 0.05, None])
def test_monitor_leaves_state_unchanged(monkeypatch, error_rate):
    monkeypatch.setattr(monitoring, "get_error_rate", lambda: error_rate)

    assert monitoring.monitor({}) == {}


def test_monitor_opens_incident(monkeypatch):
    monkeypatch.setattr(monitoring, "get_error_rate", lambda: 0.10)

    incident = monitoring.monitor({})

    assert incident["incident_id"]
    assert incident["severity"] == "high"
    assert incident["metrics"] == {"error_rate": 0.10}
    assert incident["detected_at"]
    assert incident["status"] == "open"


def test_monitor_preserves_open_incident(monkeypatch):
    monkeypatch.setattr(monitoring, "get_error_rate", lambda: 0.10)
    state = {"incident_id": "existing-incident", "status": "open"}

    assert monitoring.monitor(state) == {}