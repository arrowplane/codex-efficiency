"""Command-line entry point."""

import argparse
import json
import math
import os
from pathlib import Path
import sys
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version

from . import runner, usage


def iso_time(value):
    try:
        return usage.instant(value)
    except (ValueError, OverflowError, OSError) as error:
        raise argparse.ArgumentTypeError("expected an ISO timestamp with an offset or Z") from error


def positive_seconds(value):
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a positive number of seconds") from error
    if not math.isfinite(number) or not 0 < number <= 2**31 - 1:
        raise argparse.ArgumentTypeError("expected seconds greater than zero and at most 2147483647")
    return number


def emit(value, pretty=False):
    print(json.dumps(value, indent=2 if pretty else None, sort_keys=True, allow_nan=False), flush=True)


def analyze(args, parser):
    if args.days is not None and not 1 <= args.days <= 36500:
        parser.error("--days must be between 1 and 36500")
    if args.days is not None and args.since is not None:
        parser.error("--days and --since cannot be combined")
    if args.top_main < 0:
        parser.error("--top-main must be nonnegative")
    end = datetime.now(timezone.utc) if args.until is None else args.until
    try:
        start = end - timedelta(days=args.days or 7) if args.since is None else args.since
    except OverflowError:
        parser.error("analysis window is outside the supported date range")
    if end <= start:
        parser.error("--until must be after the window start")
    folder = args.sessions
    if folder is None:
        home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        folder = home / "sessions"
    if not folder.is_dir():
        parser.error("session directory is missing or inaccessible. Supply --sessions.")
    project = args.project.expanduser().resolve() if args.project is not None else None
    report = usage.audit(folder, start, end, project, args.top_main)
    report["window"] = {"since": start.isoformat(), "until": end.isoformat()}
    report["project_filtered"] = project is not None
    emit(report, pretty=True)
    return 0


def default_version():
    try:
        return version("codex-efficiency")
    except PackageNotFoundError:
        return "0.1.0rc3"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="codex-efficiency", description="Analyze local Codex usage and run bounded shell jobs.")
    parser.add_argument("--version", action="version", version=default_version())
    actions = parser.add_subparsers(dest="action", required=True)

    analysis = actions.add_parser("analyze", help="summarize local Codex session JSONL")
    analysis.add_argument("--days", type=int, help="rolling 24-hour days (default: 7)")
    analysis.add_argument("--since", type=iso_time, help="inclusive ISO timestamp")
    analysis.add_argument("--until", type=iso_time, help="exclusive ISO timestamp (default: now)")
    analysis.add_argument("--sessions", type=Path, help="sessions directory (overrides CODEX_HOME)")
    analysis.add_argument("--project", type=Path, help="match the recorded working directory exactly")
    analysis.add_argument("--top-main", type=int, default=0, help="include an overlapping subset of main threads")

    launch = actions.add_parser("run", help="run a command, log output, and report its outcome")
    launch.add_argument("--timeout", type=positive_seconds, required=True)
    launch.add_argument("--grace", type=positive_seconds, default=1.0, help="seconds from TERM to KILL (default: 1)")
    launch.add_argument("--dir", type=Path, help="new directory for logs and result JSON")
    launch.add_argument("command", nargs=argparse.REMAINDER, metavar="-- COMMAND [ARG ...]")

    inspect = actions.add_parser("show", help="read a job result or inspect its incomplete log")
    inspect.add_argument("directory", type=Path)
    extraction = actions.add_parser("scan", help="extract failure hints from a regular log")
    extraction.add_argument("log", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.action == "analyze":
            return analyze(args, analysis)
        if args.action == "run":
            if len(args.command) < 2 or args.command[0] != "--":
                launch.error("supply the command after --")
            if os.name != "posix":
                launch.error("run requires POSIX process groups. Use a Linux environment such as WSL.")
            report = runner.run(args.command[1:], args.timeout, args.dir, args.grace)
            emit(report)
            return report["exit"]
        if args.action == "scan":
            emit(runner.scan(args.log))
        else:
            emit(runner.show(args.directory))
        return 0
    except BrokenPipeError:
        return 1
    except FileExistsError:
        print("That job directory already exists. Use a new one.", file=sys.stderr)
    except (OSError, ValueError, TypeError):
        print("Could not read the input or write the job artifacts.", file=sys.stderr)
    return 125 if args.action == "run" else 1
