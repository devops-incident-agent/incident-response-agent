from datetime import timedelta

from dashboard import incident_data
from dashboard.incident_data import (
    format_duration,
    summarize,
    time_to_resolve,
    to_rows,
)


def test_time_to_resolve_subtracts_detection_from_resolution():
    incident = {
        "detected_at": "2026-12-10T10:00:00+00:00",
        "resolved_at": "2026-12-10T10:06:30+00:00",
    }
    assert time_to_resolve(incident) == timedelta(minutes=6, seconds=30)


def test_time_to_resolve_is_none_when_not_resolved():
    assert time_to_resolve({"detected_at": "2026-12-10T10:00:00+00:00"}) is None


def test_format_duration():
    assert format_duration(timedelta(minutes=6, seconds=30)) == "6m 30s"
    assert format_duration(None) == "—"


def test_summarize_counts_statuses():
    incidents = [
        {"status": "open"},
        {"status": "awaiting_approval"},
        {"status": "resolved"},
        {"status": "failed"},
        {"status": "failed"},
    ]
    summary = summarize(incidents)
    assert summary["total"] == 5
    assert summary["active"] == 2
    assert summary["resolved"] == 1
    assert summary["failed"] == 2
    assert summary["average_time_to_resolve"] is None


def test_summarize_average_time_to_resolve():
    incidents = [
        {"detected_at": "2026-12-10T10:00:00+00:00", "resolved_at": "2026-12-10T10:04:00+00:00"},
        {"detected_at": "2026-12-10T11:00:00+00:00", "resolved_at": "2026-12-10T11:08:00+00:00"},
    ]
    assert summarize(incidents)["average_time_to_resolve"] == timedelta(minutes=6)


def test_to_rows_handles_missing_fields():
    rows = to_rows([{"incident_id": "abcdef123456"}])
    assert rows[0]["Incident"] == "abcdef12"
    assert rows[0]["Status"] == "—"
    assert rows[0]["Verified"] == "—"


def test_load_incidents_reads_live_api(monkeypatch):
    import httpx

    def get(url, timeout):
        assert url.endswith("/incidents")
        return httpx.Response(200, json=[], request=httpx.Request("GET", url))

    monkeypatch.setattr(incident_data.httpx, "get", get)
    assert incident_data.load_incidents() == []
