"""Shape structured incidents into memory documents for Hindsight."""
from __future__ import annotations

LABELS = {
    "root cause": "ROOT CAUSE",
    "resolution": "RESOLUTION",
    "what worked": "WHAT WORKED",
    "what did not work": "DEAD ENDS (do not repeat)",
    "what didn't work": "DEAD ENDS (do not repeat)",
    "dead ends": "DEAD ENDS (do not repeat)",
}


def _line(text: str, limit: int = 1200) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:limit]


def format_incident_document(alert: dict, incident_id: str, postmortem: dict) -> str:
    signals = " | ".join(_line(s, 220) for s in (alert.get("signals") or [])[:5])
    lines = [
        f"INCIDENT: {incident_id}",
        f"SERVICE: {alert.get('service', 'unknown')}",
        f"DATE: {alert.get('detected_at', '')[:10]}",
        f"SEVERITY: {alert.get('severity', 'SEV-2')}",
        f"TITLE: {_line(postmortem.get('title') or alert.get('title', ''))}",
        f"SYMPTOMS: {_line(alert.get('summary', ''), 500)}",
        f"SIGNALS: {_line(signals, 900)}",
        f"ROOT CAUSE: {_line(postmortem.get('root_cause', ''))}",
        f"RESOLUTION: {_line(postmortem.get('resolution', ''))}",
        f"WHAT WORKED: {_line(postmortem.get('what_worked', ''))}",
        f"DEAD ENDS (do not repeat): {_line(postmortem.get('dead_ends', ''))}",
        f"PREVENTION: {_line(postmortem.get('prevention', ''))}",
        f"RUNBOOK: {_line(alert.get('runbook') or 'none', 80)}",
    ]
    return "\n".join(lines)


def format_lesson_document(incident_id: str, alert: dict, postmortem: dict) -> str:
    symptoms = _line(alert.get("summary", ""), 300)
    return (
        f"LESSON from {incident_id} ({alert.get('service', 'unknown')}, "
        f"{alert.get('detected_at', '')[:10]}, {alert.get('severity', 'SEV-2')}): "
        f"{_line(postmortem.get('title') or alert.get('title', ''), 200)}. "
        f"Symptoms: {symptoms}. "
        f"Root cause: {_line(postmortem.get('root_cause', ''), 500)}. "
        f"Effective fix: {_line(postmortem.get('what_worked') or postmortem.get('resolution', ''), 500)}. "
        f"Dead end to avoid: {_line(postmortem.get('dead_ends', ''), 300)}. "
        f"Runbook: {_line(alert.get('runbook') or 'none', 60)}."
    )


def format_historical_document(inc: dict) -> str:
    signals = " | ".join(_line(s, 220) for s in (inc.get("signals") or [])[:5])
    lines = [
        f"INCIDENT: {inc.get('id', '')}",
        f"SERVICE: {inc.get('service', '')}",
        f"DATE: {inc.get('date', '')}",
        f"SEVERITY: {inc.get('severity', '')}",
        f"TITLE: {_line(inc.get('title', ''))}",
        f"SYMPTOMS: {_line(inc.get('symptoms', ''), 500)}",
        f"SIGNALS: {_line(signals, 900)}",
        f"ROOT CAUSE: {_line(inc.get('root_cause', ''))}",
        f"RESOLUTION: {_line(inc.get('resolution', ''))}",
        f"WHAT WORKED: {_line(inc.get('what_worked', ''))}",
        f"DEAD ENDS (do not repeat): {_line(inc.get('what_did_not_work', ''))}",
        f"RUNBOOK: {_line(inc.get('runbook', ''), 80)}",
        f"TIME TO RESOLVE (mins): {inc.get('mttr_mins', 0)}",
        f"TAGS: {', '.join(inc.get('tags') or [])}",
    ]
    return "\n".join(lines)


def format_historical_lesson(inc: dict) -> str:
    return (
        f"LESSON from {inc.get('id', '')} ({inc.get('service', '')}, {inc.get('date', '')}, "
        f"{inc.get('severity', '')}): {_line(inc.get('title', ''), 200)}. "
        f"Symptoms: {_line(inc.get('symptoms', ''), 300)}. "
        f"Root cause: {_line(inc.get('root_cause', ''), 500)}. "
        f"Effective fix: {_line(inc.get('what_worked') or inc.get('resolution', ''), 500)}. "
        f"Dead end to avoid: {_line(inc.get('what_did_not_work', ''), 300)}. "
        f"Runbook: {_line(inc.get('runbook', ''), 60)}."
    )


def parse_field(text: str, label: str) -> str:
    """Pull a single labeled field out of a memory document."""
    prefix = f"{label}:"
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if line.upper().startswith(prefix):
            return line[len(prefix):].strip()
    return ""
