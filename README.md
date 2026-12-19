# codex-efficiency

Measure where Codex spends context and get one concise result from a long-running build or test. Everything runs locally.

A long engineering thread can carry earlier instructions, source reads, and tool results into thousands of model responses. Cached input still appears in usage records. Short waits can also wake an agent while the underlying command is still running, causing another response with the same history.

- The **analyzer** reads local session records and reports usage, context changes, and repeat indicators.
- The **runner** enforces the command deadline, cleans up the command's process group, preserves the full log, and saves the exit before scanning for useful lines.
- **Agent instructions** choose what evidence to read, when to delegate, and how to coordinate shell and cell waits.
- The **native harness** controls wait limits, when calls yield, the lifetime of handles, and how client Stop behaves. [Waiting guide](docs/waiting.md)

## What the evidence shows

Seven high-input engineering threads recorded **2.56 billion cumulative input tokens** across 17,042 responses. Cached input accounted for 71.1% of modeled text credits under the historical assumptions. The first observed input median was 151,794 tokens for 45 forked specialists and 28,763 for three non-forked specialists. The groups were small and uncontrolled, especially the non-forked sample. In one matched 38-second pair, a coordinated wait avoided two model responses and 95,261 cumulative input tokens. In the 205-second trials, both 335-second schedules completed in one model response and both 95-second schedules needed three.

Cumulative input includes repeated context. Modeled credits do not establish subscription consumption. Wait and repeat labels flag candidates for inspection, including useful work. The studies did not establish typical usage savings or faster jobs. [Research methods and measurements](docs/research.md)

[Use the coordinated wait in Codex Desktop](#adopt-the-workflow-in-codex-desktop), including a copyable example that works without installing the toolkit.

## Install from a local checkout

Use Python 3.9 or newer. The package has zero runtime dependencies.

```sh
git clone https://github.com/arrowplane/codex-efficiency.git
cd codex-efficiency
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
codex-efficiency --version
```

The source checkout also works without installing build dependencies. Run `python3 -m codex_efficiency` from its root, followed by the same arguments.

## Analyze sessions

```sh
codex-efficiency analyze --days 7
codex-efficiency analyze --days 7 --project . --top-main 7
codex-efficiency analyze --since 2026-01-02T00:00:00Z --until 2026-01-03T00:00:00Z \
  --sessions ./demo-sessions
```

The third command is reproducible with the [synthetic session example](docs/usage.md#synthetic-example). The analyzer reads active sessions under `$CODEX_HOME/sessions` or `~/.codex/sessions`. The JSON contains totals, groups, distributions, and diagnostics. It omits session IDs, prompts, commands, results, recorded paths, and model names. It never executes anything from a log. See [supported schemas and troubleshooting](docs/usage.md).

## Run a job

```sh
codex-efficiency run --timeout 600 -- npm test
codex-efficiency run --timeout 20 --dir .codex-efficiency/example -- \
  python3 -c 'import sys; print("error: synthetic failure"); sys.exit(7)'
codex-efficiency show .codex-efficiency/example
```

The second launch exits 7 even if its output contains a misleading success message. Its JSON gives the error line, and `.codex-efficiency/example/full.log` keeps the original bytes. Choose a new directory for each run. Without `--dir` the tool creates one under `.codex-efficiency/jobs/`. See [outcomes, cancellation, and troubleshooting](docs/runner.md).

## Adopt the workflow in Codex Desktop

For a quiet build or test, keep a **30-second launch** and one **300-second empty-input wait** inside a **335-second execution cell**. If that cell finishes with a live shell session, use **305 seconds** for the next cell's 300-second wait. If the tool returns a cell ID, resume that cell. Shorten both wait budgets for prompts, progress updates, or other decisions. Keep the runner's command deadline independent.

In 205-second trials on macOS with Desktop harness **0.179.0-alpha.5.1**, both 95-second schedules needed **three model responses**. Both 335-second schedules needed **one**, including the run that exited 7. Increasing only the inner wait kept the shell call live, but the 95-second outer cell still yielded twice. The timeout and cancellation controls returned 124 and 130. [Copy the launch and continuation cells or reproduce the trials](docs/waiting.md). The [standalone example](docs/waiting.md#try-it-without-installing-the-toolkit) works directly in the harness.

Add the [example AGENTS.md](examples/AGENTS.md) to your project instructions and adapt its links.

| Situation | What to do |
| --- | --- |
| A build is running | Wait on its handle. Read the exit and completion report, then check the expected tests. Inspect the reported log lines on a failure or stall. |
| A decision depends on documentation | Open the owning section using a heading, path, or search term. Keep full reports in artifacts and cite the relevant lines. Reuse earlier reads after checking for source changes. |
| A specialist can work independently | When delegation is authorized, prefer a fresh brief with the goal, exact revision or diff, constraints, evidence, and stop condition. Use `fork_turns="none"` where supported. Inherit history when it contains essential investigation context. |
| A thread has compacted | Restore missing decisions, active job handles, failures, and evidence changed since the checkpoint. Read the relevant source only where evidence is missing or stale. |
| The task changes scope or risk | Use a source check for a narrow question, reproduction and targeted tests for a repair, and contract, failure, and review checks for consequential changes. |

## Platforms and privacy

The runner targets macOS and Linux process groups. The test suite passed on macOS and in a local Linux arm64 container. The GitHub Actions workflow retains its macOS and Linux matrix for hosted checks. Native Windows can use the analyzer and log scanner in principle, pending a Windows test run. Use a POSIX environment such as WSL for the runner. There is no telemetry or network code in the toolkit. An explicitly launched command runs with your privileges, can use the network, and can write private data into its log. Keep the generated job directory out of version control.

See [CONTRIBUTING.md](CONTRIBUTING.md) for tests and reporting guidance. [MIT license](LICENSE).
