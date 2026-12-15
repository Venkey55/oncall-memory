# Article draft — "Why your on-call engineer shouldn't re-solve last month's outage"

> Author: `[Your Name]` · HackwithHyderabad 4.0 · Project: **On-Call Memory** — incident response agents that learn with Hindsight.
> Replace bracketed placeholders (links, repo, demo video, author) before publishing.

---

## The 3 a.m. problem

Every engineering team has the same loop. Something breaks, someone gets paged, they dig through dashboards and logs for an hour, fix it, write a postmortem… and three weeks later a different engineer hits the same failure and starts from zero. The postmortem exists in a wiki nobody opens at 3 a.m.

The fix is a postmortem + runbook that gets *recalled at the moment of the incident*. The problem is that a folder of markdown files is not memory — it cannot be searched by meaning, it cannot be queried by an agent, and it cannot update itself.

That's what I built **On-Call Memory** to solve, using [Hindsight](https://hindsight.vectorize.io/) as the memory layer, [Groq](https://groq.com/) for fast LLM inference, and [Band AI desktop](https://www.band.ai) as the shared agent room.

## What it does

On-Call Memory is a four-agent war room for production alerts:

- **Triage** assesses impact and severity from the alert's signals and metrics.
- **Historian** owns Hindsight — it searches past incidents in the relevant service bank, then the team-wide bank, and cites the incident IDs it found.
- **Remediation** turns the alert plus recalled memories into a concrete fix plan with a confidence level, risks (including dead ends recorded in past incidents) and a human approval gate.
- **Scribe** runs *after* a human resolves the incident: it writes a structured postmortem to the service's memory bank and a compact lesson to the shared team bank.

Then the next alert comes in — and the system is measurably smarter than it was an hour ago.

## The 60-second proof

The demo tells the learning curve in three alerts:

1. **Cold start.** A `payments-api` alert fires for the first time. The Historian checks Hindsight, finds nothing, and says so. Remediation returns a generic checklist with **low confidence**. The human resolves it; Scribe writes postmortem `INC-2101` into `svc-payments-api` and a lesson into `team`.
2. **Same service, six days later.** A similar `payments-api` alert fires. Now the Historian recalls `INC-2101`, Remediation skips straight to the fix that worked, cites the recorded dead end to avoid, and reports **high confidence**.
3. **A different service.** `orders-api` breaks — it has no incident history of its own. The service bank returns nothing, so the Historian queries the `team` bank and surfaces the payments-api lessons. Cross-service memory transfer, with a dead-end warning attached.

The Memory Inspector panel on the right shows every `recall` query, the matched memories with scores, and every document `retain` wrote — so the memory's role is visible, not hidden inside an LLM response.

## How Hindsight is wired in

- **Isolated banks with missions.** One bank per service (`svc-payments-api`, `svc-orders-api`, …) plus a shared `team` bank, each created with a mission describing what it remembers. Service isolation keeps noise down; the team bank enables transfer.
- **Structured memory documents.** Each incident is stored twice: a labeled-line postmortem document (`INCIDENT`, `SERVICE`, `SYMPTOMS`, `SIGNALS`, `ROOT CAUSE`, `WHAT WORKED`, `DEAD ENDS (do not repeat)`, `PREVENTION`, `RUNBOOK`) in the service bank, and a compact `LESSON from INC-…` document in the team bank. Both carry `document_id` and metadata for traceability.
- **Recall and reflect as LLM tools.** The Historian uses Groq function calling with `recall_memory` and `reflect_memory` tools, so the model decides when and where to search. Tool-call errors are fed back to the model instead of crashing the flow — the app degrades gracefully.
- **Historical backlog.** Eight synthetic past incidents can be preloaded (idempotently) with their original timestamps, so the bank behaves like a real months-old incident archive.
- **Dual-mode development.** With keys set, the app uses Hindsight Cloud + Groq. Without keys, it falls back to a local file-backed store with the same interface and heuristic agents, so the full flow can be developed and demoed offline. The header badges always show which mode is active.

## Lessons from building it

1. **Memory document shape matters as much as the retrieval API.** Labeled lines (`ROOT CAUSE:`, `DEAD ENDS (do not repeat):`) gave the LLM clean, citable fields and made the Memory Inspector readable.
2. **Make the memory inspectable.** Streaming recall and retain events to the UI turned "trust the agent" into "watch the agent remember". It also made debugging easy.
3. **Handle tool-calling errors explicitly.** The hackathon brief warned about it; feeding errors back to the model as tool results and having a deterministic fallback removes a whole class of demo-day failures.
4. **Keep the human in the loop.** Remediation proposes, a human approves and supplies the resolution note, Scribe writes — so bad fixes never become permanent memory.

## Try it

- Repo: `[GitHub repo URL]`
- Demo video: `[Video URL]`
- Run locally: `pip install -r requirements.txt`, add `HINDSIGHT_API_KEY` and `GROQ_API_KEY` to `.env`, then `uvicorn app.main:app --port 8000`.

If your team keeps postmortems in a folder nobody reads, this is the loop I'd want on my pager rotation: every resolved incident makes the next one cheaper.

---

*Built for HackwithHyderabad 4.0 — "AI Agents That Learn Using Hindsight."*
