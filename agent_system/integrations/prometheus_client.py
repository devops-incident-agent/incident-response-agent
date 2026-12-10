import math
import os

import httpx

ERROR_RATE_QUERY = """
(sum(rate(http_requests_total{job="demo_app",status=~"5.."}[1m])) or vector(0))
/ sum(rate(http_requests_total{job="demo_app"}[1m]))
"""


def get_error_rate() -> float | None:
    """Read the demo app's HTTP 5xx fraction from Prometheus."""
    base_url = os.getenv("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")

    response = httpx.get(
        f"{base_url}/api/v1/query",
        params={"query": ERROR_RATE_QUERY},
        timeout=5.0,
    )
    
    response.raise_for_status()

    payload = response.json()
    if payload["status"] != "success":
        raise RuntimeError(f"Prometheus query failed: {payload.get('error', 'unknown error')}")

    samples = payload["data"]["result"]
    if not samples:
        return None

    rate = float(samples[0]["value"][1])
    return rate if math.isfinite(rate) else None