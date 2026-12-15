# Demo video script (60–90 seconds)

## Before recording

1. `.env` contains real `HINDSIGHT_API_KEY` and `GROQ_API_KEY` (badges should read **Memory · Hindsight Cloud** and **LLM · Groq**). If keys are unavailable, the offline fallback tells the same story but badges show fallback modes.
2. Start the app: `.venv/Scripts/python -m uvicorn app.main:app --port 8000`
3. Open `http://127.0.0.1:8000`, click **Reset demo** so all alerts are queued and banks are empty.
4. Close or resize browser to ~1400px wide; zoom out slightly if the 3 columns feel tight.

## Shot list

| Time | On screen | Voice-over |
|---|---|---|
| 0:00–0:07 | Empty war room, header badges visible | "Production alerts are expensive when engineers re-diagnose problems the team already solved. On-Call Memory is a four-agent war room that remembers." |
| 0:07–0:12 | Point at Memory Inspector showing 0 memories | "Hindsight memory banks start empty. Watch what happens over three alerts." |
| 0:12–0:30 | Click **Investigate →** on ALERT-001. Feed streams Triage, Historian ("cold start"), Remediation with LOW confidence. Point at approval box. | "Alert one: payments-api connection timeouts. Historian checks Hindsight, finds nothing — cold start. Remediation falls back to a generic checklist with low confidence." |
| 0:30–0:40 | Click **Approve & resolve**. Feed shows Scribe + two "memory written" events; right panel fills with recalled/written docs. | "We resolve it. Scribe writes the postmortem to the payments-api bank and a lesson to the team bank — through Hindsight retain." |
| 0:40–0:57 | Click **Investigate →** on ALERT-002. Feed shows Historian recall citing INC-2101, Remediation cites the fix and dead end, HIGH confidence. | "Alert two, same service. Now Historian recalls INC-2101, remediation skips straight to the fix that worked and warns about a dead end — high confidence." |
| 0:57–1:05 | Click **Approve & resolve** | "Resolve it and the memory grows again." |
| 1:05–1:25 | Click **Investigate →** on ALERT-003. Point at `svc-orders-api` empty recall, then `team` bank hits citing INC-2101/INC-2102, MEDIUM confidence with dead-end warning. | "Alert three is a different service with no history at all. Its service bank returns nothing, so Historian searches the team bank and finds the payments-api lessons — cross-service transfer." |
| 1:25–1:35 | Optionally click **Preload 8 historical incidents** and scroll the Inspector. End on war room. | "You can also preload a historical incident backlog. Every recall and retain is visible in the inspector — Hindsight isn't hidden, it's the product." |

## Optional second clip (Band AI desktop)

Show the Band room with the four agents (`triage`, `historian`, `remediation`, `scribe`) and `@historian` answering a question grounded in the same Hindsight memory. Mention that `python -m app.band_bridge` connects Band to the same banks.
