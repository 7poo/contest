# Voice evaluation protocol

Run the same cases in `voice-cases.csv` on each provider. First run fixed text/backend calls, then human-read audio from a quiet microphone, then continuous multi-turn calls with natural pauses. Use one phone and one desktop on the same network for the provider comparison. Keep recordings only with consent; the default sheet stores no raw audio.

Record provider/model, device, network, transcript correctness, tool and arguments, final VND result, task completion, first useful audio milliseconds, interruption stop milliseconds if applicable, and error category. A run passes when the final state is correct. Report N, P50/P95 and failures with any KPI. Rows marked `NOT_RUN` in `voice-results.csv` have no measurements. Simulated transport checks are recorded in the handoff.

The first 10 cases are the provider selection spike. Cases 11–30 expand to ambiguity, reference tracking, interruptions and failure recovery. Human reviewers should listen for Vietnamese pronunciation of VND and whether assumptions are spoken correctly.
