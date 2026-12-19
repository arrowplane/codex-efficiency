"""Run an explicit command and write a private log and compact outcome."""

import contextlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
from collections import Counter

RULES = {
    "errors": r"\berror:|\bfatal error\b|^FAIL(?:ED)?\b|[✘❌]|\b[1-9]\d{0,8} failures?\b",
    "failed_runs": r"^\*\* .* FAILED \*\*|^FAILED \(|Test run with .* failed|^=+ .*\bfailed\b",
    "assertions": r"\b(?:AssertionError|assertion failed|XCTAssert\w*|Expectation failed)\b",
    "warnings": r"\bwarning:|\bWARNING\b",
}
RULES = {key: re.compile(pattern, re.I) for key, pattern in RULES.items()}
SUMMARY = re.compile(r"(?:\bExecuted|\bTest run with|^Ran) (\d{1,9}) tests?\b", re.I)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
CHUNK = 65536
MAX_LOCATIONS = 6
REPORT_VERSION = 1


def scan(path):
    """Read one file-size snapshot with bounded buffers and fixed output keys."""
    if not path.is_file():
        raise OSError
    counts, locations, test_counts = Counter(), {}, []
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        remaining, line_number, carry = size, 1, ""
        matched, found_tests = set(), False
        while remaining:
            chunk = stream.readline(min(remaining, CHUNK))
            if not chunk:
                break
            remaining -= len(chunk)
            text = ANSI.sub("", carry + chunk.decode("utf-8", "replace"))
            for key, rule in RULES.items():
                if key in matched or not rule.search(text):
                    continue
                matched.add(key)
                counts[key] += 1
                hits = locations.setdefault(key, [])
                if len(hits) == MAX_LOCATIONS:
                    del hits[MAX_LOCATIONS // 2]
                hits.append(line_number)
            tests = SUMMARY.search(text)
            if tests and not found_tests:
                test_counts = (test_counts + [[line_number, int(tests[1])]])[-2:]
                found_tests = True
            if chunk.endswith(b"\n"):
                line_number += 1
                carry = ""
                matched.clear()
                found_tests = False
            else:
                carry = text[-128:]
    result = {"log_bytes": size, "hints": dict(counts), "lines": locations}
    if test_counts:
        result["test_count_hints"] = test_counts
    return result


def write_result(directory, report):
    temporary = directory / ".result.tmp"
    stream = temporary.open("x", encoding="utf-8")
    try:
        with stream:
            json.dump(report, stream, sort_keys=True, allow_nan=False)
            stream.write("\n")
        temporary.replace(directory / "result.json")
    finally:
        temporary.unlink(missing_ok=True)


def job_directory(directory):
    if directory is not None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        return directory
    root = Path(".codex-efficiency") / "jobs"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="job-", dir=root))


class Cancelled(Exception):
    pass


def signal_group(process, sig):
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        if sig != 0:
            raise
        # A denied probe cannot establish that the group is gone.
    return True


def finish_group(process, grace):
    """Clean up descendants in the owned group, even after the leader exits."""
    group_accessible = True
    try:
        if signal_group(process, signal.SIGTERM):
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                process.poll()
                if not signal_group(process, 0):
                    break
                time.sleep(min(0.025, max(0, deadline - time.monotonic())))
            else:
                signal_group(process, signal.SIGKILL)
    except PermissionError:
        group_accessible = False
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        return False
    return group_accessible


@contextlib.contextmanager
def cancellation_window():
    """Defer cancellation except during child wait or optional log scanning."""
    interrupted = []
    active = False

    def cancel(sig, _frame):
        nonlocal active
        if not interrupted:
            interrupted.append(sig)
        if active:
            active = False
            raise Cancelled

    @contextlib.contextmanager
    def interruptible():
        nonlocal active
        try:
            active = True
            if interrupted:
                raise Cancelled
            yield
        finally:
            active = False

    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    handlers = {sig: signal.signal(sig, cancel) for sig in signals}
    try:
        yield interrupted, interruptible
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def execute(command, log_path, timeout, grace, interrupted, interruptible):
    started_at = time.monotonic()
    status, outcome, completed = 125, "launch_error", False
    details = {}
    with log_path.open("xb") as log:
        try:
            if interrupted:
                raise Cancelled
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
        except FileNotFoundError:
            status = 127
        except PermissionError:
            status = 126
        except (OSError, ValueError):
            pass
        except Cancelled:
            status, outcome, completed = 128 + interrupted[0], "cancelled", True
        else:
            try:
                with interruptible():
                    child_status = process.wait(timeout=max(0, timeout - (time.monotonic() - started_at)))
                if child_status >= 0:
                    status, outcome = child_status, "exited"
                else:
                    status, outcome = 128 - child_status, "signaled"
                    details["child_signal"] = -child_status
            except subprocess.TimeoutExpired:
                status, outcome = 124, "timeout"
            except Cancelled:
                status, outcome = 128 + interrupted[0], "cancelled"
            finally:
                completed = finish_group(process, grace)
    if interrupted:
        details["launcher_signal"] = interrupted[0]
    seconds = round(time.monotonic() - started_at, 3)
    return {"schema_version": REPORT_VERSION, "exit": status, "outcome": outcome,
            "completed": completed, "seconds": seconds, **details}


def run(command, timeout, directory=None, grace=1.0):
    directory = job_directory(directory)
    log = directory / "full.log"
    with cancellation_window() as (interrupted, interruptible):
        report = execute(command, log, timeout, grace, interrupted, interruptible)
        report["scan_status"] = "pending"
        try:
            write_result(directory, report)
        except (OSError, ValueError):
            report.update(report_error=True, scan_status="skipped")
            return {"directory": str(directory), **report}

        try:
            with interruptible():
                diagnostics = scan(log)
        except Cancelled:
            report["scan_status"] = "interrupted"
        except OSError:
            report.update(scan_error=True, scan_status="error")
        else:
            report.update(diagnostics, scan_status="complete")
        try:
            write_result(directory, report)
        except (OSError, ValueError):
            report["report_error"] = True
    return {"directory": str(directory), **report}


def show(directory):
    if not directory.is_dir():
        raise OSError
    result = directory / "result.json"
    if result.is_file():
        with result.open(encoding="utf-8") as stream:
            return {"directory": str(directory), **json.load(stream)}
    report = {"directory": str(directory), "completed": False, "exit": None}
    log = directory / "full.log"
    if log.is_file():
        report.update(scan(log))
    return report
