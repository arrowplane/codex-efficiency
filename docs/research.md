# Context and waiting in a local Codex engineering sample

The completed December 18, 2026 audit combines two studies. A retrospective census measured recorded workflow patterns. A matched Desktop experiment changed how the agent waited on a quiet command while holding the job constant.

## Retrospective census

The census covered one engineering checkout, from December 12 at 00:00 UTC through December 18 at 23:31 UTC, with the upper endpoint excluded. Files had to record that exact working directory. Of 179 eligible files started before the cutoff, 151 had supported usage and 28 approval-review files had no supported usage in the window. The four disjoint groups below sum to 151 files and 30,597 owned responses. The overlapping seven-thread subset is excluded from that sum. The seven largest main threads were selected by windowed recorded input and are included in the main group. Results describe this one workflow and selection.

| Group | Files with usage | Responses | Fresh input | Cached input | Output | Reasoning within output | Compactions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All main threads | 13 | 18,111 | 26,317,180 | 2,693,839,680 | 5,891,418 | 878,245 | 97 |
| Forked specialists | 45 | 9,849 | 20,050,633 | 1,400,476,619 | 3,521,495 | 900,770 | 88 |
| Non-forked spawned specialists | 3 | 907 | 1,614,652 | 122,877,440 | 370,740 | 94,807 | 6 |
| Automatic approval reviews | 90 | 1,730 | 10,662,655 | 149,275,382 | 163,676 | 54,944 | 0 |
| Seven highest-input main threads | 7 | 17,042 | 23,933,021 | 2,536,055,912 | 5,510,916 | 834,380 | 94 |

### Accounting

Use each unique per-response usage record owned by the thread in the reporting interval. Use response IDs for deduplication and event timestamps for the interval. Subtract cached input from recorded input to calculate fresh input. Retain reasoning as a subset of output. Discard inherited events before a recorded fork boundary. The historical census found one approval-review counter discontinuity and no duplicate thread files or duplicate response IDs.

Cumulative input across the seven was **2,559,988,933 tokens**, 99.065% cached. This sums entire recorded requests. The same token can appear in many requests. The seven had 17,082 snapshots for 17,042 response records. Their final cumulative input snapshots totaled 2,537,013,939, which fell short of the response sum by 22,974,994. Snapshot subtraction and repeated last-usage fields can mislead around forks and resumes.

The historical text credit model used 200 credits per million fresh input tokens, 10 per million cached input, and 1,000 per million output at the assumed Standard rates. The seven model to 4,786.6042 fresh + 25,360.55912 cached + 5,510.916 output = **35,658.07932 modeled credits**. Cached input accounts for **71.1%**. The model assumes the same rates across the sample, omits separately priced tools, and adds no separate reasoning or cache-write charge. The model establishes neither actual allowance consumption nor a currency price. See [Codex plan guidance](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan).

### Context, delegation, and calls

The seven made **16,271 top-level tool calls**. Median request input was 150,869.5 tokens. The adjacent measured requests around 94 compactions had medians of 244,694.5 before and 38,360.5 after. These observations describe input carried by subsequent responses. They do not attribute exact token counts to individual reads, images, instructions, or compaction summaries.

The original classifier labeled **1,821 calls as wait or poll**, with **274,456,975 cumulative input tokens** associated by invocation order. The independently reviewed public classifier labeled **756** calls as waits in the same seven threads, with **115,180,713 associated input tokens**. Both assign one primary label per outer call, which may wrap several operations. The historical matcher recognized saved-handle lookups such as `load('poll')`, `load('wait')`, and `load('stdin')` as wait signals and used different category precedence, including project-specific build hints. The public matcher uses explicit wait tool names and recognized wait-call spellings. One outer call can contain both build and wait hints, so precedence affects which label wins.

Both totals associate whole-request input with the first eligible usage record in file order when exactly one call invocation has been seen since the previous eligible record. This join does not wait for a matching output. In the independent check, all 16,271 single-call joins were recorded before their matching outputs, so the matched inputs could not have contained those results. Only 11 historical wait calls repeated both their body and normalized result text. A valid wait can replace several polls. Neither total measures causal tool cost or avoidable overhead. The standalone JSON names the association `input_recorded_after_single_call`. The historical figures retain their original rules.

The first observed response input median was **151,794 tokens for 45 forked specialists**, versus **28,763 for three non-forked specialists**. The ranges were 44,773–244,271 and 28,496–28,785 respectively. Task selection was uncontrolled and the non-forked sample was small. This result does not establish that a fresh reviewer will always use less total input or reach the same outcome. Shared repository reads can be necessary for independent review.

## Matched waiting experiment

