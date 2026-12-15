# How Hindsight Memory Is Used in On-Call Memory

On-Call Memory is an incident-response war room where four agents (Triage, Historian, Remediation, Scribe) handle production alerts. Hindsight is not a side feature — the agents' behaviour changes *only* because of what is in Hindsight memory. With an empty bank, the Historian reports a cold start and Remediation returns a generic low-confidence checklist. As incidents are resolved and retained, the same agents cite prior root causes, jump straight to fixes that worked, and warn against dead ends recorded in past incidents.

The implementation lives in `app/memory.py` (backend), `app/documents.py` (document shaping), `app/agents.py` (Historian tool loop, Scribe), `app/orchestrator.py` (pipeline), and `app/seed.py` (historical backlog).

---

## 1. Memory banks: isolation per service + shared team memory

Banks are created on first use via `create_bank(bank_id, name, mission)`:

| Bank ID | Purpose | Mission given to Hindsight |
|---|---|---|
| `svc-<service>` (e.g. `svc-payments-api`, `svc-orders-api`) | Service-local incident history | "On-call incident memory for `<service>`. Remember past incidents on this service: symptoms, log signatures, root causes, fixes that worked, dead ends and runbook outcomes." |
| `team` | Cross-service lessons that transfer between services | "On-call engineering memory for the platform team. Remember incident root causes, fixes that worked, dead ends to avoid, and runbook outcomes so future incidents are resolved faster." |

Each service gets a private bank with a domain-specific mission, while the `team` bank lets a lesson learned on `payments-api` surface when `orders-api` breaks days later.

## 2. What gets written to Hindsight (`retain`)

Every resolved incident writes **two** documents:

1. **Full postmortem document** → `svc-<service>` bank, `document_id = <incident_id>` (e.g. `INC-2101`). It is a labeled-line document so both embeddings and the LLM can pull out exact fields:

   ```
   INCIDENT: INC-2101
   SERVICE: payments-api
   DATE: 2026-12-15
   SEVERITY: SEV-1
   TITLE: ...
   SYMPTOMS: ...
   SIGNALS: ...
   ROOT CAUSE: ...
   RESOLUTION: ...
   WHAT WORKED: ...
   DEAD ENDS (do not repeat): ...
   PREVENTION: ...
   RUNBOOK: RB-DB-014
   ```

2. **Compact cross-service lesson** → `team` bank, `document_id = <incident_id>-lesson`:

   ```
   LESSON from INC-2101 (payments-api, 2026-12-15, SEV-1): <title>. Symptoms: ...
   Root cause: ... Effective fix: ... Dead end to avoid: ... Runbook: ...
   ```

Both calls pass `metadata` containing the incident ID, service, severity and component so hits remain traceable in the Memory Inspector. Historical backlog incidents are retained the same way with their original `timestamp` (e.g. `2026-11-03T12:00:00Z`), preserving chronology in the bank.

`retain` is invoked in exactly two places:
- `app/orchestrator.py::resolve_incident` — after human approval, the Scribe agent drafts the postmortem and retains both documents.
- `app/seed.py` — "Preload 8 historical incidents" (`POST /api/memory/seed`) loads `data/seed_incidents.json` into the right service + team banks. It is idempotent: incident IDs already present are skipped so seeding twice does not duplicate memories.

## 3. How memory is retrieved (`recall` and `reflect`)

The **Historian** agent owns all memory reads. With Groq, it runs a tool-calling loop (`LLMClient.run_tool_loop`) exposing two tools:

- `recall_memory(bank, query)` → wrapped `Hindsight.recall(bank_id, query, max_tokens=max(1200, limit * 900))`. Returns memory IDs, text, scores, metadata.
- `reflect_memory(bank, question)` → wrapped `Hindsight.reflect(bank_id, question)` for a synthesized answer grounded in that bank.

