"""Pipeline that orchestrates the four war-room agents for one alert."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, AsyncIterator

from . import agents
from .documents import format_incident_document, format_lesson_document
from .memory import TEAM_BANK, service_bank

if TYPE_CHECKING:
    from .state import AppState

logger = logging.getLogger("oncall.orchestrator")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _add_message(incident: dict, agent: str, content: str, data: dict | None = None) -> dict:
    message = {"agent": agent, "content": content, "data": data or {}, "ts": _now()}
    incident["messages"].append(message)
    return {"incident_id": incident["id"], **message}


def _last_message(incident: dict, agent: str) -> dict | None:
    for message in reversed(incident.get("messages") or []):
        if message.get("agent") == agent:
            return message
    return None


async def investigate_alert(state: "AppState", alert_id: str) -> AsyncIterator[dict]:
    async with state.lock:
        alert = next((a for a in state.alerts if a["id"] == alert_id), None)
        if alert is None:
            yield {"type": "error", "message": f"Alert {alert_id} not found."}
            return
        if alert["status"] != "queued":
            yield {"type": "error", "message": f"Alert {alert_id} is already {alert['status']}. Reset the demo to replay it."}
            return

        incident_id = f"INC-{state.next_incident_number}"
        state.next_incident_number += 1
        incident: dict = {
            "id": incident_id,
            "alert_id": alert_id,
            "service": alert["service"],
            "title": alert["title"],
            "severity": alert["severity"],
            "status": "investigating",
            "created_at": _now(),
            "messages": [],
            "citations": [],
            "memory_written": [],
            "resolution_note": None,
            "postmortem": None,
        }
        state.incidents[incident_id] = incident
        state.incident_order.append(incident_id)
        alert["status"] = "investigating"
        alert["incident_id"] = incident_id
        yield {"type": "incident_created", "incident": incident}

        # 1. Triage -----------------------------------------------------
        yield {"type": "agent_start", "agent": "triage", "label": "Triage", "incident_id": incident_id}
        triage = await asyncio.to_thread(agents.run_triage, alert, state.llm)
        yield {"type": "agent_message", **_add_message(incident, "triage", triage["content"], {"mode": triage.get("mode")})}

        # 2. Historian (Hindsight memory recall) ------------------------
        yield {"type": "agent_start", "agent": "historian", "label": "Historian", "incident_id": incident_id}
        historian = await asyncio.to_thread(agents.run_historian, alert, state.memory, state.llm)
        incident["citations"] = historian.get("citations") or []
        yield {
            "type": "memory_recall",
            "incident_id": incident_id,
            "memories": historian.get("memories") or [],
            "citations": incident["citations"],
            "queries": historian.get("queries") or [],
        }
        yield {
            "type": "agent_message",
            **_add_message(incident, "historian", historian["content"], {
                "memories": historian.get("memories") or [],
                "queries": historian.get("queries") or [],
                "citations": incident["citations"],
                "mode": historian.get("mode"),
            }),
        }

        # 3. Remediation (plan awaiting human approval) ----------------
        yield {"type": "agent_start", "agent": "remediation", "label": "Remediation", "incident_id": incident_id}
        remediation = await asyncio.to_thread(agents.run_remediation, alert, historian, state.llm)
        remediation_data = {k: v for k, v in remediation.items() if k != "content"}
        yield {"type": "agent_message", **_add_message(incident, "remediation", remediation["content"], remediation_data)}

        incident["status"] = "awaiting_approval"
        alert["status"] = "awaiting_approval"
        yield {
            "type": "approval_required",
            "incident_id": incident_id,
            "incident": incident,
            "suggested_resolution": alert.get("suggested_resolution") or "",
        }


async def resolve_incident(state: "AppState", incident_id: str, resolution_note: str) -> AsyncIterator[dict]:
    async with state.lock:
        incident = state.incidents.get(incident_id)
        if incident is None:
            yield {"type": "error", "message": f"Incident {incident_id} not found."}
            return
        if incident["status"] != "awaiting_approval":
            yield {"type": "error", "message": f"Incident {incident_id} is {incident['status']}, not awaiting approval."}
            return
        alert = next((a for a in state.alerts if a["id"] == incident["alert_id"]), None)
        if alert is None:
            yield {"type": "error", "message": "Alert for this incident is missing."}
            return

        note = (resolution_note or "").strip() or "Resolved by the on-call engineer (no note provided)."
        incident["status"] = "resolving"
        incident["resolution_note"] = note
        alert["status"] = "resolving"

        investigation = {
            "triage": (_last_message(incident, "triage") or {}).get("content", ""),
            "historian": (_last_message(incident, "historian") or {}).get("content", ""),
            "remediation": (_last_message(incident, "remediation") or {}).get("content", ""),
            "cited_incidents": [c.get("incident_id") for c in incident.get("citations") or []],
        }

        # 4. Scribe writes the postmortem to memory --------------------
        yield {"type": "agent_start", "agent": "scribe", "label": "Scribe", "incident_id": incident_id}
        postmortem = await asyncio.to_thread(
            agents.run_scribe, alert, incident_id, investigation, note, state.llm,
        )
        incident["postmortem"] = {k: v for k, v in postmortem.items() if k != "content"}
        yield {
            "type": "agent_message",
            **_add_message(incident, "scribe", postmortem["content"], {"postmortem": incident["postmortem"]}),
        }

        svc_bank = service_bank(alert["service"])
        metadata = {
            "incident_id": incident_id,
            "service": alert["service"],
            "severity": alert["severity"],
            "date": (alert.get("detected_at") or _now())[:10],
        }
        documents = [
            {
                "bank": svc_bank,
                "content": format_incident_document(alert, incident_id, postmortem),
                "context": f"Resolved incident postmortem for {alert['service']}",
                "document_id": incident_id,
            },
            {
                "bank": TEAM_BANK,
                "content": format_lesson_document(incident_id, alert, postmortem),
                "context": "Cross-service incident lesson",
                "document_id": f"{incident_id}-lesson",
            },
        ]
        written: list[dict] = []
        for doc in documents:
            entry = await asyncio.to_thread(
                state.memory.retain,
                doc["bank"],
                doc["content"],
                incident_id=incident_id,
                service=alert["service"],
                context=doc["context"],
                document_id=doc["document_id"],
                metadata=metadata,
            )
            written.append(entry)
            yield {"type": "memory_write", "incident_id": incident_id, "memory": entry}

        incident["memory_written"] = written
        incident["status"] = "resolved"
        alert["status"] = "resolved"
        yield {
            "type": "incident_resolved",
            "incident": incident,
            "bank_counts": state.memory.bank_counts(),
        }


async def safe_stream(events: AsyncIterator[dict]) -> AsyncIterator[dict]:
    try:
        async for event in events:
            yield event
    except Exception as exc:  # keep the HTTP stream well-formed on failures
        logger.exception("stream failed")
        yield {"type": "error", "message": f"Pipeline error: {exc}"}
