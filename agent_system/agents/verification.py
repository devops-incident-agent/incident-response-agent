
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

import httpx

from agent_system.agents.monitoring import ERROR_RATE_THRESHOLD
from agent_system.graph.state import IncidentState
from agent_system.integrations.prometheus_client import get_error_rate

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 4
WAIT_SECONDS = 15 


def _read_error_rate() -> float | None:
    try:
        return get_error_rate()
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("Could not read error rate from Prometheus: %s", exc)
        return None


def verification(
    state: IncidentState,
    *,
    attempts: int = MAX_ATTEMPTS,
    wait_seconds: float = WAIT_SECONDS,
) -> IncidentState:
    for attempt in range(attempts):
        rate = _read_error_rate()
        if rate is not None and rate <= ERROR_RATE_THRESHOLD:
            return {
                "verified": True,
                "status": "resolved",
                "resolved_at": datetime.now(UTC).isoformat(),
            }
        if attempt < attempts - 1:
            time.sleep(wait_seconds)

    return {"verified": False, "status": "failed"}


def verify(state: IncidentState) -> IncidentState:
    
    return verification(state)