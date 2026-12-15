"""Optional Band bridge: expose the four On-Call Memory agents inside Band rooms.

Setup
1. Download Band Desktop (https://www.band.ai) and sign in.
2. Agents -> "Connect remote agent" four times: names `triage`, `historian`,
   `remediation`, `scribe`. Copy each agent ID + API key into agent_config.yaml
   (copy agent_config.example.yaml and gitignore the real file).
3. Run: python -m app.band_bridge
4. Create a Band room with all four agents and @mention them with an alert or question.

The web war room (python -m uvicorn app.main:app) stays the primary demo UI.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from .agents import handle_direct_message
from .config import ROOT, load_settings
from .llm import LLMClient
from .memory import MemoryService

logger = logging.getLogger("oncall.band")

ROLES = ("triage", "historian", "remediation", "scribe")


def _build_adapter(role: str, memory: MemoryService, llm: LLMClient):
    from band.core.simple_adapter import SimpleAdapter
    from band.runtime.formatters import strip_leading_mentions

    class _PlainHistory:
        def convert(self, raw):
            lines = []
            for item in raw or []:
                if isinstance(item, dict):
                    content = (item.get("content") or "").strip()
                    if content:
                        who = item.get("sender_name") or item.get("role") or "user"
                        lines.append(f"[{who}]: {content}")
            return "\n".join(lines[-12:])

    class OnCallAdapter(SimpleAdapter):
        def __init__(self):
            super().__init__(history_converter=_PlainHistory())

        async def on_message(self, msg, tools, history, participants_msg, contacts_msg, *,
                             is_session_bootstrap, room_id):
            content = getattr(msg, "content", "") or ""
            if not content.strip():
                await tools.no_reply("empty message")
                return
            text = strip_leading_mentions(content, only_first=True).strip()
            if not text:
                await tools.no_reply("mention without instructions")
                return
            try:
                reply = await asyncio.to_thread(handle_direct_message, role, text, memory, llm)
            except Exception as exc:
                logger.exception("%s agent failed", role)
                reply = f"Agent error: {exc}"
            mentions = [msg.sender_name] if getattr(msg, "sender_name", None) else None
            try:
                await tools.send_message(reply, mentions=mentions)
            except Exception:
                await tools.send_message(reply)

    return OnCallAdapter()


async def _run(config_path: Path) -> None:
    from band import Agent, configure_logging

    configure_logging(logging.INFO)
    settings = load_settings()
    memory = MemoryService(settings)
    llm = LLMClient(settings)
    agents = [
        Agent.from_config(role, adapter=_build_adapter(role, memory, llm), config_path=config_path)
        for role in ROLES
    ]
    logger.info("Connecting %s Band agents from %s ...", len(agents), config_path)
    await asyncio.gather(*(agent.run(install_signal_handlers=False) for agent in agents))


def main() -> None:
    config_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "agent_config.yaml"
    if not config_path.exists():
        raise SystemExit(
            f"Missing {config_path}. Copy agent_config.example.yaml and add Band agent credentials."
        )
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_run(config_path))


if __name__ == "__main__":
    main()
