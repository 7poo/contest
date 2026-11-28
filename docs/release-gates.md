# Release gates and ownership

Status on 27 November 2026: backend harness only. `PASS` requires the stated evidence, not a demo slide. Owners are roles for a 3–4 person team and can be mapped to names.

| Gate | Owner | Evidence required | Current status |
| --- | --- | --- | --- |
| G0 Local backend | Backend/QA | Deterministic finance tools, clean install, tests, lint | PASS locally |
| G1 Finance core | Finance | Daily cashflow, safe spend, cash/installment/defer fixtures, edge dates | PARTIAL: core fixtures pass; recurrence and goal allocation pending |
| G2 Data and writes | Backend | Session isolation, plan draft, one commit, stale version, rate limits, restore and audit | PARTIAL: isolation/commit pass; rate limits/restore/audit pending |
| G3 Voice spike | Voice | Provider adapter implements `AgentModel`; same 10 Vietnamese cases on GPT-Live and Gemini, latency/error/cost sheet | NOT STARTED; credentials required |
| G4 Live workspace | Frontend | Browser audio, subtitles, interruption, event reducer, mobile | NOT STARTED |
| G5 Text fallback | Frontend/backend | Same tool workflow when mic denied/offline reconnect | NOT STARTED |
| G6 Public release | Integration/QA | HTTPS, second-device E2E, quota, secrets review, /health, video | NOT STARTED |

## Suggested six-day critical path

| Date (GMT+7) | Work and exit check |
| --- | --- |
| 28 Nov | Assign owners; 10-case provider spike; deploy a skeleton HTTPS API and page; one voice-to-tool result. |
| 29 Nov | Wire provider adapter, authenticated tool calls, workspace event reducer; daily finance and scenario suite green. |
| 30 Nov | Goal optimizer and constraints; draft/confirm/restore; full purchase-to-plan journey on staging. |
| 01 Dec | Voice interruption and context eval, text fallback, mobile and security tests; freeze P0 scope. |
| 02 Dec | Fix measured failures, run second-device E2E, create guide, source zip, pitch PDF and real demo video. |
| 03 Dec | Recheck deployed URL and quota, package without secrets, submit early and save receipt. |

Do not present goal optimizer, live voice, text fallback, or public deployment as implemented until their gates pass. If schedule compresses, drop CSV/OCR and other P1 features first.
