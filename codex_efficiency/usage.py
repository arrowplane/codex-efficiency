"""Aggregate supported Codex JSONL events without returning their contents."""

import hashlib
import json
import math
import os
import re
import stat
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

MAX_LINE_BYTES = 32 * 1024 * 1024
CALLS = {"function_call", "custom_tool_call"}
OUTPUTS = {"function_call_output", "custom_tool_call_output"}
AGENTS = {"spawn_agent", "wait_agent", "send_message", "followup_task", "list_agents"}
READ = re.compile(r"\b(cat|sed|head|tail|rg|grep|awk|less|wc|cut|nl|find|ls)\b")
LOG = re.compile(r"\.(?:log|xcresult)\b|\btail\s+-|\b(?:logs?|stdout|stderr)/")
POLL = re.compile(r"\b(?:tools\.write_stdin|tools\.wait_agent|functions\.(?:wait|write_stdin))\b")
EDIT = re.compile(r"apply_patch|\*\*\* (?:Update|Add|Delete) File:|write_text\(|cat\s*>|\.write_bytes\(")
BUILD = re.compile(r"\b(?:xcodebuild|swift test|npm test|pytest|cargo test|go test|codex-efficiency run)\b")
PATH_RUN = re.compile(r"[\w./-]+")
PATH_SUFFIXES = (".md", ".txt", ".log", ".py", ".swift", ".js", ".jsx", ".ts", ".tsx", ".rs", ".go", ".sh", ".json")
ISO_INSTANT = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2})"
    r"(?::([0-9]{2})(?:[.,]([0-9]+))?)?(Z|[+-][0-9]{2}:?[0-9]{2})"
)
TIMING_LINE = re.compile(r"^(?:chunk id|wall time|wall_time_seconds|chunk_id):[^\n]*", re.I | re.M)


def instant(value):
    match = ISO_INSTANT.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("Use an ISO timestamp with an explicit offset.")
    minute, second, fraction, offset = match.groups()
    if offset == "Z":
        offset = "+00:00"
    elif len(offset) == 5:
        offset = offset[:3] + ":" + offset[3:]
    microseconds = (fraction or "")[:6].ljust(6, "0")
    normalized = f"{minute}:{second or '00'}.{microseconds}{offset}"
    return datetime.fromisoformat(normalized).astimezone(timezone.utc)


def object_or_empty(value):
    return value if isinstance(value, dict) else {}


def identifier(value):
    return value if isinstance(value, str) and value else None


def nonnegative(value):
    return type(value) is int and 0 <= value <= 2**63-1


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()


