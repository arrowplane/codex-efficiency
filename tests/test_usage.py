import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from codex_efficiency import usage

STAMP = "2026-01-02T00:00:00Z"
END = "2026-01-03T00:00:00Z"
START = usage.instant(STAMP)
STOP = usage.instant(END)
PRIVATE = "example-unpublished-value"


def event(kind, stamp=STAMP, **payload):
    return json.dumps({"type": kind, "timestamp": stamp, "payload": payload}) + "\n"


def response(number, tokens=100, owner="main", stamp=STAMP, **override):
    counts = {"input_tokens": tokens, "cached_input_tokens": 20, "output_tokens": 11,
              "reasoning_output_tokens": 3, **override}
    return event("token_usage_record", stamp, thread_id=owner, response_id=number, usage=counts)


class UsageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def file(self, name, rows, owner=None, **meta):
        metadata = {"id": owner or name, "cwd": str(self.root), **meta}
        path = self.root / (name + ".jsonl")
        path.write_text(event("session_meta", **metadata) + "".join(rows), encoding="utf-8")
        return path

    def read(self, top=0):
        return usage.audit(self.root, START, STOP, self.root, top=top)

    def test_windows_deduplication_context_and_compaction(self):
        self.file("main", [
            response("old", stamp="2026-01-01T23:59:59Z"),
            response("old"), response("a"), response("a"),
            response("b", 140), event("compacted"), event("compacted"),
            response("c", 50), response("late", stamp=END),
            event("event_msg", type="token_count", info={"total_token_usage": {"input_tokens": 500}}),
        ])
        self.file("z-copy", [response("another")], owner="main")
        report = self.read(1)
        group = report["groups"]["main"]
        self.assertEqual((group["responses"], group["input_tokens"], group["fresh_input_tokens"]), (3, 290, 230))
        self.assertEqual((group["cached_input_tokens"], group["output_tokens"], group["reasoning_tokens_within_output"]),
                         (60, 33, 9))
        distribution = group["distributions"]
        self.assertEqual(distribution["first_input_in_window"]["median"], 100)
        self.assertEqual(distribution["adjacent_input_change"]["median"], 40)
        self.assertEqual(distribution["before_compaction"]["median"], 140)
        self.assertEqual(distribution["after_compaction"]["median"], 50)
        self.assertEqual(group["compactions"], 2)
        self.assertEqual(group["token_count_snapshots"], 1)
        self.assertEqual(report["top_main_subset"], group)
        self.assertEqual(report["diagnostics"]["duplicate_responses"], 2)
        self.assertEqual(report["diagnostics"]["duplicate_thread_files"], 1)

    def test_fork_ownership_and_guardian(self):
        source = {"subagent": {"thread_spawn": {}}}
        call = event("response_item", type="custom_tool_call", name="spawn_agent", call_id="synthetic")
        self.file("fork", [call, response("inherited"), response("f", owner="fork"), call],
                  source=source, forked_from_id="main", subagent_history_start_ordinal=3)
        self.file("unknown-boundary", [call, response("inherited"), response("u", owner="unknown-boundary")],
                  source=source, forked_from_id="main")
        self.file("fresh", [response("f", 31, owner="fresh")], source=source, parent_thread_id="main")
        self.file("approval", [response("g", owner="approval")], source={"subagent": {"other": "guardian"}})
        report = self.read()
        fork = report["groups"]["forked"]
        self.assertEqual(fork["responses"], 2)
        self.assertEqual(fork["agent_calls"], {"spawn_agent": 1})
        self.assertEqual(report["diagnostics"]["forks_without_boundary"], 1)
        self.assertEqual(report["diagnostics"]["foreign_or_unowned_usage"], 1)
        self.assertEqual(report["groups"]["non_forked_spawn"]["input_tokens"], 31)
        self.assertEqual(report["groups"]["approval_review"]["responses"], 1)

    def test_malformed_and_snapshot_only(self):
        rows = [response("ok"), "broken\n", event("token_usage_record", response_id=[]),
                response("bad-cache", cached_input_tokens=110), response("bad-output", output_tokens=-1),
                response("bad-reasoning", reasoning_output_tokens=12),
                event("token_usage_record", thread_id="main", response_id=[], usage={"input_tokens": 1, "output_tokens": 0}),
                event("token_usage_record", thread_id="main", response_id="minimal",
                      usage={"input_tokens": 2, "output_tokens": 0}),
                event("event_msg", type=[], content=None), response("bad-time", stamp="2026-01-02")]
        self.file("main", rows)
        self.file("old", [event("event_msg", type="token_count", info={"last_token_usage": {"input_tokens": 999}})])
        self.file("elsewhere", [response("wrong-root")], cwd="/another/project")
        (self.root / "unrecognized.jsonl").write_text(event("weird"), encoding="utf-8")
        data = self.read()
        self.assertEqual((data["totals"]["responses"], data["totals"]["input_tokens"]), (2, 102))
        self.assertEqual(data["diagnostics"]["invalid_usage_records"], 3)
        self.assertEqual(data["diagnostics"]["malformed_records"], 2)
        self.assertEqual(data["diagnostics"]["invalid_timestamps"], 1)
        self.assertEqual(data["diagnostics"]["snapshot_only_files"], 1)
        self.assertEqual(data["diagnostics"]["responses_without_cache_breakdown"], 1)
        self.assertEqual(data["diagnostics"]["missing_response_ids"], 1)
        self.assertEqual(data["diagnostics"]["unsupported_metadata_files"], 1)

    def test_repeat_heuristics_and_privacy(self):
        sentinel = self.root / "command-executed"
        body = f"tail -10 {PRIVATE}.log; touch {sentinel}"
        rows = []
        for number in range(2):
            rows.extend([
                event("response_item", type="function_call", call_id=str(number), name="shell", arguments=body),
                event("response_item", type="function_call_output", call_id=str(number),
                      output=f"Chunk ID: {number}\n{PRIVATE}"),
                response(str(number)),
                event("custom_tool_call", name="wait", call_id="wait"),
                response("wait" + str(number)),
            ])
        self.file("main", rows)
        group = self.read()["totals"]
        self.assertEqual(group["repeated_call_and_result"]["log_read"], 1)
        self.assertEqual(group["calls"]["wait"], 2)
        self.assertEqual(group["input_recorded_after_single_call"]["wait"], 200)
        self.assertNotIn(PRIVATE, json.dumps(group))
        self.assertNotIn(str(self.root), json.dumps(group))
        self.assertFalse(sentinel.exists())

    def test_single_call_input_association_follows_invocation_order(self):
        def call(call_id, stamp=STAMP):
            return event("function_call", stamp, name="write_stdin", call_id=call_id)

        def output(call_id):
            return event("function_call_output", call_id=call_id, output="synthetic output")

        self.file("main", [
            call("previous-window", "2026-01-01T23:59:59Z"), response("in-window", 31),
            call("usage-first"), response("before-output", 101), output("usage-first"),
            response("after-output", 251),
            call("output-first"), output("output-first"), response("recorded-later", 102),
            call("no-output"), response("unmatched", 103),
            call("one-of-two"), call("two-of-two"), response("ambiguous", 104),
            call("until-edge", END), response("excluded-record", 200, stamp=END),
            call("used-too-late"), response("excluded-usage", 300, stamp=END),
        ])
        report = self.read()
        totals = report["totals"]
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(totals["calls"]["wait"], 6)
        self.assertEqual(totals["responses"], 6)
        self.assertEqual(totals["input_recorded_after_single_call"], {"wait": 306})
        self.assertNotIn("next_response_input", totals)

    def test_long_pathless_argument_and_repeated_path_complete_within_deadline(self):
        long_body = "cat notes.md | grep " + "A" * 131072 + " notes/summary.md"
        self.file("main", [
            event("function_call", name="shell", call_id="first", arguments=long_body),
            response("first", 120),
            event("function_call", name="shell", call_id="second", arguments="cat notes/summary.md"),
            response("second", 180),
        ])
        command = [sys.executable, "-m", "codex_efficiency", "analyze",
                   "--sessions", str(self.root), "--since", STAMP, "--until", END]
        result = subprocess.run(command, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        totals = json.loads(result.stdout)["totals"]
        self.assertEqual((totals["responses"], totals["input_tokens"]), (2, 300))
        self.assertEqual(totals["calls_revisiting_path_mentions"], 1)
        self.assertEqual(totals["calls"]["docs_read"], 2)

    def test_fractional_metadata_events_and_cli_boundaries(self):
        self.file("main", [
            response("before-start", 25, stamp="2026-01-02T01:00:00.119999999+01:00"),
            response("start", 40, stamp="2026-01-02T00:00:00.12Z"),
            response("inside", 50, stamp="2026-01-02T00:00:00.123456789Z"),
            response("before-until", 60, stamp="2026-01-02T01:00:00.123457999+0100"),
            response("until", 70, stamp="2026-01-01T19:00:00.123458000-05:00"),
            response("after-until", 80, stamp="2026-01-02T00:00:00.123458999Z"),
        ], timestamp="2026-01-01T23:59:59.91Z")
        command = [sys.executable, "-m", "codex_efficiency", "analyze",
                   "--sessions", str(self.root), "--since", "2026-01-02T01:00:00.12+01:00",
                   "--until", "2026-01-02T00:00:00.123458499Z"]
        result = subprocess.run(command, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["diagnostics"], {})
        self.assertEqual(report["totals"]["responses"], 3)
        self.assertEqual(report["totals"]["input_tokens"], 150)
        self.assertEqual(report["window"], {"since": "2026-01-02T00:00:00.120000+00:00",
                                            "until": "2026-01-02T00:00:00.123458+00:00"})

    def test_oversized_record_does_not_shift_logical_ordinals(self):
        self.file("fork", ["x" * 1600 + "\n", response("good", owner="fork")],
                  forked_from_id="main", subagent_history_start_ordinal=2)
        with patch.object(usage, "MAX_LINE_BYTES", 600):
            data = self.read()
        self.assertEqual(data["totals"]["responses"], 1)
        self.assertEqual(data["diagnostics"]["oversized_records"], 1)

    @unittest.skipUnless(os.name == "posix", "POSIX special files")
    def test_symlinks_and_fifos_are_not_analyzed(self):
        file = self.file("main", [response("a")])
        (self.root / "copy.jsonl").symlink_to(file)
        os.mkfifo(self.root / "pipe.jsonl")
        self.assertEqual(self.read()["totals"]["responses"], 1)

    def test_cli_codex_home_json_and_validation(self):
        path = self.root / "sessions"
        path.mkdir()
        self.file("main", [response("a")]).rename(path / "main.jsonl")
        command = [sys.executable, "-m", "codex_efficiency", "analyze"]
        env = {**os.environ, "CODEX_HOME": str(self.root)}
        result = subprocess.run(command + ["--days", "1", "--until", "2026-01-03T00:00Z"],
                                env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["totals"]["responses"], 1)
        result = subprocess.run(command + ["--days", "1", "--since", STAMP], env=env, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)


class PublishedCensusTests(unittest.TestCase):
    def test_disjoint_groups_reconcile_to_eligible_census(self):
        report = (Path(__file__).resolve().parents[1] / "docs" / "research.md").read_text(encoding="utf-8")
        groups = {
            "All main threads": (13, 18111),
            "Forked specialists": (45, 9849),
            "Non-forked spawned specialists": (3, 907),
            "Automatic approval reviews": (90, 1730),
        }
        rows = [line.strip("|").split("|") for line in report.splitlines() if line.startswith("| ")]
        observed = {row[0].strip(): tuple(int(value.strip().replace(",", "")) for value in row[1:3])
                    for row in rows if row[0].strip() in groups}
        self.assertEqual(observed, groups)
        files, responses = map(sum, zip(*observed.values()))
        self.assertEqual((files, responses), (151, 30597))
        self.assertEqual(files + 28, 179)
        self.assertIn("179 eligible files", report)
        self.assertIn("151 had supported usage", report)
        self.assertIn("28 approval-review files", report)


if __name__ == "__main__":
    unittest.main()
