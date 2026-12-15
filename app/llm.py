"""Groq LLM wrapper with tool-calling loop and defensive error handling."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

from .config import Settings

logger = logging.getLogger("oncall.llm")


def _parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", stripped, flags=re.DOTALL)
    try:
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


def _summarize_result(result: Any) -> str:
    if isinstance(result, dict):
        if "error" in result:
            return f"error: {result['error']}"
        if "hits" in result:
            return f"{result.get('count', len(result['hits']))} hits"
        if "answer" in result:
            return "reflect answer"
    return str(result)[:120]


class LLMClient:
    def __init__(self, settings: Settings):
        self._api_key = settings.groq_api_key
        self.model = settings.groq_model
        self._client = None
        if self._api_key:
            try:
                from groq import Groq

                self._client = Groq(api_key=self._api_key)
            except Exception as exc:
                logger.warning("Groq init failed: %s", exc)

    @property
    def available(self) -> bool:
        return self._client is not None

    def complete_text(self, *, system: str, user: str, temperature: float = 0.2,
                      max_tokens: int = 700) -> str | None:
        if not self.available:
            return None
        for attempt in range(2):
            try:
                resp = self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                return (resp.choices[0].message.content or "").strip()
            except Exception as exc:
                logger.warning("Groq complete_text attempt %s failed: %s", attempt + 1, exc)
        return None

    def complete_json(self, *, system: str, user: str, temperature: float = 0.2,
                      max_tokens: int = 1100) -> dict | None:
        if not self.available:
            return None
        for attempt in range(2):
            try:
                resp = self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"},
                )
                content = resp.choices[0].message.content
                parsed = _parse_json(content)
                if parsed is not None:
                    return parsed
                logger.warning("Groq complete_json: unparseable JSON on attempt %s", attempt + 1)
            except Exception as exc:
                logger.warning("Groq complete_json attempt %s failed: %s", attempt + 1, exc)
        return None

    def run_tool_loop(self, *, system: str, user: str, tools: list[dict],
                      handlers: dict[str, Callable[..., Any]], max_rounds: int = 4,
                      temperature: float = 0.15, max_tokens: int = 900) -> dict:
        """Run a tool-calling loop. Tool errors are fed back to the model instead of crashing."""
        if not self.available:
            return {"final": "", "tool_log": [], "error": "llm_unavailable"}
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        tool_log: list[dict] = []
        for _ in range(max_rounds):
            try:
                resp = self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception as exc:
                logger.warning("Groq tool loop call failed: %s", exc)
                return {"final": "", "tool_log": tool_log, "error": str(exc)}
            message = resp.choices[0].message
            tool_calls = list(getattr(message, "tool_calls", None) or [])
            if not tool_calls:
                return {"final": (message.content or "").strip(), "tool_log": tool_log}
            assistant_calls = []
            for call in tool_calls:
                fn = getattr(call, "function", None)
                assistant_calls.append({
                    "id": getattr(call, "id", ""),
                    "type": "function",
                    "function": {
                        "name": getattr(fn, "name", ""),
                        "arguments": getattr(fn, "arguments", "") or "{}",
                    },
                })
            messages.append({"role": "assistant", "content": message.content or "", "tool_calls": assistant_calls})
            for call in assistant_calls:
                name = call["function"]["name"]
                raw_args = call["function"]["arguments"]
                handler = handlers.get(name)
                if handler is None:
                    result: Any = {"error": f"unknown tool: {name}"}
                else:
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        if not isinstance(args, dict):
                            raise ValueError("tool arguments must be a JSON object")
                        result = handler(**args)
                    except Exception as exc:
                        result = {"error": f"tool call failed: {exc}. Fix the arguments and try again."}
                tool_log.append({
                    "tool": name,
                    "arguments": raw_args,
                    "result_summary": _summarize_result(result),
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "name": name,
                    "content": json.dumps(result, default=str)[:6000],
                })
        # Out of rounds: ask for the final answer without tools.
        try:
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=messages + [{
                    "role": "user",
                    "content": "Stop calling tools. Give your final concise answer from the memories already retrieved.",
                }],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return {"final": (resp.choices[0].message.content or "").strip(), "tool_log": tool_log}
        except Exception as exc:
            logger.warning("Groq finalization failed: %s", exc)
            return {"final": "", "tool_log": tool_log, "error": str(exc)}
