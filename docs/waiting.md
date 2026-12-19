# Wait on the job you started

In Codex Desktop code mode, an inner shell wait holds a command's **session ID**. The outer execution cell holds that tool call. If the outer budget expires first, Codex can return a **cell ID** and wake the model even while the shell wait is still live. A longer inner wait alone leaves that outer boundary in place. In the 205-second test, a single 300-second shell wait inside a 95-second outer budget still needed two model responses to resume the cell.

## Copy this for quiet jobs

Use **30 seconds** for the initial launch and up to **300 seconds** for one empty-input wait inside a **335-second** outer cell. The outer budget covers both inner waits and gives the harness time to return the result. Set the actual job deadline independently with the runner's `--timeout` option.

This example runs a quiet 205-second command. Keep the pragma on the first line, use a fresh job directory, and substitute your command and its deadline for normal work.

```js
// @exec: {"yield_time_ms": 335000}
const job = await tools.exec_command({
  cmd: "codex-efficiency run --timeout 245 --dir .codex-efficiency/long-demo -- sleep 205",
  yield_time_ms: 30000
});
text(job);
if (job.session_id != null && job.exit_code == null) {
  text(await tools.write_stdin({
    session_id: job.session_id,
    chars: "",
    yield_time_ms: 300000
  }));
}
```

| What came back | What to do |
| --- | --- |
| A live **cell ID** | Resume that cell with `functions.wait` and an explicit budget for the remaining quiet interval. The cell may already be waiting on the shell. |
| A completed cell with a live **shell session ID** | Give one 300-second empty-input wait a **305-second** outer budget, as shown below. Continue with the same session. |
| A launcher exit | Check the exit, the job's `result.json`, and the expected tests or outputs. Inspect the full log at the reported line when needed. |

For a quiet continuation, replace the example session ID with the returned shell session ID. Use this after the outer cell has finished.

```js
// @exec: {"yield_time_ms": 305000}
const sessionId = 123; // Replace with the live shell session ID.
text(await tools.write_stdin({
  session_id: sessionId,
  chars: "",
  yield_time_ms: 300000
}));
```

The runner owns the command deadline, cleanup, and saved outcome. The agent chooses the wait budgets and acts on the returned handle. The native harness decides when a call yields, which handles stay valid, and what Stop does. The analyzer can later report usage associations from local records.

Shorten both budgets if a prompt, progress report, or other decision is due. For a checkpoint near 90 seconds, use 30 seconds for launch and 60 seconds for empty input inside 95 seconds. When you need to cancel, interrupt the launcher through its supported control, such as Ctrl-C for a PTY you started. Check that the launcher finished and the expected process group stopped. A cell yield leaves the underlying job state unresolved. Start one command and keep one waiter on its live handle.

## Try it without installing the toolkit

This standalone code cell uses a finite 205-second sleep. For real work, substitute a command with its own deadline. A harness wait budget controls when the caller gets a handle or result. It gives the command no execution deadline.

```js
// @exec: {"yield_time_ms": 335000}
const job = await tools.exec_command({cmd: "sleep 205", yield_time_ms: 30000});
text(job);
if (job.session_id != null && job.exit_code == null) {
  text(await tools.write_stdin({session_id: job.session_id, chars: "", yield_time_ms: 300000}));
}
```

Use the same handle rules as above. In a completed cell, use its last result to decide whether the shell session is still live. This example has only the harness-reported exit. A command that needs a durable outcome or failure hints can use the toolkit runner.

## What was measured

The installed **Codex Desktop harness 0.179.0-alpha.5.1 on macOS** ran four quiet 205-second jobs with 245-second deadlines. Model responses count from launch to terminal tool output, including the launch response.

| Schedule | Responses | Extra cumulative input tokens |
| --- | ---: | ---: |
| 30 s launch + 60 s shell wait inside 95 s, then 65 s continuation cells | 3 | 123,803 |
| 30 s launch + 300 s shell wait, resuming the same 95 s outer cell | 3 | 124,572 |
| 30 s launch + 300 s shell wait inside one 335 s outer cell | 1 | 0 |
| 30 s launch + three conditional 60 s waits inside one 335 s outer cell | 1 | 0 |

