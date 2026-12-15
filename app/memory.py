"""Memory layer: Hindsight Cloud/OSS client with an offline local fallback.

Both backends expose the same small interface:
    retain(bank_id, content, ...) -> dict
    recall(bank_id, query, limit) -> list[MemoryHit]
    reflect(bank_id, query) -> dict
    reset(bank_ids)
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .config import Settings

logger = logging.getLogger("oncall.memory")

TEAM_BANK = "team"
TEAM_MISSION = (
    "On-call engineering memory for the platform team. Remember incident root causes, "
    "fixes that worked, dead ends to avoid, and runbook outcomes so future incidents are resolved faster."
)

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by", "from",
    "is", "are", "was", "were", "be", "been", "it", "this", "that", "as", "after", "during",
    "into", "about", "not", "no", "we", "our", "us", "i", "you", "they", "them", "their",
}


def service_bank(service: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (service or "unknown").lower()).strip("-")
    return f"svc-{cleaned or 'unknown'}"


def bank_mission(bank_id: str) -> str:
    if bank_id == TEAM_BANK:
        return TEAM_MISSION
    service = bank_id[4:] if bank_id.startswith("svc-") else bank_id
    return (
        f"On-call incident memory for {service}. Remember past incidents on this service: symptoms, "
        f"log signatures, root causes, fixes that worked, dead ends and runbook outcomes."
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 4)
    if isinstance(value, dict):
        for key in ("final", "score", "rerank", "fused", "semantic", "rrf"):
            if key in value:
                got = _to_float(value[key])
                if got is not None:
                    return got
        nums = [float(v) for v in value.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return round(max(nums), 4) if nums else None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


class MemoryBackend(Protocol):
    mode: str

    def retain(self, bank_id: str, content: str, *, context: str | None = None,
               document_id: str | None = None, timestamp: str | None = None,
               metadata: dict[str, str] | None = None) -> dict: ...

    def recall(self, bank_id: str, query: str, limit: int = 4) -> list[dict]: ...

    def reflect(self, bank_id: str, query: str) -> dict: ...

    def reset(self, bank_ids: list[str]) -> None: ...


class HindsightBackend:
    """Real Hindsight client (Cloud or self-hosted)."""

    mode = "hindsight"

    def __init__(self, settings: Settings):
        from hindsight_client import Hindsight

        self._client = Hindsight(
            base_url=settings.hindsight_base_url,
            api_key=settings.hindsight_api_key,
            timeout=60.0,
        )
        self._ensured: set[str] = set()
        self._lock = threading.Lock()
        # The client's aiohttp session binds to one event loop, while its sync wrappers
        # create a fresh loop per worker thread and fail across threads. Run every call
        # on a single dedicated loop instead.
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._serve_loop, name="hindsight-loop", daemon=True)
        self._thread.start()

    def _serve_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run(self, coro, timeout: float = 120.0):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    def _ensure_bank(self, bank_id: str) -> None:
        with self._lock:
            if bank_id in self._ensured:
                return
        try:
            self._run(self._client.acreate_bank(bank_id=bank_id, name=bank_id, mission=bank_mission(bank_id)))
        except Exception as exc:  # bank may already exist
            text = str(exc).lower()
            if not any(tok in text for tok in ("exist", "conflict", "409", "already")):
                logger.warning("create_bank(%s) failed: %s", bank_id, exc)
        with self._lock:
            self._ensured.add(bank_id)

    def retain(self, bank_id: str, content: str, *, context: str | None = None,
               document_id: str | None = None, timestamp: str | None = None,
               metadata: dict[str, str] | None = None) -> dict:
        self._ensure_bank(bank_id)
        kwargs: dict[str, Any] = {
            "bank_id": bank_id,
            "content": content,
            "context": context,
            "document_id": document_id,
            "metadata": metadata,
        }
        if timestamp:
            kwargs["timestamp"] = timestamp
        resp = self._run(self._client.aretain(**kwargs))
        return {
            "success": bool(getattr(resp, "success", True)),
            "items_count": getattr(resp, "items_count", None),
            "operation_id": getattr(resp, "operation_id", None),
        }

    def recall(self, bank_id: str, query: str, limit: int = 4) -> list[dict]:
        self._ensure_bank(bank_id)
        resp = self._run(self._client.arecall(bank_id=bank_id, query=query, max_tokens=max(1200, limit * 900)))
        hits: list[dict] = []
        for item in getattr(resp, "results", None) or []:
            hits.append({
                "id": str(getattr(item, "id", "") or uuid.uuid4().hex[:8]),
                "text": getattr(item, "text", "") or "",
                "bank": bank_id,
                "type": getattr(item, "type", None),
                "document_id": getattr(item, "document_id", None),
                "metadata": getattr(item, "metadata", None) or {},
                "occurred": str(getattr(item, "occurred_start", "") or ""),
                "score": _to_float(getattr(item, "scores", None)),
            })
            if len(hits) >= limit:
                break
        return hits

    def reflect(self, bank_id: str, query: str) -> dict:
        self._ensure_bank(bank_id)
        resp = self._run(self._client.areflect(bank_id=bank_id, query=query))
        based: list[str] = []
        for item in getattr(resp, "based_on", None) or []:
            based.append(getattr(item, "text", None) or getattr(item, "fact", None) or str(item))
        return {"text": getattr(resp, "text", "") or "", "based_on": based}

    def reset(self, bank_ids: list[str]) -> None:
        with self._lock:
            banks = set(self._ensured) | set(bank_ids)
        for bank_id in banks:
            try:
                self._run(self._client.adelete_bank(bank_id=bank_id))
            except Exception as exc:
                logger.info("delete_bank(%s) skipped: %s", bank_id, exc)
        with self._lock:
            self._ensured.clear()


class LocalBackend:
    """Offline JSON fallback mirroring Hindsight's bank/retain/recall/reflect shape."""

    mode = "local"

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _bank_path(self, bank_id: str) -> Path:
        return self.dir / f"bank-{bank_id}.json"

    def _load(self, bank_id: str) -> list[dict]:
        path = self._bank_path(bank_id)
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, bank_id: str, items: list[dict]) -> None:
        self._bank_path(bank_id).write_text(json.dumps(items, indent=2, default=str), encoding="utf-8")

    def retain(self, bank_id: str, content: str, *, context: str | None = None,
               document_id: str | None = None, timestamp: str | None = None,
               metadata: dict[str, str] | None = None) -> dict:
        with self._lock:
            items = self._load(bank_id)
            items.append({
                "id": uuid.uuid4().hex[:12],
                "text": content,
                "context": context or "",
                "document_id": document_id,
                "timestamp": timestamp or _now_iso(),
                "metadata": metadata or {},
                "bank": bank_id,
            })
            self._save(bank_id, items)
        return {"success": True, "items_count": 1}

    def _tokens(self, text: str) -> list[str]:
        return [t for t in re.findall(r"[a-z0-9][a-z0-9._-]{1,}", (text or "").lower()) if t not in _STOPWORDS]

    def recall(self, bank_id: str, query: str, limit: int = 4) -> list[dict]:
        query_tokens = set(self._tokens(query))
        if not query_tokens:
            return []
        scored: list[tuple[float, dict]] = []
        for item in self._load(bank_id):
            text = (item.get("text") or "") + " " + json.dumps(item.get("metadata") or {})
            tokens = self._tokens(text)
            if not tokens:
                continue
            token_set = set(tokens)
            overlap = query_tokens & token_set
            if not overlap:
                continue
            tf_bonus = sum(1 for tok in tokens if tok in query_tokens) / max(len(tokens), 1)
            score = len(overlap) / len(query_tokens) + math.log1p(len(overlap)) * 0.25 + tf_bonus
            scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        max_score = scored[0][0] if scored else 1.0
        hits: list[dict] = []
        for score, item in scored[:limit]:
            hits.append({
                "id": item.get("id", ""),
                "text": item.get("text", ""),
                "bank": bank_id,
                "type": "local-fact",
                "document_id": item.get("document_id"),
                "metadata": item.get("metadata") or {},
                "occurred": item.get("timestamp", ""),
                "score": round(score / max_score, 3) if max_score else None,
            })
        return hits

    def reflect(self, bank_id: str, query: str) -> dict:
        hits = self.recall(bank_id, query, limit=3)
        if not hits:
            return {"text": "No memories found in this bank for that question.", "based_on": []}
        summary = " ".join(h["text"].split(".")[0] + "." for h in hits)
        return {"text": f"Based on {len(hits)} stored memories: {summary}", "based_on": [h["text"] for h in hits]}

    def reset(self, bank_ids: list[str]) -> None:
        with self._lock:
            for path in self.dir.glob("bank-*.json"):
                try:
                    path.unlink()
                except OSError:
                    pass


