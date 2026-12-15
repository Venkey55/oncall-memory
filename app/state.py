"""Application state shared by the FastAPI routes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from .config import Settings, load_settings
from .data import load_alerts, load_seed_incidents
from .llm import LLMClient
from .memory import MemoryService, TEAM_BANK, service_bank
from .seed import seed_memory


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AppState:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        self.memory = MemoryService(self.settings)
        self.llm = LLMClient(self.settings)
        self.lock = asyncio.Lock()
        self.alerts: list[dict] = []
        self.incidents: dict[str, dict] = {}
        self.incident_order: list[str] = []
        self.next_incident_number = 2101
        self.all_banks: list[str] = []
        self._init_alerts()

    def _init_alerts(self) -> None:
        self.alerts = []
        for alert in load_alerts():
            data = alert.model_dump()
            data["status"] = "queued"
            data["incident_id"] = None
            self.alerts.append(data)
        banks = {TEAM_BANK}
        banks.update(service_bank(a["service"]) for a in self.alerts)
        try:
            banks.update(service_bank(i["service"]) for i in load_seed_incidents())
        except Exception:
            pass
        self.all_banks = sorted(banks)

    def public_state(self) -> dict:
        return {
            "config": {
                "memory_mode": self.memory.mode,
                "llm_mode": "groq" if self.llm.available else "heuristic",
                "model": self.llm.model if self.llm.available else None,
                "hindsight_base_url": self.settings.hindsight_base_url if self.memory.mode == "hindsight" else None,
            },
            "alerts": self.alerts,
            "incidents": [self.incidents[i] for i in self.incident_order],
            "ledger": self.memory.ledger(),
            "bank_counts": self.memory.bank_counts(),
            "banks": self.all_banks,
        }

    async def reset(self) -> dict:
        async with self.lock:
            self.incidents = {}
            self.incident_order = []
            self.next_incident_number = 2101
            for alert in self.alerts:
                alert["status"] = "queued"
                alert["incident_id"] = None
            await asyncio.to_thread(self.memory.reset, self.all_banks)
            return self.public_state()

    async def seed(self) -> dict:
        async with self.lock:
            seeded = await asyncio.to_thread(seed_memory, self.memory)
            state = self.public_state()
            state["seeded"] = len(seeded)
            return state
