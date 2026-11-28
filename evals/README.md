# Voice evaluation protocol

Run the same cases in `voice-cases.csv` on each provider. First run fixed text/backend calls, then human-read audio from a quiet microphone, then continuous multi-turn calls with natural pauses. Use one phone and one desktop on the same network for the provider comparison. Keep recordings only with consent; the default sheet stores no raw audio.

For every case record provider/model, device, network, transcript correctness, selected tool and arguments, final VND result, task completion, first useful audio milliseconds, interruption stop milliseconds (if applicable), and error category. A run passes only when the final state is correct; a pleasant reply without a tool result fails. Report N, P50/P95 and failures alongside any KPI. `voice-results.csv` is an empty template, not measured data.

The first 10 cases are the provider selection spike. Cases 11–30 expand to ambiguity, reference tracking, interruptions and failure recovery. Human reviewers should listen for Vietnamese pronunciation of VND and whether assumptions are spoken correctly.
