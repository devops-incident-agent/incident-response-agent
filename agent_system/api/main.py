"""Local API that polls Prometheus and serves MongoDB incident records."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, StrictBool

from agent_system.db.incidents import IncidentStore
from agent_system.graph.workflow import decide, scan

logger = logging.getLogger(__name__)


async def poll(store, stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(scan, store)
        except Exception:
            logger.exception("Incident monitor check failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=15)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv()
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


@app.get("/incidents")
def list_incidents(request: Request):
    return request.app.state.store.list_incidents()


@app.post("/incidents/{incident_id}/decision")
def record_decision(incident_id: str, decision: RecoveryDecision, request: Request):
    try:
        result = decide(request.app.state.store, incident_id, decision.approved)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if result is None:
        raise HTTPException(status_code=409, detail="Incident is not awaiting approval")
    return result
