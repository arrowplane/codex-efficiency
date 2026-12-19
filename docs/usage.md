# Usage analysis

## Scope and interpretation

The analyzer walks regular `.jsonl` files under the session directory. It reads each file up to the size observed when opened, skips symlinks, and expects a first-line `session_meta` object with an ID and offset-aware timestamp. Use `--sessions` for another directory of active or copied session files. Archives elsewhere and server-only activity are outside the default scope.

- `--days N` means N rolling 24-hour intervals ending now or at `--until`. Explicit timestamps use an ISO date and time with an hour-and-minute offset or Z. Seconds are optional. The analyzer converts CLI bounds, metadata, and event times to UTC. It right-pads short fractions and truncates digits beyond six without rounding. Bounds are applied at that microsecond precision, with an inclusive start and exclusive end.
- `--project .` resolves the supplied directory and matches it against the recorded working directory by exact string. A checkout moved after recording may require analyzing the old location. Descendant working directories are outside that filter.
- `groups` distinguishes main, forked, non-forked spawned, other child, and automatic approval-review sessions using their metadata. `--top-main N` adds a subset ranked by recorded input. It overlaps the totals. Group file counts may include files with tool or compaction events but no supported usage.
- `token_usage_record` with a matching owning thread ID, nonempty response ID, and valid token counts provides response usage. A repeated response ID in that thread is counted once, including across the reporting window boundary. For duplicate thread files the first in sorted path order wins. Avoid keeping partial copies beside their originals.
- Fresh input equals input minus cached input. Reasoning is included within output. Missing cached or reasoning fields contribute zero to their respective fields and raise diagnostics. Reports with a missing cache breakdown can overstate fresh input. Snapshot-only `token_count` sequences are counted as events and flagged. The analyzer does not derive request usage from those cumulative snapshots, which can repeat or carry older or inherited activity.
- Recognized fork ordinals exclude the inherited prefix. When a known fork lacks its boundary, this tool keeps explicitly owned usage and skips other events for that file. First input means the first measured response in the chosen interval. Compare first-response medians only after checking that the window starts before the sessions you want to compare.
- Input distributions give count, minimum, median, nearest-rank p95, and maximum. Adjacent change is a signed difference between consecutive measured responses within a thread outside compaction. A compaction pair requires a measured response on each side. Multiple compactions between the same responses form one pair.
- Tool-call labels use fixed pattern matching. A mixed call gets one label. Identical arguments, repeated path mentions, and repeated normalized text are session-local indicators. Analyzer schema 2 replaces `next_response_input` with `input_recorded_after_single_call`. The field sums the entire recorded input of the first eligible usage record in file order following exactly one recognized invocation since the previous eligible record. The invocation and usage record must both be in the window. An output match is unnecessary. In the reviewed sample, these usage records preceded the matching results and commonly belonged to the calling response. The association measures whole-request context and carries no estimate of tool cost, post-result growth, or avoidable usage. See the [historical classifier comparison](research.md#context-delegation-and-calls).
- Diagnostics also include malformed rows, unreadable files, and unsupported metadata. Rows larger than 32 MiB are skipped. This is a per-record limit. Older rows can still be decoded to establish ownership and deduplication. Finite aggregate counts and statistical outliers can still be sensitive. Review JSON before sharing.

## Synthetic example

Run this in a disposable directory with the toolkit on your path.

```sh
mkdir demo-sessions
cat > demo-sessions/sample.jsonl <<'JSONL'
{"type":"session_meta","timestamp":"2026-01-02T00:00:00Z","payload":{"id":"demo"}}
{"type":"token_usage_record","timestamp":"2026-01-02T00:00:01Z","payload":{"thread_id":"demo","response_id":"a","usage":{"input_tokens":100,"cached_input_tokens":20,"output_tokens":10,"reasoning_output_tokens":3}}}
{"type":"response_item","timestamp":"2026-01-02T00:00:02Z","payload":{"type":"function_call","name":"write_stdin","call_id":"example","arguments":""}}
{"type":"token_usage_record","timestamp":"2026-01-02T00:00:03Z","payload":{"thread_id":"demo","response_id":"b","usage":{"input_tokens":150,"cached_input_tokens":125,"output_tokens":9,"reasoning_output_tokens":2}}}
{"type":"response_item","timestamp":"2026-01-02T00:00:04Z","payload":{"type":"function_call_output","call_id":"example","output":"Synthetic completion"}}
{"type":"token_usage_record","timestamp":"2026-01-02T00:00:05Z","payload":{"thread_id":"demo","response_id":"c","usage":{"input_tokens":250,"cached_input_tokens":225,"output_tokens":5,"reasoning_output_tokens":1}}}
JSONL
codex-efficiency analyze --sessions demo-sessions \
  --since 2026-01-02T00:00:00Z --until 2026-01-03T00:00:00Z
```

Expect three responses, 500 input tokens, 370 cached input tokens, 24 output tokens, and six reasoning tokens within output. `input_recorded_after_single_call.wait` is 150 because record b follows the invocation and precedes its output. Record c, with 250 input tokens, comes after the output and is outside this association.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| Session directory is missing | Check the active Codex installation's session root or pass `--sessions`. |
| Results are empty | Check the interval and exact working-directory filter. Run once without the project filter if appropriate. |
| Snapshots but no response totals | That log exposes snapshot events without supported owner-attributed records. Use a supported source for usage comparisons. |
| Unexpected context jumps or duplicate warnings | Check for resumes, inherited prefixes, duplicate files, or gaps in logging before drawing conclusions. |
