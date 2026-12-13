"""Local API that polls Prometheus and serves MongoDB incident records."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from httpx import HTTPError
from pydantic import BaseModel, StrictBool
from pymongo.errors import DuplicateKeyError

from agent_system.adapters.azure import AzureRecoveryError
from agent_system.adapters.render import RenderClientError
from agent_system.db.incidents import IncidentStore
from agent_system.graph.workflow import decide, prometheus_target, scan, service_target
from agent_system.integrations.prometheus_client import get_error_rate
from agent_system.services import MonitoredService, RecoveryPolicy, ServiceInput

logger = logging.getLogger(__name__)


async def poll(store, stop):
    concurrency = asyncio.Semaphore(4)

    async def scan_service(service=None):
        async with concurrency:
            if stop.is_set():
                return
            try:
                await asyncio.to_thread(scan, store, service)
            except Exception:
                logger.exception("Incident monitor check failed for %s", service.id if service else "demo_app")

    while not stop.is_set():
        try:
            services = [
                MonitoredService.model_validate(record)
                for record in await asyncio.to_thread(store.list_services)
            ]
            scans = [scan_service(service) for service in services]
            if not services:
                scans.append(scan_service())
            await asyncio.gather(*scans)
        except Exception:
            logger.exception("Could not load monitored services")
        try:
            await asyncio.wait_for(stop.wait(), timeout=15)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv()
    os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
    os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
    if (
        os.getenv("LANGSMITH_TRACING", "").strip().lower() == "true"
        and not os.getenv("LANGSMITH_API_KEY", "").strip()
    ):
        logger.info("LangSmith tracing is inactive until LANGSMITH_API_KEY is configured.")
        os.environ["LANGSMITH_TRACING"] = "false"
    store = IncidentStore(
        os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017"),
        os.getenv("MONGODB_DB", "incident_agent"),
    )
    app.state.store = store
    stop = asyncio.Event()
    worker = asyncio.create_task(poll(store, stop))
    try:
        yield
    finally:
        stop.set()
        await worker
        store.client.close()


app = FastAPI(title="Incident Response API", lifespan=lifespan)


class RecoveryDecision(BaseModel):
    approved: StrictBool


@app.get("/services", response_model=list[MonitoredService])
def list_services(request: Request):
    return request.app.state.store.list_services()


@app.get("/services/{service_id}/health")
def service_health(service_id: str, request: Request):
    record = request.app.state.store.get_service(service_id)
    if not record:
        raise HTTPException(status_code=404, detail="This service is no longer registered.")
    service = MonitoredService.model_validate(record)
    try:
        target = service_target(service)
        if not target:
            return {"status": "unavailable", "error_rate": None, "threshold": service.error_threshold}
        rate = get_error_rate(service.prometheus_job, target["labels"]["instance"])
    except (HTTPError, RuntimeError) as error:
        raise HTTPException(status_code=502, detail="Could not read the live Prometheus metrics.") from error
    if rate is None:
        status = "no_traffic"
    elif rate > service.error_threshold:
        status = "elevated"
    else:
        status = "healthy"
    return {"status": status, "error_rate": rate, "threshold": service.error_threshold}


@app.post("/services", response_model=MonitoredService, status_code=201)
def register_service(service: ServiceInput, request: Request):
    try:
        target = prometheus_target(service.prometheus_job)
        if not target:
            raise ValueError("The Prometheus job must have exactly one healthy target.")
        if not target["labels"].get("instance"):
            raise ValueError("The Prometheus target must have an instance label.")
        adapter = service.adapter()
        adapter.validate_target(target["scrapeUrl"])
        registered = MonitoredService(
            **service.model_dump(),
            id=str(uuid4()),
            scrape_url=target["scrapeUrl"],
            azure_resource=adapter.service_id.lower(),
        )
        request.app.state.store.add_service(registered.model_dump())
        return registered
    except DuplicateKeyError as error:
        raise HTTPException(status_code=409, detail="This job, target, or Azure app is already registered.") from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (HTTPError, AzureRecoveryError) as error:
        logger.warning("Service registration preflight failed: %s", error)
        raise HTTPException(status_code=502, detail="Could not validate the Prometheus target or Azure app.") from error


@app.get("/incidents")
def list_incidents(request: Request):
    return request.app.state.store.list_incidents()


@app.patch("/services/{service_id}/recovery-policy", response_model=MonitoredService)
def update_recovery_policy(service_id: str, policy: RecoveryPolicy, request: Request):
    result = request.app.state.store.update_service_policy(service_id, policy.model_dump())
    if result is None:
        raise HTTPException(status_code=404, detail="This service is no longer registered.")
    return result


@app.post("/incidents/{incident_id}/decision")
def record_decision(incident_id: str, decision: RecoveryDecision, request: Request):
    try:
        result = decide(request.app.state.store, incident_id, decision.approved)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (HTTPError, RenderClientError, AzureRecoveryError) as error:
        logger.warning("Recovery preflight failed for %s: %s", incident_id, error)
        raise HTTPException(
            status_code=502,
            detail=str(error) if isinstance(error, AzureRecoveryError)
            else "Could not validate the monitored service.",
        ) from error
    if result is None:
        raise HTTPException(status_code=409, detail="Incident is not awaiting approval")
    return result