All four elapsed times were between **205.133 and 205.187 seconds**. In the short-outer case, two yields occurred roughly 96 seconds apart while the single shell wait stayed live. The renewal case delivered exit **7** in one response. Under the same long outer budget, a 1.5-second job returned early, a 30-second job with a 2-second deadline returned **124**, and SIGINT returned **130** both during launch and during the empty-input wait. The two cancellation controls reached terminal tool output about **310 ms** and **308 ms** after signaling. All eight observed launcher exits matched their saved reports, and the recorded child PIDs were gone. [Detailed usage and timing](research.md#205-second-follow-up)

The tested job completed roughly 205 seconds into the 335-second budget. The 305-second continuation allowance follows from 300 seconds plus overhead. The trials used one run per schedule, one harness build, and a quiet synthetic workload. The full outer ceiling, the Desktop Stop button, client portability, and billing effects remain unmeasured. Recheck the tool schema after a harness change. If your client exposes a single blocking shell tool, use its supported wait until completion or the next meaningful decision. [Upstream short-outer-wait report](https://github.com/openai/codex/issues/67421)

## Reproduce the 205-second follow-up

1. Use a short thread. Record the installed harness version and host OS. Run the copyable example once per schedule below, each time with a fresh job directory and the same 245-second runner deadline. Use `sleep 205` for the three success cases. For renewal, use `python3 -c 'import time, sys; time.sleep(205); sys.exit(7)'` to exercise nonzero exit. Keep the shell launch wait at 30 seconds.
2. Follow the corresponding tool sequence.

   | Schedule | Tool sequence |
   | --- | --- |
   | Short shell waits | Set the initial outer budget to 95 s and the inner wait to 60 s. If that cell ends with a live shell session, use a new outer cell with 65 s and one 60 s empty-input call. Repeat only on a live session. |
   | Short outer waits | Set the initial outer budget to 95 s and keep the inner wait at 300 s. Whenever the outer call yields a cell ID, use `functions.wait` with 95,000 ms on that same cell. |
   | Extended cell | Use the 335-second example as written. |
   | Renew inside one cell | Keep the 335 s outer budget. Replace the single conditional wait with up to three sequential 60 s empty-input calls inside the same cell. Carry forward the returned session ID and stop as soon as a call returns an exit. |

3. Confirm completion and expected exit. Count distinct same-thread, owner-attributed usage records from launch through the matching terminal tool output. Use call IDs to match each outer call to its result. Exclude later interpretation, inner calls, and repeated snapshots. Subtract the launch response to count extra wake-ups. Sum cached and fresh input for the extra responses separately. If only snapshots are available, report matched outer calls and omit token counts.
4. For elapsed time, compare the launch call and terminal output timestamps. If you measure completion detection, compare the runner's terminal record time with the terminal tool output on the same clock. This includes some reporting and transport overhead. The published detection measurements used the original runner's final marker, so the public runner's report time is a different milestone.
5. Exercise the controls with fresh directories and the same 335-second outer budget. Use a 1.5-second sleep for early completion and a 30-second sleep with a 2-second runner deadline for timeout. For cancellation, use an owned PTY or a second controller that can signal the specific launcher with SIGINT. Try cancellation once while launch is still waiting and once while an empty-input wait is live, using a 250 ms launch wait in the latter case. The historical controls signaled after roughly 3 seconds and used a 12-second runner deadline. Confirm exit 130 and check cleanup. A command returning 130 voluntarily is a separate outcome.

## Reproduce the earlier 38-second pair

Run `sleep 38` twice under a 50-second runner deadline. For the control, launch with 250 ms inside a 65-second outer cell. Then request one 60-second shell wait inside a 100 ms outer cell and resume that cell with a 65-second outer wait. For the combined case, coordinate 30 seconds for launch and 60 seconds for the shell wait inside a 95-second outer cell. Both historical jobs took 38.04 seconds. The control recorded three responses, and the combined case recorded one. Use the same response-counting method as above. [Earlier measurements](research.md#matched-waiting-experiment)