The Historian system prompt directs it to search the **service bank first**, then the **team bank**, to cite incident IDs from recalled text, and to say explicitly "cold start / no matching memories" when both banks are empty rather than inventing history. If the model skips or fails to call tools, a deterministic fallback performs the same service-then-team recalls directly so the pipeline never silently skips memory lookup. Tool-calling errors (bad arguments, unknown bank, API failure) are fed back to the model as `{"error": "..."}` so it can correct itself — the app does not crash on a function-call error.

Recalled memories are streamed to the UI as `memory_recall` events and rendered in the **Memory Inspector** with bank name, incident ID, similarity score and snippet, alongside the exact queries issued. This makes Hindsight's contribution visible at every step instead of hidden behind an LLM answer.

## 4. The learning loop (what judges should look for)

| Step | Bank state before | Historian + Remediation behaviour | Memory writes after resolving |
|---|---|---|---|
| **ALERT-001** `payments-api` (HikariCP connections exhausted) | 0 memories | Cold start reported; generic checklist; **low** confidence | Scribe retains `INC-2101` postmortem to `svc-payments-api` + lesson to `team` |
| **ALERT-002** `payments-api` 6 days later | 2 memories (service + team) | Recalls `INC-2101`; applies the learned fix; warns about the recorded dead end; **high** confidence | Retains `INC-2102` to both banks |
| **ALERT-003** `orders-api` (no local history) | `svc-orders-api` empty, `team` has 2 lessons | Service-bank recall returns nothing, `team` recall surfaces the payments-api lessons → cross-service transfer; **medium** confidence with dead-end warning | Retains `INC-2103` |

Optional: **Preload 8 historical incidents** fills the banks from the synthetic backlog (`INC-2041`…`INC-2095`: PgBouncer `maxLifetime`, connection leak after deploy, missing composite index, ingress timeout, expired SendGrid key, ES shard imbalance, Redis pool exhaustion, recurrence) so investigators can cite runbooks like `RB-DB-014` from day one.

## 5. Edge cases handled

- **Function-calling errors:** `run_tool_loop` loops up to 4 rounds, returns errors to the model as tool results, and finalizes without tools on the last round.
- **Empty memory:** Historian is prompted to report cold start; confidence stays low; UI shows an explicit empty-memory note.
- **Existing banks:** `create_bank` errors that indicate the bank already exists (conflict / 409 / "already exists") are tolerated; other failures are logged.
- **Recall API failing:** Historian catches per-call errors, records them, and continues to the next bank.
- **Duplicate seeding:** `seed_memory` skips incident IDs already present in the ledger.
- **Reset:** `POST /api/demo/reset` deletes/recreates all banks (`team` + every `svc-*` seen) and clears the local ledger so the 3-alert story replays cleanly.
- **Offline development:** if `HINDSIGHT_API_KEY` is absent, `LocalBackend` provides the same `retain`/`recall`/`reflect` interface using JSON files in `.local_memory/` with token-overlap scoring. The UI badge shows `Memory · Hindsight Cloud` vs `Memory · Local fallback`, so you always know which backend is active.
- **LLM unavailable:** if `GROQ_API_KEY` is absent or a completion fails, heuristic fallback implementations of Triage/Historian/Remediation/Scribe run, using the same memory results. Badge shows `LLM · Groq` vs `LLM · Heuristic fallback`.

## 6. Configuration

```
HINDSIGHT_API_KEY=...          # https://ui.hindsight.vectorize.io (promo MEMHACK1218 for $50 credits after billing signup)
HINDSIGHT_BASE_URL=https://api.hindsight.ai
GROQ_API_KEY=...               # https://console.groq.com
GROQ_MODEL=openai/gpt-oss-120b
```

With both keys set the app uses Hindsight Cloud and Groq; with none it runs fully offline so the whole flow can be demonstrated without credentials.

## 7. Band AI desktop

`app/band_bridge.py` exposes `triage`, `historian`, `remediation` and `scribe` as four remote agents in a shared Band room using `band-sdk`'s `SimpleAdapter`. Mentions route into the same agent functions and the same `MemoryService`, so a `@historian` mention in Band recalls from the same Hindsight banks, and `@scribe` saves a note to the `team` bank.
