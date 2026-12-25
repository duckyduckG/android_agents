#!/usr/bin/env python3
"""Run a verbose command, save full output to a temp log, and print a compact summary.

Usage:
  python3 run_compact.py [--tail N] [--max-matches N] [--context N] [--pattern REGEX] -- <cmd> [args...]

Designed to cut agent tool-output token usage without hiding errors or failures.
On non-zero exit, prints 2 lines of trailing context after each match by default
so multi-line compiler diagnostics and tracebacks are not severed.
The full log path is always printed so exact line ranges can be inspected with sed/rg.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile

DEFAULT_PATTERN = (
    r"(\b(error|fatal|failed|failure|exception|traceback|panic|segfault|"
    r"undefined reference|assertion|denied|warning|FAIL)\b|avc:)"
)


def clip_line(line: str, max_chars: int) -> str:
    if max_chars <= 0 or len(line) <= max_chars:
        return line
    return f"{line[:max_chars]} ... (+{len(line) - max_chars} chars)"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a command with compact stdout/stderr summary and full log capture."
    )
    parser.add_argument("--tail", type=int, default=20, help="Trailing lines to show (default: 20)")
    parser.add_argument(
        "--max-matches",
        type=int,
        default=40,
        help="Max diagnostic matches to print (default: 40)",
    )
    parser.add_argument(
        "--max-line-chars",
        type=int,
        default=240,
        help="Clip individual printed lines past N chars (0 disables; default: 240)",
    )
    parser.add_argument(
        "--max-output-bytes",
        type=int,
        default=8500,
        help="Cap printed stdout size in bytes to avoid tool truncation (0 disables; default: 8500)",
    )
    parser.add_argument(
        "--context",
        type=int,
        default=-1,
        help="Lines of trailing context per match (default: 2 on failure, 0 on pass)",
    )
    parser.add_argument(
        "--pattern",
        default=DEFAULT_PATTERN,
        help="Case-insensitive regex for diagnostic lines",
    )
    parser.add_argument(
        "--keep-on-pass",
        action="store_true",
        help="Always keep temp log even when exit code is 0 (default: always kept)",
    )
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Command after --")
    args = parser.parse_args()

    cmd = args.cmd
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        parser.error("missing command (use: run_compact.py -- <command> [args...])")

    fd, log_path = tempfile.mkstemp(prefix="agent_compact_", suffix=".log")
    os.close(fd)

    with open(log_path, "wb") as log_file:
        proc = subprocess.run(
            cmd,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            check=False,
        )

    with open(log_path, "r", errors="replace") as f:
        lines = f.read().splitlines()

    total = len(lines)
    size_kb = os.path.getsize(log_path) / 1024.0
    header = f"[run_compact] exit={proc.returncode} lines={total} size={size_kb:.1f}KB log={log_path}"
    out_bytes = len(header) + 1
    print(header)

    def emit(text: str) -> bool:
        nonlocal out_bytes
        cost = len(text.encode("utf-8", "replace")) + 1
        if args.max_output_bytes > 0 and out_bytes + cost > args.max_output_bytes:
            return False
        print(text)
        out_bytes += cost
        return True

    if total <= args.tail + 10:
        for idx, line in enumerate(lines, 1):
            if not emit(f"{idx}: {clip_line(line, args.max_line_chars)}"):
                print(f"... (output capped at {args.max_output_bytes}B; inspect {log_path})")
                break
        return proc.returncode

    ctx_after = args.context if args.context >= 0 else (2 if proc.returncode != 0 else 0)
    regex = re.compile(args.pattern, re.IGNORECASE)
    matches: list[tuple[int, str]] = []
    seen: set[str] = set()
    suppressed_dups = 0
    for idx, line in enumerate(lines, 1):
        if regex.search(line):
            norm = re.sub(r"\s+", " ", line).strip()
            if norm in seen:
                suppressed_dups += 1
                continue
            seen.add(norm)
            matches.append((idx, line))

    capped_matches = False
    if matches:
        shown = matches[: args.max_matches]
        emit(
            f"[matches] unique={len(matches)} shown={len(shown)} "
            f"dups_suppressed={suppressed_dups}"
        )
        printed_lines: set[int] = set()
        for idx, line in shown:
            if idx not in printed_lines:
                if not emit(f"{idx}: {clip_line(line, args.max_line_chars)}"):
                    capped_matches = True
                    break
                printed_lines.add(idx)
            for off in range(1, ctx_after + 1):
                cidx = idx + off
                if cidx <= total and cidx not in printed_lines:
                    if not emit(f"{cidx}: {clip_line(lines[cidx - 1], args.max_line_chars)}"):
                        capped_matches = True
                        break
                    printed_lines.add(cidx)
            if capped_matches:
                break
        if capped_matches or len(matches) > args.max_matches:
            emit(f"... (more matches or byte cap hit; inspect {log_path})")

    tail_start = max(1, total - args.tail + 1)
    if args.max_output_bytes <= 0 or out_bytes + 64 < args.max_output_bytes:
        emit(f"[tail {tail_start}..{total}]")
        for idx in range(tail_start, total + 1):
            if not emit(f"{idx}: {clip_line(lines[idx - 1], args.max_line_chars)}"):
                print(f"... (output capped at {args.max_output_bytes}B; inspect {log_path})")
                break
    else:
        print(f"... (tail omitted due to {args.max_output_bytes}B cap; inspect {log_path})")

    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
