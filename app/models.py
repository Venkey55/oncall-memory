from __future__ import annotations

from pydantic import BaseModel, Field


class Alert(BaseModel):
    id: str
    service: str
    title: str
    severity: str = "SEV-2"
    detected_at: str = ""
    summary: str = ""
    signals: list[str] = Field(default_factory=list)
    metrics: dict[str, str] = Field(default_factory=dict)
    runbook: str = ""
    demo_stage: str = ""
    demo_hint: str = ""
    suggested_resolution: str = ""
    probable_root_cause: str = ""
    dead_ends: str = ""
    prevention: str = ""


class HistoricalIncident(BaseModel):
    id: str
    date: str
    service: str
    severity: str = "SEV-2"
    title: str
    symptoms: str = ""
    signals: list[str] = Field(default_factory=list)
    root_cause: str = ""
    resolution: str = ""
    what_worked: str = ""
    what_did_not_work: str = ""
    runbook: str = ""
    mttr_mins: int = 0
    tags: list[str] = Field(default_factory=list)


class ResolveRequest(BaseModel):
    resolution_note: str = ""
