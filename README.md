# On-Call Memory

**Incident response agents that learn with Hindsight.**

When production breaks, on-call engineers waste time re-diagnosing problems the team already solved. Postmortems get written and forgotten. On-Call Memory is a four-agent war room backed by [Hindsight](https://hindsight.vectorize.io/) memory banks: it recalls past incidents, root causes, fixes that worked and dead ends to avoid — then writes each newly resolved incident back into memory so the next alert is handled faster.

HackwithHyderabad 4.0 submission. Built with **Hindsight** (Vectorize memory) + **Band AI desktop** + **Groq** (`openai/gpt-oss-120b`).

**Repo:** https://github.com/Venkey55/oncall-memory · **Demo video:** `[Video URL]`

---

## Why memory is the star

Every agent's value changes visibly as memory grows:

| | Alert 1 — cold start | Alert 2 — same service | Alert 3 — different service |
|---|---|---|---|
| Bank state | Empty | Holds lesson from Alert 1 | Holds 2 payments-api lessons |
| Historian | "No matching memories — cold start" | Recalls `INC-2101` root cause, fix, dead end | Recalls payments-api lessons across services via the `team` bank |
| Remediation | Generic checklist, **low** confidence | Fix plan from learned precedent, **high** confidence | Cross-service pattern match, **medium** confidence + dead-end warning |
| After resolve | Scribe writes postmortem + lesson to Hindsight | Memory enriched | Memory enriched |

The Memory Inspector panel shows the exact memories returned by Hindsight (`recall`) for each incident, the queries issued per bank, and the documents written after resolution.

---

## Architecture

```
                    ┌──────────────────────────── Web war room ────────────────────────────┐
                    │  FastAPI (app/main.py)  ── NDJSON stream ──▶  static/ (HTML/CSS/JS)   │
                    └──────────────────────────────────┬──────────────────────────────────┘
                                                       │
   Alert (JSON) ──▶ Triage ──▶ Historian ──▶ Remediation ──▶ [human approval] ──▶ Scribe ──▶ Hindsight
                      │            │               │                                  │
                      │            │               │                                  ├─ retain svc-<service> bank (postmortem doc)
                      │            │               │                                  └─ retain team bank (cross-service lesson)
                      │            └── recall/reflect (tool calls) ◀──────────────────┘
                      │
                      └── Groq LLM (openai/gpt-oss-120b) with tool-calling + error feedback

   Band AI desktop bridge (app/band_bridge.py): exposes triage / historian / remediation / scribe
   as remote agents in a shared Band room; each mention routes into the same agents + memory.
```

### Agents
- **Triage** — classifies severity/impact from alert signals and metrics.
- **Historian** — owns Hindsight. Uses an LLM tool-calling loop (`recall_memory`, `reflect_memory`) to query the service bank first, then the `team` bank; cites incident IDs; explicitly says "cold start" when memory is empty. Tool-call failures are fed back to the model instead of crashing.
- **Remediation** — produces a JSON fix plan grounded in recalled memories with confidence, risks (including dead ends from memory), and requires human approval.
- **Scribe** — after human resolution, writes a structured postmortem to `svc-<service>` and a compact lesson to `team` via Hindsight `retain`.

---

## Quickstart

Requirements: Python 3.11+ (tested on 3.13), `uv` or `venv`.

```bash
# 1. Install
python -m venv .venv
# Windows (Git Bash / PowerShell):
.venv/Scripts/python -m pip install -r requirements.txt
# macOS / Linux:
# source .venv/bin/activate && pip install -r requirements.txt

# 2. Configure (optional — works offline without keys)
cp .env.example .env
# add HINDSIGHT_API_KEY (Hindsight Cloud) and GROQ_API_KEY (Groq) to .env

# 3. Run
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

Without keys the app runs in **offline fallback mode** so you can develop and demo the full 3-alert learning curve; the header badges clearly show `Local fallback` / `Heuristic fallback`. Add both keys before judging to use real Hindsight Cloud + Groq.

### Enabling Hindsight Cloud
1. Sign up at https://ui.hindsight.vectorize.io and register in the **billing** section.
2. Apply promo code `MEMHACK1218` for $50 credits.
3. Create an API key and put it in `.env` as `HINDSIGHT_API_KEY` (base URL defaults to `https://api.hindsight.ai`).
4. Restart the app — the badge switches to **Memory · Hindsight Cloud**. Banks are created on first use with missions for the team and each service.

### Enabling Groq
1. Create a free API key at https://console.groq.com.
2. Put it in `.env` as `GROQ_API_KEY` (default model `openai/gpt-oss-120b`).
3. Restart — Historian uses real tool calling (`recall_memory` / `reflect_memory`) and Triage/Remediation/Scribe use JSON-mode completions.

---

## 60-second demo script

1. Open the app (fresh state) and click **Investigate →** on **ALERT-001** (`payments-api` 5xx, HikariPool connection timeouts).
   - Historian reports **cold start**; Remediation gives a generic checklist with **low** confidence.
   - Click **Approve & resolve** (resolution note is prefilled). Scribe writes the postmortem + lesson into `svc-payments-api` and `team`; the Memory Inspector populates.
2. Click **Investigate →** on **ALERT-002** (same service, 6 days later).
   - Historian recalls `INC-2101`; Remediation jumps straight to the learned fix and cites the dead end to avoid — **high** confidence. Resolve it.
3. Click **Investigate →** on **ALERT-003** (`orders-api`, a service with no incidents of its own).
   - Historian's service-bank recall finds nothing, then the `team` bank recall surfaces the payments-api lessons — cross-service memory transfer. Resolve it.
4. Optional: click **Preload 8 historical incidents** to show a richer bank (`RB-DB-014`, PgBouncer, recurring incidents) and inspect `INC-2041`…`INC-2095` in the Memory Inspector.

**Reset demo** clears alerts, incidents, the ledger and all memory banks so the story can be replayed cleanly.

---

## Using Band AI desktop (required tool)

The web war room is the primary demo UI. To also run the agents inside Band:

1. Download Band Desktop from https://www.band.ai and sign in.
2. In **Agents**, click **Connect remote agent** four times with names `triage`, `historian`, `remediation`, `scribe`.
3. Copy `agent_config.example.yaml` to `agent_config.yaml` (gitignored) and paste each agent's ID and API key.
4. Start the bridge (uses the same `.env` memory + LLM config):
   ```bash
   .venv/Scripts/python -m app.band_bridge
   ```
5. Create a room in Band with the four agents. `@mention` an agent with an alert description or question:
   - `@triage` → impact assessment
   - `@historian` → recalls matching incidents from Hindsight
   - `@remediation` → recall + fix plan
   - `@scribe` → saves your note to the Hindsight team memory

---

## Project layout

```
app/
  config.py          env settings (.env)
  models.py          Alert / HistoricalIncident / ResolveRequest
  data.py            loads data/*.json
  memory.py          HindsightBackend, LocalBackend, MemoryService (+ ledger)
  documents.py       incident ↔ memory document formatting/parsing
  llm.py             Groq client, JSON mode, tool-calling loop with error feedback
  agents.py          Triage, Historian, Remediation, Scribe + prompts/fallbacks
  orchestrator.py    investigation + resolution pipelines, NDJSON events
  state.py           in-memory app state, reset and seed operations
  seed.py            preload 8 historical incidents (also runnable: python -m app.seed)
  main.py            FastAPI routes + static UI
  band_bridge.py     Band SDK bridge for the four remote agents
data/
  demo_alerts.json   3 scripted alerts for the learning-curve demo
  seed_incidents.json 8 synthetic historical incidents (incident backlog)
  runbooks.json      synthetic runbooks referenced by the data
static/
  index.html, styles.css, app.js   dark war-room single-page UI
docs/
  HINDSIGHT_USAGE.md  judge-facing explanation of memory banks, retain/recall/reflect, edge cases
  ARTICLE.md          article draft (fill in author + links)
  SOCIAL_POST.md      LinkedIn / X / Instagram post drafts
  DEMO_VIDEO_SCRIPT.md 60-90s shot list + voice-over for the demo video
```

### API endpoints
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/state` | Alerts, incidents, ledger, bank counts, mode config |
| POST | `/api/alerts/{alert_id}/investigate` | Streams NDJSON events for Triage → Historian → Remediation |
| POST | `/api/incidents/{incident_id}/resolve` | Body `{ "resolution_note": "..." }`; streams Scribe + memory writes |
| POST | `/api/memory/seed` | Retain the 8 historical incidents (skips already-seeded IDs) |
| POST | `/api/demo/reset` | Clear incidents, alerts, ledger and memory banks |

---

## How Hindsight is used

Full writeup with schemas, prompts and edge cases: [`docs/HINDSIGHT_USAGE.md`](docs/HINDSIGHT_USAGE.md).

- **Banks:** `team` (cross-service lessons) + `svc-<service>` per service (`svc-payments-api`, `svc-orders-api`, …), created with domain-specific missions.
- **Retain:** after resolution, Scribe stores (1) a labeled postmortem document in the service bank and (2) a compact cross-service lesson in `team` — both with `incident_id` metadata and `document_id`.
- **Recall:** Historian searches the service bank first, then `team`, using symptoms + log signatures; results are shown in the Memory Inspector with incident IDs and scores.
- **Reflect:** Historian may call `reflect` once to synthesize across a bank.
- **Learning loop:** Alert 1 (0 memories) → Alert 2 (same-service recall) → Alert 3 (cross-service recall via team bank).

## Submission checklist (from the problem statement)
- [x] GitHub repository with clean, documented code — https://github.com/Venkey55/oncall-memory
- [ ] Demo video showing the 3-alert learning curve (script: [`docs/DEMO_VIDEO_SCRIPT.md`](docs/DEMO_VIDEO_SCRIPT.md))
- [ ] Live project demo to judges
- [x] Explanation of how Hindsight memory is used (this README + [`docs/HINDSIGHT_USAGE.md`](docs/HINDSIGHT_USAGE.md))
- [x] Article draft ([`docs/ARTICLE.md`](docs/ARTICLE.md)) and social post drafts ([`docs/SOCIAL_POST.md`](docs/SOCIAL_POST.md)) — fill in author/links and publish
- [ ] Per-member content deliverables: every member's own Article, Social Media post, and Video per the official Hackathon Content Guide
- [x] Band AI used — four remote agents (triage, historian, remediation, scribe) run through `app/band_bridge.py` in the shared Band room "On-Call War Room - payments-api 5xx"
