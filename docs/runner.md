# Bounded jobs

Supply a command and its arguments after `--`. The runner launches it directly with closed input, your current working directory, and your environment. Use an explicit shell if you need a pipeline or shell expansion. For pipeline failure semantics, configure that shell to propagate failures. Use an interactive terminal outside this runner for commands that need a prompt.

Each run owns a new private directory. `full.log` contains combined stdout and stderr. Once execution and cleanup finish, the launcher atomically writes the terminal outcome to `result.json` before scanning the log. A second atomic write adds scan diagnostics. A child printing a success message cannot substitute for the launcher's record. The directory name is in the CLI response, and paths passed through `--dir` may appear there. Review saved files before sharing them.

| Outcome | CLI exit | Meaning |
| --- | --- | --- |
| `exited` | Child exit code | The command exited normally. |
| `signaled` | 128 + child signal | The command was terminated by a signal. |
| `timeout` | 124 | The runner enforced the command deadline. |
| `cancelled` | 128 + launcher signal | The runner received SIGINT, SIGTERM, or SIGHUP during execution. |
| `launch_error` | 127, 126, or 125 | Missing executable, permission denied, or another start failure. |

A child can return 124 or 130 directly. Use `outcome` to distinguish cases. The `completed` flag indicates that the launcher observed a terminal outcome and reaped its child when applicable. Launch errors and unresolved cleanup leave it false. A missing result, `completed: false`, or `report_error` calls for inspection even if a shell exit was available. The launcher preserves the job exit when reporting fails. If the initial write fails it skips scanning. A later enrichment failure leaves the minimal terminal report available. `show` and `scan` return their own inspection status.

On exit, timeout, or cancellation, the runner shuts down remaining members of its POSIX process group with TERM and then KILL after `--grace` seconds. The command budget excludes this cleanup and the subsequent log scan. The runner cannot clean up processes that detach or leave its group, or clean up if the launcher itself is forcibly killed. Normal exit cleanup also stops background work left in the same group. Use a separate service manager for intentionally persistent services. Terminal Ctrl-C and explicitly signaling the launcher are supported. A client Stop button may have different behavior.

## Inspect a result

```sh
codex-efficiency show .codex-efficiency/example
codex-efficiency scan .codex-efficiency/example/full.log
sed -n '1,20p' .codex-efficiency/example/full.log
```

`show` without a terminal record reports an unknown exit. Use it at a decision point. A saved terminal record can show `scan_status: "pending"` while diagnostics are being computed. If SIGINT, SIGTERM, or SIGHUP interrupts scanning after a known exit, the result retains that exit and marks `scan_status: "interrupted"`. Run `scan` later if you need the hints. A forcible stop during scanning can leave the saved status at `pending`. The scan returns counts and the first and last matching lines for common failure, assertion, and warning formats. A warning or expected negative test can match. Hints and recent test-count strings have no effect on the outcome. Check the underlying log and required test inventory. The scanner reads the full file-size snapshot with bounded buffers. Very large logs may take additional time and consume disk space until you remove them.

## Platform notes

macOS and Linux provide the POSIX process groups used here. Native Windows process creation and console control signals have different semantics. Supporting equivalent tree cleanup there would require validating a Windows Job Object lifecycle, descendant behavior, and debugger or CI nesting. See [Python's subprocess documentation](https://docs.python.org/3/library/subprocess.html#popen-constructor) and [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects). The analyzer and scanner do not depend on process groups. Native Windows and WSL remain untested for this candidate.
