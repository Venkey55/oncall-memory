"""FastAPI entrypoint: serves the war-room UI and streaming agent endpoints."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import ROOT
from .models import ResolveRequest
from .orchestrator import investigate_alert, resolve_incident, safe_stream
from .state import AppState

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("oncall.main")

STATIC_DIR = ROOT / "static"

app = FastAPI(title="On-Call Memory", description="Incident response agents that learn with Hindsight")
state = AppState()


def _ndjson(events: AsyncIterator[dict]) -> StreamingResponse:
    async def stream() -> AsyncIterator[str]:
        async for event in events:
            yield json.dumps(event, default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.get("/api/state")
def get_state() -> dict:
    return state.public_state()


@app.post("/api/alerts/{alert_id}/investigate")
def investigate(alert_id: str) -> StreamingResponse:
    return _ndjson(safe_stream(investigate_alert(state, alert_id)))


@app.post("/api/incidents/{incident_id}/resolve")
def resolve(incident_id: str, request: ResolveRequest) -> StreamingResponse:
    return _ndjson(safe_stream(resolve_incident(state, incident_id, request.resolution_note)))


@app.post("/api/demo/reset")
async def reset_demo() -> dict:
    return await state.reset()


@app.post("/api/memory/seed")
async def seed_memory_endpoint() -> dict:
    return await state.seed()


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(STATIC_DIR) / "index.html")
