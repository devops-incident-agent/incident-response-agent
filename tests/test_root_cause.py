
import json

import agent_system.agents.root_cause as root_cause_module
from agent_system.agents.root_cause import RootCauseResult, root_cause

# ============================================================
# 1. INCIDENT DATA
# ============================================================

incident = {
    "incident_id": "INC-001",
    "severity": "critical",
    "status": "open",

    "metrics": {
        "cpu_usage": 45.2,
        "memory_usage": 62.5,
        "error_rate": 35.8,
        "response_time_ms": 8500,
    },

    "logs": [
        "2026-12-10 10:00:01 INFO Application started successfully.",
        "2026-12-10 10:01:12 ERROR Database connection failed: missing DB_URL environment variable.",
        "2026-12-10 10:01:15 ERROR sqlalchemy.exc.OperationalError: could not connect to database.",
        "2026-12-10 10:01:20 ERROR HTTP 500 Internal Server Error on /api/users.",
        "2026-12-10 10:02:05 ERROR Database connection timeout after 30 seconds.",
        "2026-12-10 10:02:30 ERROR HTTP 500 Internal Server Error on /api/orders.",
    ],

    "error_summary": (
        "Application is experiencing database connection failures "
        "and HTTP 500 errors. Database connections fail because "
        "the DB_URL environment variable is missing."
    ),

    "commits": [
        {
            "sha": "a1b2c3d4e5f6789012345678901234567890abcd",
            "message": "Update database configuration environment variable",
            "author": "Ahmed",
            "changed_files": [
                {
                    "filename": "app/database.py",
                    "status": "modified",
                    "patch": (
                        "-DATABASE_URL = os.getenv('DATABASE_URL')\n"
                        "+DATABASE_URL = os.getenv('DB_URL')"
                    ),
                }
            ],
        },
        {
            "sha": "f1e2d3c4b5a697887766554433221100aabbccdd",
            "message": "Update frontend dashboard styling",
            "author": "Developer",
            "changed_files": [
                {
                    "filename": "frontend/dashboard.css",
                    "status": "modified",
                    "patch": "Updated dashboard styles.",
                }
            ],
        },
    ],

    "deployment": {
        "id": "dep-123",
        "status": "success",
        "commit": "a1b2c3d4e5f6789012345678901234567890abcd",
        "environment": "production",
        "timestamp": "2026-12-10T10:00:00Z",
    },
}


# ============================================================
# 2. TEST ROOT CAUSE AGENT
# ============================================================

def test_root_cause(monkeypatch):

    class FakeAgent:
        def invoke(self, payload):
            assert "INC-001" in payload["messages"][0]["content"]
            return {
                "structured_response": RootCauseResult(
                    root_cause="The DB_URL environment variable is missing.",
                    evidence=["missing DB_URL environment variable"],
                    failure_type="configuration",
                    suspect_commit="a1b2c3d4",
                    confidence=0.95,
                )
            }

    monkeypatch.setattr(root_cause_module, "_build_agent", lambda state: FakeAgent())

    print("\n" + "=" * 60)
    print("ROOT CAUSE AGENT - INTEGRATION TEST")
    print("=" * 60)

    print(f"\nIncident ID: {incident['incident_id']}")
    print(f"Severity: {incident['severity']}")

    # Execute Root Cause Agent
    print("\nRunning Root Cause Agent...")

    result = root_cause(incident)

    # ========================================================
    # 3. DISPLAY RESULT
    # ========================================================

    print("\n" + "=" * 60)
    print("ROOT CAUSE DIAGNOSIS")
    print("=" * 60)

    print(json.dumps(result, indent=4))

    # ========================================================
    # 4. VALIDATE RESULT
    # ========================================================

    required_fields = [
        "root_cause",
        "evidence",
        "failure_type",
        "suspect_commit",
        "confidence",
    ]

    for field in required_fields:
        assert field in result, f"Missing field: {field}"

    assert isinstance(result["root_cause"], str)
    assert len(result["root_cause"]) > 0

    assert isinstance(result["evidence"], list)
    assert len(result["evidence"]) > 0

    assert result["failure_type"] in [
        "bad_deployment",
        "code_bug",
        "resource_exhaustion",
        "dependency_failure",
        "configuration",
        "unknown",
    ]

    assert isinstance(result["confidence"], (int, float))
    assert 0.0 <= result["confidence"] <= 1.0

    assert isinstance(result["suspect_commit"], str)

    # ========================================================
    # 5. DISPLAY TEST STATUS
    # ========================================================

    print("\n" + "=" * 60)
    print("ALL BASIC VALIDATION CHECKS PASSED!")
    print("=" * 60)


if __name__ == "__main__":
    test_root_cause()


def test_local_demo_diagnosis_requires_explicit_marker_and_local_target(monkeypatch):
    from agent_system.agents.recovery import propose_recovery
    from agent_system.graph.workflow import diagnose

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    error = "ERROR Checkout failed: KeyError 'discount_code' in apply_discount()"
    incident = {
        "scrape_url": "http://host.docker.internal:8000/metrics/",
        "logs": [f"{error} [demo_fault_mode=errors]"],
    }

    diagnosis = diagnose(incident)
    assert diagnosis["confidence"] == 1.0
    assert diagnosis["failure_type"] == "configuration"
    assert diagnosis["suspect_commit"] == ""
    assert diagnosis["evidence"] == incident["logs"]
    recovery = propose_recovery(diagnosis)
    assert recovery["proposed_action"] == "none"
    assert "FAULT_MODE=none" in recovery["action_result"]

    for unrelated in (
        {**incident, "logs": [error]},
        {**incident, "scrape_url": "https://example.com/metrics/"},
    ):
        assert "demo_fault_mode" not in diagnose(unrelated)
