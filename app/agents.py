"""The four war-room agents: Triage, Historian, Remediation, Scribe."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from .documents import parse_field
from .llm import LLMClient
from .memory import MemoryService, TEAM_BANK, service_bank

logger = logging.getLogger("oncall.agents")

INCIDENT_ID_RE = re.compile(r"INC-\d{4}")

TRIAGE_SYSTEM = (
    "You are the Triage agent in an on-call war room for a platform engineering team. "
    "In 3-5 concise sentences: state the severity and affected service, highlight the most important signals/metrics, "
    "note the likely blast radius, and suggest an immediate containment/next step while the Historian searches memory. "
    "Do not invent metrics or incident IDs. Plain text only."
)

HISTORIAN_SYSTEM = (
    "You are the Historian agent in an on-call war room. You own the team's long-term memory (Hindsight).\n"
    "Rules:\n"
    "1. Always use tools before answering. First call recall_memory on the alert's service_bank, then call "
    "recall_memory on the 'team' bank with the same query (built from symptoms, log signatures, service and error text). "
    "You may call reflect_memory at most once if useful.\n"
    "2. If memories are returned, summarize the most relevant prior incidents using bullet points: cite the incident ID "
    "(e.g. INC-2041), the root cause, the fix that worked, and any dead end to avoid. Max 150 words.\n"
    "3. If no memories are returned, say clearly that no matching memories were found and this is a cold start. "
    "Never invent incidents, IDs, or facts.\n"
    "4. Only cite incident IDs that literally appear in tool results."
)

HISTORIAN_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "recall_memory",
            "description": (
                "Search one Hindsight memory bank for relevant past incidents, root causes, fixes and dead ends. "
                "Call once with the service bank, then once with 'team'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "bank": {"type": "string", "description": "Memory bank id: the service bank (e.g. svc-payments-api) or 'team'"},
                    "query": {"type": "string", "description": "Search query built from service, symptoms and log signatures"},
                },
                "required": ["bank", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reflect_memory",
            "description": "Ask Hindsight to synthesize an answer across a memory bank. Use sparingly (once).",
            "parameters": {
                "type": "object",
                "properties": {
                    "bank": {"type": "string", "description": "'team' or the service bank id"},
                    "query": {"type": "string", "description": "Question to answer from stored memories"},
                },
                "required": ["bank", "query"],
            },
        },
    },
]

REMEDIATION_SYSTEM = (
    "You are the Remediation agent in an on-call war room. Propose a fix plan grounded in the recalled memories.\n"
    "Return ONLY a JSON object with these keys:\n"
    '{"assessment": "2-4 sentences relating the alert to recalled incidents", '
    '"suspected_root_cause": "single sentence", '
    '"confidence": "low" | "medium" | "high", '
    '"recommended_steps": ["ordered, concrete steps"], '
    '"risks": ["watch-outs, including dead ends from memory to avoid"], '
    '"requires_approval": true}\n'
    "Rules: base the plan on the recalled memories and cite incident IDs exactly as they appear; if no memories were "
    "recalled, set confidence to low and give a safe generic diagnostic checklist, stating there is no precedent. "
    "Never fabricate incident IDs. Always require human approval."
)

SCRIBE_SYSTEM = (
    "You are the Scribe agent in an on-call war room. After the incident is resolved you write the postmortem that "
    "will be stored in Hindsight long-term memory.\n"
    "Return ONLY a JSON object with these keys (all values single-line strings unless noted):\n"
    '{"title": "...", "summary": "...", "root_cause": "...", "resolution": "...", "what_worked": "...", '
    '"dead_ends": "...", "prevention": "...", "follow_ups": ["..."], "memory_lesson": "one or two sentences future on-call engineers should remember"}\n'
    "Be concrete and include log signatures, service names and fix details from the alert, investigation and human "
    "resolution note. dead_ends should capture approaches that were suspected but did not help. Never invent incident IDs."
)


def _one_line(text: Any, limit: int = 1500) -> str:
    return " ".join(str(text or "").split())[:limit]


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [_one_line(v, 400) for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [_one_line(value, 400)]
    return []


def _alert_payload(alert: dict) -> dict:
    keys = ("id", "service", "title", "severity", "detected_at", "summary", "signals", "metrics", "runbook")
    return {k: alert.get(k) for k in keys if alert.get(k) is not None}


def _memory_incident_id(memory: dict) -> str | None:
    meta = memory.get("metadata") or {}
    if meta.get("incident_id"):
        return str(meta["incident_id"])
    match = INCIDENT_ID_RE.search(memory.get("text") or "")
    if match:
        return match.group(0)
    doc = memory.get("document_id") or ""
    match = INCIDENT_ID_RE.search(doc)
    return match.group(0) if match else None


def _parse_lesson(text: str) -> dict[str, str]:
    if not text.strip().upper().startswith("LESSON FROM"):
        return {}
    out: dict[str, str] = {}
    title = re.search(r"\):\s*(.*?)\.\s*Symptoms:", text, re.S | re.I)
    if title:
        out["title"] = _one_line(title.group(1))
    cause = re.search(r"Root cause:\s*(.*?)\.\s*Effective fix:", text, re.S | re.I)
    if cause:
        out["root_cause"] = _one_line(cause.group(1))
    fix = re.search(r"Effective fix:\s*(.*?)\.\s*Dead end to avoid:", text, re.S | re.I)
    if fix:
        out["worked"] = _one_line(fix.group(1))
    dead = re.search(r"Dead end to avoid:\s*(.*?)\.\s*Runbook:", text, re.S | re.I)
    if dead:
        out["dead_ends"] = _one_line(dead.group(1))
    return out


def _memory_summary(memory: dict) -> dict[str, str]:
    text = memory.get("text") or ""
    view = {
        "title": parse_field(text, "TITLE"),
        "root_cause": parse_field(text, "ROOT CAUSE"),
        "worked": parse_field(text, "WHAT WORKED"),
        "resolution": parse_field(text, "RESOLUTION"),
        "dead_ends": parse_field(text, "DEAD ENDS (DO NOT REPEAT)"),
    }
    if not any(view.values()):
        lesson = _parse_lesson(text)
        for key, value in lesson.items():
            view[key] = value
    if not view["title"]:
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        view["title"] = first_line[:160] if not first_line.upper().startswith("LESSON") else _one_line(text, 160)
    return view


def _citations_from(memories: list[dict]) -> list[dict]:
    citations: list[dict] = []
    seen: set[str] = set()
    for memory in memories:
        inc_id = _memory_incident_id(memory)
        key = inc_id or memory.get("id") or ""
        if key in seen:
            continue
        seen.add(key)
        view = _memory_summary(memory)
        citations.append({
            "incident_id": inc_id or "memory",
            "title": view["title"],
            "bank": memory.get("bank", ""),
            "memory_id": memory.get("id", ""),
            "service": (memory.get("metadata") or {}).get("service", ""),
        })
    return citations


def build_query(alert: dict) -> str:
    parts = [
        str(alert.get("service", "")),
        str(alert.get("title", "")),
        str(alert.get("summary", "")),
    ]
    signals = alert.get("signals") or []
    if signals:
        parts.append("Signals: " + " ".join(str(s) for s in signals[:4]))
    return " ".join(parts)[:1400]


# --------------------------------------------------------------------------- Triage

def _triage_fallback(alert: dict) -> str:
    metrics = alert.get("metrics") or {}
    metric_str = "; ".join(f"{k}={v}" for k, v in metrics.items()) or "no metrics provided"
    return (
        f"{alert.get('severity', 'SEV-2')} on {alert.get('service', 'unknown service')}: {alert.get('title', '')}. "
        f"Key signals — {metric_str}. "
        f"Blast radius appears confined to {alert.get('service', 'the affected service')}; "
        "start containment now by checking the most recent deploy or config change and dependency health while the Historian searches past incidents."
    )


def run_triage(alert: dict, llm: LLMClient) -> dict:
    if llm.available:
        text = llm.complete_text(system=TRIAGE_SYSTEM, user=json.dumps(_alert_payload(alert), indent=2))
        if text:
            return {"content": text, "mode": "llm"}
    return {"content": _triage_fallback(alert), "mode": "heuristic"}


# ------------------------------------------------------------------------ Historian

def _historian_fallback(alert: dict, recalled: list[dict]) -> str:
    if not recalled:
        return (
            f"No matching memories found for {alert.get('service', 'this service')} in its service bank or the team bank — "
            "this is a cold start. I have no prior incident, root cause or fix to cite yet. "
            "Whatever the team learns on this incident will be written to Hindsight when it is resolved."
        )
    lines = [f"Recalled {len(recalled)} relevant memories from Hindsight:"]
    for hit in recalled[:4]:
        inc_id = _memory_incident_id(hit) or "memory"
        view = _memory_summary(hit)
        bank_label = "team" if hit.get("bank") == TEAM_BANK else str(hit.get("bank", "")).replace("svc-", "")
        block = [f"- {inc_id} [{bank_label}] — {view['title']}"]
        if view["root_cause"]:
            block.append(f"  Root cause: {view['root_cause']}")
        worked = view["worked"] or view["resolution"]
        if worked:
            block.append(f"  Fix that worked: {worked}")
        if view["dead_ends"]:
            block.append(f"  Dead end to avoid: {view['dead_ends']}")
        lines.append("\n".join(block))
    return "\n".join(lines)


def run_historian(alert: dict, memory: MemoryService, llm: LLMClient) -> dict:
    svc_bank = service_bank(alert.get("service", ""))
    base_query = build_query(alert)
    recalled: list[dict] = []
    queries: list[dict] = []
    seen: set[str] = set()

    def _record(hits: list[dict]) -> list[dict]:
        fresh: list[dict] = []
        for hit in hits:
            key = hit.get("id") or (hit.get("text") or "")[:80]
            if key in seen:
                continue
            seen.add(key)
            recalled.append(hit)
            fresh.append(hit)
        return fresh

    def do_recall(bank: str, query: str) -> list[dict]:
        bank = (bank or "").strip() or svc_bank
        q = (query or "").strip() or base_query
        hits = memory.recall(bank, q, limit=4)
        queries.append({"bank": bank, "query": q[:280], "hits": len(hits)})
        return _record(hits)

    def handle_recall(bank: str = "", query: str = "") -> dict:
        fresh = do_recall(bank, query)
        return {
            "bank": bank or svc_bank,
            "count": len(fresh),
            "hits": [
                {
                    "memory_id": h.get("id"),
                    "incident_id": _memory_incident_id(h),
                    "text": (h.get("text") or "")[:1500],
                }
                for h in fresh
            ],
        }

    def handle_reflect(bank: str = "", query: str = "") -> dict:
        bank = (bank or TEAM_BANK).strip() or TEAM_BANK
        q = (query or "").strip() or base_query
        out = memory.reflect(bank, q)
        queries.append({"bank": bank, "query": f"reflect: {q[:240]}", "hits": len(out.get("based_on") or [])})
        return {"answer": (out.get("text") or "")[:1500]}

    mode = "heuristic"
    final = ""
    if llm.available:
        user_prompt = json.dumps({
            "alert": _alert_payload(alert),
            "service_bank": svc_bank,
            "team_bank": TEAM_BANK,
        }, indent=2)
        loop = llm.run_tool_loop(
            system=HISTORIAN_SYSTEM,
            user=user_prompt,
            tools=HISTORIAN_TOOLS,
            handlers={"recall_memory": handle_recall, "reflect_memory": handle_reflect},
            max_rounds=4,
        )
        if loop.get("final"):
            final = loop["final"]
            mode = "llm"
        else:
            logger.warning("Historian tool loop failed (%s); falling back to deterministic recall", loop.get("error"))
    if mode == "heuristic" and not queries:
        do_recall(svc_bank, base_query)
        do_recall(TEAM_BANK, base_query)
    if not final:
        final = _historian_fallback(alert, recalled)
    return {
        "content": final,
        "memories": recalled[:8],
        "queries": queries,
        "citations": _citations_from(recalled),
        "mode": mode,
    }


# ---------------------------------------------------------------------- Remediation

def format_remediation_content(assessment: str, suspected_root_cause: str, confidence: str,
                               steps: list[str], risks: list[str]) -> str:
    lines = [
        f"Assessment: {assessment}",
        f"Suspected root cause: {suspected_root_cause}",
        f"Confidence: {confidence}",
        "Recommended steps:",
    ]
    lines += [f"{i}. {step}" for i, step in enumerate(steps, 1)]
    if risks:
        lines.append("Watch-outs:")
        lines += [f"- {risk}" for risk in risks]
    return "\n".join(lines)


def _normalize_remediation(raw: dict | None, citations: list[dict]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    steps = [s for s in _as_str_list(raw.get("recommended_steps")) if s]
    if not steps:
        return None
    confidence = _one_line(raw.get("confidence", "medium")).lower()
    if confidence not in ("low", "medium", "high"):
        confidence = "medium"
    result = {
        "assessment": _one_line(raw.get("assessment")) or "See recommended steps.",
        "suspected_root_cause": _one_line(raw.get("suspected_root_cause")) or "Unclear — see investigation notes.",
        "confidence": confidence,
        "recommended_steps": steps,
        "risks": _as_str_list(raw.get("risks")),
        "requires_approval": True,
        "citations": citations,
    }
    result["content"] = format_remediation_content(
        result["assessment"], result["suspected_root_cause"], result["confidence"], steps, result["risks"],
    )
    return result


def _remediation_fallback(alert: dict, memories: list[dict], citations: list[dict]) -> dict:
    if memories:
        top = memories[0]
        view = _memory_summary(top)
        inc_id = _memory_incident_id(top) or "a prior incident"
        top_service = (top.get("metadata") or {}).get("service")
        same_service = top_service == alert.get("service") or top.get("bank") == service_bank(alert.get("service", ""))
        worked = view["worked"] or view["resolution"]
        root = view["root_cause"] or f"Matches prior incident {inc_id} ({view['title']})"
        scope = "same service" if same_service else "different service, same signature"
        assessment = (
            f"Matches prior incident {inc_id} ({scope}): {view['title']}. "
            "The alert signals mirror the learned pattern, so start from the precedent instead of a cold generic checklist."
        )
        steps = [
            f"Confirm the learned pattern on {alert.get('service')}: verify the same log signatures and pool metrics seen in {inc_id}.",
        ]
        if worked:
            steps.append(f"Apply the fix that worked on {inc_id}: {worked}")
        else:
            steps.append(f"Follow runbook {alert.get('runbook') or 'referenced in ' + str(inc_id)} using the resolution recorded in {inc_id}.")
        steps.append("Confirm recovery: 5xx rate back under 1% and p99 latency normal for 10 minutes; keep watching pool saturation.")
        risks = []
        if view["dead_ends"]:
            risks.append(f"Dead end from {inc_id} — do not repeat: {view['dead_ends']}")
        risks.append("Human approval required before restarting pods or changing pool configuration.")
        confidence = "high" if same_service else "medium"
        return {
            "content": format_remediation_content(assessment, root, confidence, steps, risks),
            "assessment": assessment,
            "suspected_root_cause": root,
            "confidence": confidence,
            "recommended_steps": steps,
            "risks": risks,
            "requires_approval": True,
            "citations": citations,
            "mode": "heuristic",
        }
    root = f"Unknown — no historical precedent in memory for {alert.get('service', 'this service')}"
    assessment = (
        f"No prior incident in memory matches this alert; this is a cold start for {alert.get('service', 'this service')}. "
        "Proceeding with a safe generic triage checklist."
    )
    steps = [
        f"Inspect recent deploys and config changes for {alert.get('service')} in the last 24h.",
        "Capture DB connection-pool metrics (active vs max connections) and compare with baseline before restarting anything.",
        "Check dependency health (database, proxy/pooler, cache) and recent error-log signatures.",
        "Sample slow queries and DB CPU/IO to rule out a query-side regression.",
        "Escalate to the service owner if the error rate stays above 5% for 10 minutes.",
    ]
    risks = ["Generic guidance — no learned precedent exists yet; capture metrics before making risky changes."]
    return {
        "content": format_remediation_content(assessment, root, "low", steps, risks),
        "assessment": assessment,
        "suspected_root_cause": root,
        "confidence": "low",
        "recommended_steps": steps,
        "risks": risks,
        "requires_approval": True,
        "citations": [],
        "mode": "heuristic",
    }


def run_remediation(alert: dict, historian: dict, llm: LLMClient) -> dict:
    memories = historian.get("memories") or []
    citations = historian.get("citations") or []
    if llm.available:
        payload = {
            "alert": _alert_payload(alert),
            "historian_summary": (historian.get("content") or "")[:2000],
            "citations": citations,
            "memories": [
                {
                    "bank": m.get("bank"),
                    "incident_id": _memory_incident_id(m),
                    "text": (m.get("text") or "")[:1200],
                }
                for m in memories[:5]
            ],
        }
        raw = llm.complete_json(system=REMEDIATION_SYSTEM, user=json.dumps(payload, indent=2))
        normalized = _normalize_remediation(raw, citations)
        if normalized:
            normalized["mode"] = "llm"
            return normalized
        logger.warning("Remediation LLM output unusable; using heuristic plan")
    return _remediation_fallback(alert, memories, citations)


# --------------------------------------------------------------------------- Scribe

def format_postmortem_content(pm: dict) -> str:
    lines = [
        f"Postmortem written to Hindsight: {pm.get('title', '')}",
        f"Summary: {pm.get('summary', '')}",
        f"Root cause: {pm.get('root_cause', '')}",
        f"Resolution: {pm.get('resolution', '')}",
        f"What worked: {pm.get('what_worked', '')}",
        f"Dead ends: {pm.get('dead_ends', '')}",
        f"Prevention: {pm.get('prevention', '')}",
    ]
    follow_ups = pm.get("follow_ups") or []
    if follow_ups:
        lines.append("Follow-ups: " + "; ".join(follow_ups))
    if pm.get("memory_lesson"):
        lines.append(f"Memory lesson: {pm['memory_lesson']}")
    return "\n".join(lines)


def _normalize_postmortem(raw: dict | None, alert: dict, resolution_note: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    root_cause = _one_line(raw.get("root_cause"))
    if not root_cause:
        return None
    pm = {
        "title": _one_line(raw.get("title")) or _one_line(alert.get("title")),
        "summary": _one_line(raw.get("summary")) or _one_line(alert.get("summary")),
        "root_cause": root_cause,
        "resolution": _one_line(raw.get("resolution")) or _one_line(resolution_note),
        "what_worked": _one_line(raw.get("what_worked")) or _one_line(resolution_note),
        "dead_ends": _one_line(raw.get("dead_ends")) or "No dead ends recorded.",
        "prevention": _one_line(raw.get("prevention")) or "Add alerting for the leading signal of this failure mode.",
        "follow_ups": _as_str_list(raw.get("follow_ups")) or ["Review runbook with the new learnings"],
        "memory_lesson": _one_line(raw.get("memory_lesson")) or "",
    }
    if not pm["memory_lesson"]:
        pm["memory_lesson"] = (
            f"{pm['title']}: {pm['root_cause']} Effective fix: {pm['what_worked']} Dead end: {pm['dead_ends']}"
        )
    pm["content"] = format_postmortem_content(pm)
    return pm


def _scribe_fallback(alert: dict, resolution_note: str) -> dict:
    pm = {
        "title": _one_line(alert.get("title")),
        "summary": _one_line(alert.get("summary")),
        "root_cause": _one_line(alert.get("probable_root_cause")) or "Root cause recorded by the responding engineer.",
        "resolution": _one_line(resolution_note),
        "what_worked": _one_line(resolution_note),
        "dead_ends": _one_line(alert.get("dead_ends")) or "No dead ends recorded.",
        "prevention": _one_line(alert.get("prevention")) or "Add alerting for the leading signal of this failure mode.",
        "follow_ups": [
            "Add an alert/runbook check for the leading signal of this failure mode.",
            f"Review runbook {alert.get('runbook') or 'for this service'} with today's learnings.",
        ],
        "memory_lesson": "",
    }
    pm["memory_lesson"] = (
        f"{pm['title']}: {pm['root_cause']} Effective fix: {pm['what_worked']} Dead end: {pm['dead_ends']}"
    )
    pm["content"] = format_postmortem_content(pm)
    return pm


def run_scribe(alert: dict, incident_id: str, investigation: dict, resolution_note: str, llm: LLMClient) -> dict:
    if llm.available:
        payload = {
            "incident_id": incident_id,
            "alert": _alert_payload(alert),
            "investigation": investigation,
            "resolution_note": resolution_note,
        }
        raw = llm.complete_json(system=SCRIBE_SYSTEM, user=json.dumps(payload, indent=2), max_tokens=1200)
        normalized = _normalize_postmortem(raw, alert, resolution_note)
        if normalized:
            normalized["mode"] = "llm"
            return normalized
        logger.warning("Scribe LLM output unusable; using heuristic postmortem")
    pm = _scribe_fallback(alert, resolution_note)
    pm["mode"] = "heuristic"
    return pm


# ------------------------------------------------------------------ Band bridge helper

def handle_direct_message(role: str, text: str, memory: MemoryService, llm: LLMClient) -> str:
    """Single-shot handler used by the Band desktop bridge."""
    role = (role or "").strip().lower()
    service_match = re.search(r"\b([a-z]+-[a-z]+(?:-[a-z]+)?)\b", text.lower())
    pseudo_alert = {
        "id": "BAND",
        "service": service_match.group(1) if service_match else "unspecified-service",
        "title": text[:120],
        "severity": "SEV-2",
        "detected_at": "",
        "summary": text[:600],
        "signals": [text[:300]],
        "metrics": {},
        "runbook": "",
    }
    if role == "triage":
        return run_triage(pseudo_alert, llm)["content"]
    if role == "historian":
        result = run_historian(pseudo_alert, memory, llm)
        return result["content"]
    if role == "remediation":
        historian = run_historian(pseudo_alert, memory, llm)
        return run_remediation(pseudo_alert, historian, llm)["content"]
    if role == "scribe":
        entry = memory.retain(
            TEAM_BANK,
            f"LESSON (reported via Band room): {text}",
            context="Band room note",
            document_id=f"band-{__import__('uuid').uuid4().hex[:8]}",
        )
        return f"Saved to Hindsight team memory (entry {entry['id']}). I'll recall this in future incidents."
    return "Unknown agent role. Use triage, historian, remediation or scribe."