def open_log(path):
    """Ignore symlinks and special files. Nonblocking open also handles FIFO races on POSIX."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    if path.is_symlink():
        raise OSError
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError
        yield from stream_rows(stream)


def stream_rows(stream):
    size = os.fstat(stream.fileno()).st_size
    remaining = size
    while remaining:
        line = stream.readline(min(remaining, MAX_LINE_BYTES + 1))
        if not line:
            break
        remaining -= len(line)
        if len(line) > MAX_LINE_BYTES:
            while remaining and not line.endswith(b"\n"):
                line = stream.readline(min(remaining, 65536))
                if not line:
                    return
                remaining -= len(line)
            yield None, "oversized_records"
            continue
        try:
            event = json.loads(line)
            if isinstance(event, dict) and isinstance(event.get("payload"), dict):
                yield event, None
                continue
        except (ValueError, RecursionError):
            pass
        yield None, "malformed_records"


def role(meta):
    agent = object_or_empty(meta.get("source")).get("subagent")
    details = object_or_empty(agent)
    if details.get("other") == "guardian":
        return "approval_review"
    if "thread_spawn" in details:
        return "forked" if meta.get("forked_from_id") else "non_forked_spawn"
    if agent or meta.get("parent_thread_id") or meta.get("forked_from_id"):
        return "other_child"
    return "main"


def category(name, body):
    if name == "wait_agent":
        return "wait"
    if name in AGENTS:
        return "delegation"
    if EDIT.search(body) or name == "apply_patch":
        return "edit"
    if BUILD.search(body):
        return "build_or_test"
    if name in {"wait", "write_stdin"} or POLL.search(body):
        return "wait"
    if READ.search(body) and LOG.search(body):
        return "log_read"
    if READ.search(body) and re.search(r"\.md\b", body):
        return "docs_read"
    if READ.search(body):
        return "read"
    return "other"


def text_output(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        chunks = (object_or_empty(block).get("text") for block in value)
        return "\n".join(chunk for chunk in chunks if isinstance(chunk, str))
    return ""


def usage_values(payload):
    usage = object_or_empty(payload.get("usage"))
    values = (usage.get("input_tokens"), usage.get("cached_input_tokens", 0),
              usage.get("output_tokens"), usage.get("reasoning_output_tokens", 0))
    if not all(map(nonnegative, values)) or values[1] > values[0] or values[3] > values[2]:
        return None
    return values


def record(events, meta, identity, since, until, diagnostics):
    counts = Counter()
    samples = defaultdict(list)
    calls, seen_responses, commands, results, paths = {}, set(), set(), set(), set()
    pending = Counter()
    last_input = previous_total = None
    compacted = False
    boundary = meta.get("subagent_history_start_ordinal")
    has_boundary = nonnegative(boundary) and boundary >= 1
    unresolved = bool(meta.get("forked_from_id")) and not has_boundary

    for ordinal, (event, error) in enumerate(events, 1):
        if error:
            diagnostics[error] += 1
            continue
        payload = event["payload"]
        # A response_item/event_msg wraps the real event type. For other envelopes
        # prefer the top-level type, including direct usage and compaction records.
        kind = event.get("type")
        if kind in ("response_item", "event_msg"):
            kind = payload.get("type")
        if not isinstance(kind, str):
            diagnostics["malformed_records"] += 1
            continue
        if has_boundary and ordinal < boundary:
            continue
        try:
            stamp = instant(event.get("timestamp"))
        except (ValueError, OverflowError, OSError):
            diagnostics["invalid_timestamps"] += 1
            continue
        if stamp >= until:
            continue
        if kind == "token_usage_record":
            if payload.get("thread_id") != identity:
                if stamp >= since:
                    diagnostics["foreign_or_unowned_usage"] += 1
                continue
            response = identifier(payload.get("response_id"))
            values = usage_values(payload)
            if not response or values is None or response in seen_responses:
                if stamp >= since:
                    reason = "missing_response_ids"
                    if response:
                        reason = "invalid_usage_records" if values is None else "duplicate_responses"
                    diagnostics[reason] += 1
                continue
            seen_responses.add(response)
            input_count, cached, output, reasoning = values
            running_total = object_or_empty(payload.get("thread_token_usage")).get("input_tokens")
            if stamp >= since and previous_total is not None and nonnegative(running_total):
                if running_total != previous_total + input_count:
                    diagnostics["thread_counter_discontinuities"] += 1
            previous_total = running_total if nonnegative(running_total) else None
            if stamp < since:
                continue
            if "cached_input_tokens" not in payload["usage"]:
                diagnostics["responses_without_cache_breakdown"] += 1
            if "reasoning_output_tokens" not in payload["usage"]:
                diagnostics["responses_without_reasoning_breakdown"] += 1
            counts["responses"] += 1
            counts["input_tokens"] += input_count
            counts["fresh_input_tokens"] += input_count - cached
            counts["cached_input_tokens"] += cached
            counts["output_tokens"] += output
            counts["reasoning_tokens_within_output"] += reasoning
            samples["input_per_response"].append(input_count)
            if last_input is None:
                samples["first_input_in_window"].append(input_count)
            if compacted:
                if last_input is not None:
                    samples["before_compaction"].append(last_input)
                    samples["after_compaction"].append(input_count)
            elif last_input is not None:
                samples["adjacent_input_change"].append(input_count - last_input)
            last_input = input_count
            compacted = False
            if sum(pending.values()) == 1:
                label = next(iter(pending))
                counts[f"input_recorded_after_single_call/{label}"] += input_count
            pending.clear()
            continue

        if stamp < since or unresolved:
            continue
        if kind == "token_count":
            counts["token_count_snapshots"] += 1
        elif kind == "compacted":
            counts["compactions"] += 1
            compacted = True
        elif kind in CALLS:
            name = identifier(payload.get("name")) or ""
            call_id = identifier(payload.get("call_id"))
            body = payload.get("input") or payload.get("arguments") or ""
            if not call_id or not isinstance(body, str):
                diagnostics["malformed_tool_calls"] += 1
                continue
            label = category(name, body)
            key = fingerprint(name + "\n" + body)
            calls[call_id] = (key, label)
            pending[label] += 1
            counts["tool_calls"] += 1
            counts[f"calls/{label}"] += 1
            if name in AGENTS:
                counts[f"agent_calls/{name}"] += 1
            if key in commands:
                counts[f"repeated_calls/{label}"] += 1
            commands.add(key)
            if label in ("read", "docs_read", "log_read"):
                mentioned = {
                    fingerprint(match.group())
                    for match in PATH_RUN.finditer(body)
                    if body.endswith(PATH_SUFFIXES, match.start(), match.end())
                }
                if paths & mentioned:
                    counts["calls_revisiting_path_mentions"] += 1
                paths.update(mentioned)
        elif kind in OUTPUTS:
            call_id = identifier(payload.get("call_id"))
            if call_id not in calls:
                continue
            key, label = calls.pop(call_id)
            text = text_output(payload.get("output"))
            counts[f"result_text_bytes/{label}"] += len(text.encode("utf-8", "surrogatepass"))
            normalized = TIMING_LINE.sub("", text).strip()
            if normalized and label in ("wait", "read", "docs_read", "log_read"):
                signature = (key, fingerprint(normalized))
                if signature in results:
                    counts[f"repeated_call_and_result/{label}"] += 1
                results.add(signature)
    if unresolved and counts:
        diagnostics["forks_without_boundary"] += 1
    if counts["token_count_snapshots"] and not counts["responses"]:
        diagnostics["snapshot_only_files"] += 1
    return counts, samples


def summarize(threads):
    counts = Counter()
    samples = defaultdict(list)
    for metrics, values in threads:
        counts.update(metrics)
        for key, data in values.items():
            samples[key].extend(data)
    report = {"files": len(threads)}
    for key, value in sorted(counts.items()):
        bucket, separator, label = key.partition("/")
        if separator:
            report.setdefault(bucket, {})[label] = value
        else:
            report[key] = value
    for key, values in sorted(samples.items()):
        values.sort()
        report.setdefault("distributions", {})[key] = {
            "count": len(values), "min": values[0], "median": median(values),
            "p95": values[math.ceil(0.95 * len(values)) - 1], "max": values[-1],
        }
    return report


def audit(folder, since, until, project=None, top=0):
    groups = defaultdict(list)
    diagnostics = Counter()
    seen_threads = set()
    for path in sorted(folder.rglob("*.jsonl")):
        if not path.is_file() or path.is_symlink():
            continue
        events = open_log(path)
        try:
            first, error = next(events, (None, "empty_files"))
            if error or first.get("type") != "session_meta":
                diagnostics[error or "unsupported_metadata_files"] += 1
                continue
            meta = first["payload"]
            identity = identifier(meta.get("id"))
            if project is not None and meta.get("cwd") != str(project):
                continue
            if not identity:
                diagnostics["unsupported_metadata_files"] += 1
                continue
            try:
                if instant(meta.get("timestamp") or first.get("timestamp")) >= until:
                    continue
            except (ValueError, OverflowError, OSError):
                diagnostics["invalid_metadata_timestamps"] += 1
                continue
            if identity in seen_threads:
                diagnostics["duplicate_thread_files"] += 1
                continue
            seen_threads.add(identity)
            row = record(events, meta, identity, since, until, diagnostics)
            if any(row[0].values()):
                groups[role(meta)].append(row)
            else:
                diagnostics["files_without_window_activity"] += 1
        except OSError:
            diagnostics["unreadable_files"] += 1
        finally:
            events.close()
    report = {"schema_version": 2, "totals": summarize([row for rows in groups.values() for row in rows]),
              "groups": {key: summarize(rows) for key, rows in sorted(groups.items())},
              "diagnostics": dict(sorted(diagnostics.items()))}
    if top:
        mains = sorted(groups["main"], key=lambda row: row[0]["input_tokens"], reverse=True)
        report["top_main_subset"] = summarize([row for row in mains if row[0]["responses"]][:top])
    return report