The experiment ran on macOS in Codex Desktop harness 0.179.0-alpha.5.1. The original engineering checkout's bounded runner captured the output of `sleep 38` with a 50-second deadline. Both runs reported 38.04 seconds and exit 0. Researchers matched outer calls to outputs and counted unique usage responses for the same thread from the launch through the terminal tool output. Later interpretation was excluded.

| Case | Wait arrangement | Responses including launch | Extra responses |
| --- | --- | ---: | ---: |
| Control | Short launch wait. Then a 60 s shell wait inside a 100 ms outer wait. A final outer call resumed the cell. | 3 | 2 |
| Combined | One 95 s cell contained a 30 s launch wait and a conditional 60 s shell wait. The observed waits lasted 30.00 s and 7.95 s. | 1 | 0 |
| Nonzero check | One 70 s cell contained three inner calls for an 11 s job that exited 7. | 1 | 0 |

The extra control responses recorded **95,261 input tokens**, of which **94,992 were cached**, plus **78 output tokens**. The experiment measured two avoided responses in that pair. An additional check confirmed exit 124 on timeout and 130 after PTY Ctrl-C. The [waiting guide](waiting.md) contains the control and treatment recipes.

## 205-second follow-up

The same Desktop harness ran four serial quiet jobs with 245-second runner limits. Three used exit 0, and the in-cell renewal case used exit 7 to check status propagation. The cases changed the schedule of tool returns. Each launch used a 30-second inner wait. Launch context varied across cases, so continuation usage is reported separately.

| Schedule | Responses | Extra cached input | Extra fresh input | Elapsed s | Detection ms | Exit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 95 s initial cell, then 65 s continuation cells with 60 s shell waits | 3 | 123,431 | 372 | 205.187 | 16.0 | 0 |
| 95 s outer waits covering one 300 s shell wait | 3 | 124,320 | 252 | 205.169 | 16.5 | 0 |
| 335 s outer cell covering one 300 s shell wait | 1 | 0 | 0 | 205.148 | 11.3 | 0 |
| 335 s outer cell covering three conditional 60 s shell waits | 1 | 0 | 0 | 205.133 | 9.3 | 7 |

The two shorter schedules produced two extra responses apiece, with 123,803 and 124,572 cumulative extra input tokens respectively. Both schedules with the 335-second outer budget returned in one response. The single 300-second shell wait returned after roughly 175 seconds because the job was already 30 seconds into its run. The shorter outer interval yielded at roughly 96 seconds twice while that same shell wait stayed live. Per-call yield timing is approximate.

Elapsed time runs from launch to terminal tool output, including model or scheduling gaps. Detection uses the interval from the runner's completion marker to the matching terminal tool output on the same host. It includes the runner's reporting overhead and excludes generation of the next model response. The millisecond differences are descriptive. All long jobs took roughly 205 seconds.

Separate controls under the longer outer budget observed early exit 0 (1.682 s elapsed) and timeout exit 124 (2.126 s elapsed). SIGINT during launch and during a live empty shell wait both returned 130, in 3.390 s and 3.385 s elapsed respectively. The cancellation controls reached terminal output 309.6 ms and 308.2 ms after signaling. All eight terminal tool exits matched the runner records, the recorded child PIDs were gone, and the transient PID files were removed. The full 335-second budget, 305-second continuation as a full-duration wait, and the Desktop Stop button remained outside the measured scope. [Reproduction instructions](waiting.md#reproduce-the-205-second-follow-up)

## Verification and limits

The independent release review re-counted the response census and both rounds of wait intervals from the local source logs and compared them with the completed aggregate and runner records. The corrected census and clarified association use that review's evidence. The census re-count used the original classification definition to hold the historical wait measure constant. The standalone analyzer also reproduced the seven-thread core token, response, tool-call, and compaction totals and both specialist medians. Its schema handling and redaction can be exercised with a public synthetic example. Private source logs, commands, identifying metadata, and the underlying engineering repository are excluded, so a third party can reproduce the procedure on their own data. [Synthetic example](usage.md#synthetic-example)

The census excludes archives outside the chosen directory, other working directories, server-only activity, invisible retries, and unrecorded usage. A recorded response can include an incomplete request. Useful tool output can satisfy a repeat heuristic. A release-candidate smoke test on macOS ran a 32-second quiet command with a 30-second launch wait and one conditional inner wait. The command completed successfully in the same outer cell. That smoke test did not repeat the control or measure token usage. The historical wait studies used quiet synthetic jobs on one harness, with one run per schedule and no randomized order. It does not establish speedups, universal harness behavior, subscription savings, or overall real-world usage reductions.
