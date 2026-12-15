"""Seed Hindsight memory banks with the historical incident backlog."""
from __future__ import annotations

import logging

from .config import load_settings
from .data import load_seed_incidents
from .documents import format_historical_document, format_historical_lesson
from .memory import MemoryService, TEAM_BANK, service_bank

logger = logging.getLogger("oncall.seed")


def seed_memory(memory: MemoryService, incidents: list[dict] | None = None) -> list[dict]:
    incidents = incidents if incidents is not None else load_seed_incidents()
    existing_ids = {e.get("incident_id") for e in memory.ledger()}
    entries: list[dict] = []
    for inc in incidents:
        inc_id = inc["id"]
        if inc_id in existing_ids:
            continue
        service = inc["service"]
        timestamp = f"{inc.get('date', '2026-01-01')}T12:00:00Z"
        metadata = {"incident_id": inc_id, "service": service, "date": inc.get("date", "")}
        for bank, content, context, doc_id in (
            (service_bank(service), format_historical_document(inc), "Historical incident postmortem", inc_id),
            (TEAM_BANK, format_historical_lesson(inc), "Cross-service incident lesson", f"{inc_id}-lesson"),
        ):
            try:
                entry = memory.retain(
                    bank,
                    content,
                    incident_id=inc_id,
                    service=service,
                    context=context,
                    document_id=doc_id,
                    timestamp=timestamp,
                    metadata=metadata,
                )
                entries.append(entry)
            except Exception as exc:
                logger.warning("seed retain failed for %s (%s): %s", inc_id, bank, exc)
    return entries


if __name__ == "__main__":
    settings = load_settings()
    svc = MemoryService(settings)
    seeded = seed_memory(svc)
    print(f"Memory mode: {svc.mode}")
    print(f"Seeded {len(seeded)} memories. Bank counts: {svc.bank_counts()}")
