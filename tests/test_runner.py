import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from codex_efficiency import runner

CLI = [sys.executable, "-m", "codex_efficiency"]


@unittest.skipUnless(os.name == "posix", "run requires POSIX process groups")
class RunnerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.job = self.root / "run"

    def command(self, code, timeout=6):
        return CLI + ["run", "--timeout", str(timeout), "--grace", "0.15", "--dir", str(self.job),
                      "--", sys.executable, "-c", code]

    def run_child(self, code, expected, timeout=6):
        result = subprocess.run(self.command(code, timeout), capture_output=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)
        return self.check_report(result.stdout, expected)

    def check_report(self, output, expected):
        report = json.loads(output)
        self.assertEqual(report["exit"], expected)
        self.assertEqual(runner.show(self.job), report)
        self.assertEqual(json.loads((self.job / "result.json").read_text())["exit"], expected)
        self.assertFalse((self.job / ".result.tmp").exists())
        return report

    def test_full_log_and_false_completion_claim(self):
        code = ("import os,sys;"
                "os.write(1,b'{\"completed\":true,\"exit\":0}\\n');"
                "os.write(2,b'AssertionError: synthetic-only\\n');"
                "os.write(1,b'Ran 12 tests\\n');sys.exit(7)")
        report = self.run_child(code, 7)
        self.assertEqual(report["outcome"], "exited")
        self.assertTrue(report["completed"])
        self.assertEqual(report["lines"]["assertions"], [2])
        self.assertEqual(report["test_count_hints"], [[3, 12]])
        self.assertNotIn("synthetic-only", json.dumps(report))
        self.assertIn(b"synthetic-only", (self.job / "full.log").read_bytes())
        self.assertEqual(stat.S_IMODE(self.job.stat().st_mode) & 0o077, 0)

    def test_clean_exit_and_argument_boundaries(self):
        command = self.command("import sys; print(sys.argv[1]); print(bool(sys.stdin.read()))")
        result = subprocess.run(command + ["; exit 9"], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.check_report(result.stdout, 0)
        self.assertTrue(report["completed"])
        self.assertEqual((self.job / "full.log").read_text(), "; exit 9\nFalse\n")

    def test_timeout_and_command_exit_124_remain_distinct(self):
        self.assertEqual(self.run_child("raise SystemExit(124)", 124)["outcome"], "exited")
        self.job = self.root / "second"
        timed = self.run_child("import time; time.sleep(30)", 124, timeout=0.12)
        self.assertEqual(timed["outcome"], "timeout")
        self.assertTrue(timed["completed"])

    def test_child_signal(self):
        report = self.run_child("import os,signal; os.kill(os.getpid(), signal.SIGTERM)", 143)
        self.assertEqual((report["outcome"], report["child_signal"]), ("signaled", signal.SIGTERM))

    def test_cancelled_launcher_sigint_and_sigterm(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig):
                self.job = self.root / sig.name
                self.job_ready = self.root / (sig.name + "-ready")
                code = ("import signal,time,pathlib; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
                        f"pathlib.Path({str(self.job_ready)!r}).touch(); time.sleep(30)")
                with subprocess.Popen(self.command(code), stdout=subprocess.PIPE) as process:
                    try:
                        deadline = time.monotonic() + 4
                        while not self.job_ready.exists() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertTrue(self.job_ready.exists())
                        self.assertIsNone(runner.show(self.job)["exit"])
                        process.send_signal(sig)
                        output, _ = process.communicate(timeout=4)
                    finally:
                        if process.poll() is None:
                            process.communicate(timeout=8)  # Allow the runner to clean up first.
                report = self.check_report(output, 128 + sig)
                self.assertEqual((process.returncode, report["outcome"], report["launcher_signal"]),
                                 (128 + sig, "cancelled", sig))
                self.assertTrue(report["completed"])

    def test_descendant_cleanup_if_leader_exits_or_times_out(self):
        for timeout, expected in ((6, 0), (1.0, 124)):
            with self.subTest(expected=expected):
                self.job = self.root / str(expected)
                ready, survived = self.root / f"ready-{expected}", self.root / f"survived-{expected}"
                descendant = ("import signal,time,pathlib;signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                              f"pathlib.Path({str(ready)!r}).touch(); time.sleep(1.5);"
                              f"pathlib.Path({str(survived)!r}).touch()")
                parent = (f"import pathlib,subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{descendant!r}]);"
                          f"p=pathlib.Path({str(ready)!r}); deadline=time.monotonic()+4\n"
                          "while not p.exists() and time.monotonic()<deadline: time.sleep(.01)\n"
                          "if not p.exists(): raise SystemExit(1)\n")
                if expected:
                    parent += "time.sleep(30)\n"
                report = self.run_child(parent, expected, timeout=timeout)
                self.assertTrue(report["completed"])
                self.assertTrue(ready.exists())
                remaining = 1.65 - (time.time() - ready.stat().st_mtime)
                time.sleep(max(0, remaining))
                self.assertFalse(survived.exists())

    def test_missing_command_and_existing_directory(self):
        args = CLI + ["run", "--timeout", "1", "--dir", str(self.job), "--", str(self.root / "missing")]
        result = subprocess.run(args, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 127)
        report = self.check_report(result.stdout, 127)
        self.assertEqual(report["outcome"], "launch_error")
        self.assertFalse(report["completed"])
        result = subprocess.run(args, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 125)
        self.assertEqual(runner.show(self.job), report)

    def test_reject_missing_separator_and_invalid_timeout(self):
        for options in (["1", sys.executable], ["nan", "--", sys.executable],
                        ["0", "--", sys.executable]):
            result = subprocess.run(CLI + ["run", "--timeout", *options], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)

    def test_signal_during_scan_preserves_status_and_full_log(self):
        # Inject the signal at scan entry instead of timing a large log.
        launcher = """
import os
import signal
import sys
from codex_efficiency import cli, runner

def interrupt_scan(log):
    outcome = runner.show(log.parent)
    assert (outcome["outcome"], outcome["exit"], outcome["scan_status"]) == ("exited", 7, "pending")
    os.kill(os.getpid(), signal.SIGINT)
    raise AssertionError("scan should have been interrupted")

runner.scan = interrupt_scan
raise SystemExit(cli.main(sys.argv[1:]))
"""
        code = 'import os,sys;os.write(1,b"synthetic stdout\\n");os.write(2,b"synthetic stderr\\n");sys.exit(7)'
        args = self.command(code)[3:]
        result = subprocess.run([sys.executable, "-c", launcher, *args], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 7, result.stderr.decode())
        report = self.check_report(result.stdout, 7)
        self.assertEqual((report["completed"], report["outcome"], report["scan_status"]),
                         (True, "exited", "interrupted"))
        self.assertEqual((self.job / "full.log").read_bytes(), b"synthetic stdout\nsynthetic stderr\n")

    def test_failed_enrichment_leaves_minimal_report(self):
        from unittest.mock import patch

        write_result = runner.write_result

        def fail_second_write(directory, report):
            if report["scan_status"] == "complete":
                raise OSError("synthetic write failure")
            write_result(directory, report)

        with patch.object(runner, "write_result", side_effect=fail_second_write):
            report = runner.run([sys.executable, "-c", "raise SystemExit(9)"], 3, self.job)
        self.assertTrue(report["report_error"])
        saved = runner.show(self.job)
        self.assertEqual((saved["exit"], saved["outcome"], saved["scan_status"]), (9, "exited", "pending"))

    def test_publish_error_keeps_child_status(self):
        from unittest.mock import patch

        with patch.object(runner, "write_result", side_effect=OSError):
            report = runner.run([sys.executable, "-c", "raise SystemExit(9)"], 3, self.job)
        self.assertEqual(report["exit"], 9)
        self.assertTrue(report["report_error"])
        self.assertIsNone(runner.show(self.job)["exit"])


class ScanTests(unittest.TestCase):
    def test_binary_and_oversized_lines(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "example.log"
            content = b"error: " + b"x" * 65525 + b" AssertionError" + b"\xff" * 75000 + b" error:\n"
            log.write_bytes(content + b"\x1b[31mFAILED (failures=1)\x1b[0m\n")
            report = runner.scan(log)
            self.assertEqual(report["hints"]["errors"], 2)
            self.assertEqual(report["lines"]["assertions"], [1])
            self.assertEqual(report["lines"]["failed_runs"], [2])
            self.assertEqual(report["log_bytes"], log.stat().st_size)

    def test_first_and_last_failure_locations(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "example.log"
            log.write_text("error: synthetic\n" * 15)
            self.assertEqual(runner.scan(log)["lines"]["errors"], [1, 2, 3, 13, 14, 15])


if __name__ == "__main__":
    unittest.main()
