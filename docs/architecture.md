# Architecture and trust boundaries

```mermaid
flowchart LR
  B[Browser: voice + workspace] -->|HTTPS, bearer session| A[FastAPI]
  B <-->|provider transport| V[Voice provider]
  V -->|delegation/tool request| A
  A --> E[Deterministic finance engine]
  A --> D[(Session and plan DB)]
  A -->|versioned UI event| B
  B -->|explicit confirm + idempotency key| A
```

The diagram is the target architecture. Today only FastAPI, finance engine, local SQLite persistence, and event validation exist. The browser and voice adapter are pending. SQLite keeps the harness runnable without cloud credentials; migrate to PostgreSQL before a public multi-instance deployment. Keep SQL transaction semantics and cross-session tests when changing stores.

## Voice decision record (2026-11-27)

Run a 10-case Vietnamese spike for GPT-Live with **client delegation** and Gemini Live. Client delegation gives this app control over task context, verified results and writes. GPT-Live supports full-duplex conversation with an independent backend; Gemini Live supports interruptions and asynchronous function calling. Both need device-level measurements before selection. Record model ID, region, network, device, language/number errors, first useful audio, barge-in stop, task completion and cost. [GPT-Live guide](https://developers.openai.com/api/docs/guides/live), [delegation guide](https://developers.openai.com/api/docs/guides/live-delegation), [Gemini Live reference](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/live-api).

## Planned adapter contract

- Input: authenticated app session, provider session ID, transcript fragments and provider event IDs.
- Output: normalized `turn.started`, `turn.interrupted`, `tool.requested`, `tool.completed`, transcript and playback events.
- On new user intent, increment `turn_id`; keep financial tool results auditable, but suppress stale UI delivery.
- Associate tool calls with one snapshot. If a profile update changes the snapshot, return a conflict and recompute.
- A voice provider may announce a result only after the verified tool result; it may announce a save only after the commit receipt.
- Text fallback invokes the same backend tools and authorization path.

The eventual browser must implement `accept_event` semantics from `services/api/fintwin/events.py`. The Python guard is an executable reference, not a substitute for a client reducer.