class MemoryService:
    """Thin facade adding a persisted ledger for the UI inspector."""

    def __init__(self, settings: Settings, backend: MemoryBackend | None = None):
        self.settings = settings
        self.local_dir = Path(settings.local_memory_dir)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.local_dir / "ledger.json"
        if backend is None:
            if settings.hindsight_api_key:
                try:
                    self.backend: MemoryBackend = HindsightBackend(settings)
                except Exception as exc:
                    logger.warning("Hindsight init failed (%s); using local fallback", exc)
                    self.backend = LocalBackend(self.local_dir)
            else:
                self.backend = LocalBackend(self.local_dir)
        else:
            self.backend = backend
        self.mode = self.backend.mode
        self._ledger_lock = threading.Lock()

    # -- ledger helpers -------------------------------------------------
    def _read_ledger(self) -> list[dict]:
        if not self.ledger_path.exists():
            return []
        try:
            return json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _write_ledger(self, entries: list[dict]) -> None:
        self.ledger_path.write_text(json.dumps(entries, indent=2, default=str), encoding="utf-8")

    def ledger(self) -> list[dict]:
        with self._ledger_lock:
            return self._read_ledger()

    def bank_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.ledger():
            counts[entry["bank"]] = counts.get(entry["bank"], 0) + 1
        return counts

    # -- memory operations ----------------------------------------------
    def retain(self, bank_id: str, content: str, *, incident_id: str | None = None,
               service: str | None = None, context: str | None = None,
               document_id: str | None = None, timestamp: str | None = None,
               metadata: dict[str, str] | None = None) -> dict:
        meta = dict(metadata or {})
        if incident_id:
            meta.setdefault("incident_id", incident_id)
        if service:
            meta.setdefault("service", service)
        result = self.backend.retain(
            bank_id, content, context=context, document_id=document_id,
            timestamp=timestamp, metadata=meta,
        )
        entry = {
            "id": uuid.uuid4().hex[:10],
            "bank": bank_id,
            "incident_id": incident_id,
            "service": service,
            "document_id": document_id,
            "context": context or "",
            "text": content,
            "created_at": _now_iso(),
            "backend": self.mode,
            "result": result,
        }
        with self._ledger_lock:
            entries = self._read_ledger()
            entries.append(entry)
            self._write_ledger(entries)
        logger.info("retain bank=%s doc=%s result=%s", bank_id, document_id, result)
        return entry

    def recall(self, bank_id: str, query: str, limit: int = 4) -> list[dict]:
        try:
            return self.backend.recall(bank_id, query, limit=limit)
        except Exception as exc:
            logger.warning("recall(%s) failed: %s", bank_id, exc)
            return []

    def reflect(self, bank_id: str, query: str) -> dict:
        try:
            return self.backend.reflect(bank_id, query)
        except Exception as exc:
            logger.warning("reflect(%s) failed: %s", bank_id, exc)
            return {"text": f"reflect failed: {exc}", "based_on": []}

    def reset(self, extra_banks: list[str] | None = None) -> None:
        banks = {entry.get("bank", "") for entry in self.ledger()}
        banks.update(extra_banks or [])
        banks.discard("")
        banks.add(TEAM_BANK)
        try:
            self.backend.reset(sorted(banks))
        finally:
            with self._ledger_lock:
                self._write_ledger([])
