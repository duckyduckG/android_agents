#!/usr/bin/env python3
"""Antigravity lifecycle hook: auto-save context and auto-restore after /compact.

Hooks wired in hooks.json:
  - Stop: snapshots workspace + nested git repo state and recent user/assistant
    context into <artifactDirectoryPath>/scratch/compact_context.md.
  - PreInvocation (invocationNum == 0): detects any new SYSTEM CHECKPOINT
    (/compact) in transcript.jsonl and injects the saved snapshot once via
    injectSteps so context is restored automatically.

Portable and fail-open by design: always outputs valid camelCase JSON and exits 0.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

TAIL_BYTES = 262_144  # Read at most last 256 KB of transcript.jsonl
MAX_INJECT_CHARS = 6_000
MAX_COLD_START_CHARS = 3_500
MAX_NOTES_AGE_SEC = 12 * 3600  # Skip stale session_notes.md older than 12h
IDLE_CACHE_EXPIRE_SEC = 55 * 60  # Prompt cache typically expires after ~1h idle
IDLE_WARN_MIN_CTX = 100_000  # Warn if resuming an idle session with >=100k ctx
MAX_MEMORY_ENTRIES = 10  # Cap cross-session workspace memory entries per workspace
CTX_WARN_TIERS = (180_000, 280_000)  # Green <180k | Yellow 180k-280k | Red >=280k
MAX_REPOS = 8
SCAN_MAX_DEPTH = 3
SCAN_BUDGET_SEC = 0.5
RUN_COMPACT_PATH = Path(__file__).resolve().with_name("run_compact.py")
WORKSPACE_MEMORY_DIR = Path.home() / ".gemini" / "antigravity-cli" / "workspace_memory"
SKIP_DIRS = {
    ".git",
    ".repo",
    ".cache",
    ".venv",
    "venv",
    "out",
    "build",
    "dist",
    "target",
    "node_modules",
    "__pycache__",
    "prebuilts",
    "decompiled",
}

ABS_PATH_RE = re.compile(r"(/(?:[A-Za-z0-9._+-]+/)+[A-Za-z0-9._+-]+)")
XML_META_RE = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.DOTALL)
XML_REQ_TAG_RE = re.compile(r"</?USER_REQUEST>")


def read_tail_lines(path: str, max_bytes: int = TAIL_BYTES) -> list[str]:
    if not path or not os.path.exists(path):
        return []
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            f.readline()  # discard partial first line
        data = f.read().decode("utf-8", errors="replace")
    return data.splitlines()


def clean_user_text(content: str) -> str:
    text = XML_META_RE.sub("", content)
    text = XML_REQ_TAG_RE.sub("", text)
    return " ".join(text.split()).strip()


def trim_at_line_boundary(text: str, max_chars: int) -> str:
    """Truncate text without cutting mid-line/mid-word when possible."""
    if len(text) <= max_chars:
        return text
    cut = text.rfind("\n", 0, max_chars)
    if cut < max_chars // 2:
        cut = text.rfind(" ", 0, max_chars)
    if cut <= 0:
        cut = max_chars
    return text[:cut].rstrip()


def scan_transcript(transcript_path: str) -> tuple[int, list[str], str, list[str], int]:
    """Return (latest_checkpoint_step, recent_user_inputs, last_assistant_reply, mentioned_paths, latest_ctx_tokens)."""
    latest_cp = -1
    latest_ctx = 0
    user_inputs: list[str] = []
    last_reply = ""
    mentioned_paths: list[str] = []
    seen_paths: set[str] = set()

    def collect_paths(blob: str) -> None:
        for m in ABS_PATH_RE.findall(blob):
            if m not in seen_paths and len(mentioned_paths) < 64:
                seen_paths.add(m)
                mentioned_paths.append(m)

    for line in read_tail_lines(transcript_path):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        stype = obj.get("type")
        if stype == "CHECKPOINT" and obj.get("source") == "SYSTEM":
            step = obj.get("step_index", -1)
            if isinstance(step, int) and step > latest_cp:
                latest_cp = step
        elif stype == "USER_INPUT":
            content = obj.get("content", "")
            if isinstance(content, str):
                collect_paths(content)
                text = clean_user_text(content)
                if text and text != "/compact":
                    user_inputs.append(text[:220])
        elif stype == "PLANNER_RESPONSE":
            inp = obj.get("input_tokens") or 0
            cac = obj.get("cache_read_tokens") or 0
            if inp + cac > 0:
                latest_ctx = int(inp + cac)
            content = obj.get("content", "")
            if isinstance(content, str) and content.strip():
                last_reply = content.strip()
                collect_paths(last_reply)
        else:
            # Also pick up paths from recent tool calls/outputs if present
            if "/" in line and len(mentioned_paths) < 64:
                collect_paths(line[:2000])

    return latest_cp, user_inputs[-6:], last_reply[-1800:], mentioned_paths, latest_ctx


def resolve_git_root(path: str) -> str:
    if not path:
        return ""
    target = path if os.path.isdir(path) else os.path.dirname(path)
    if not target or not os.path.isdir(target):
        return ""
    try:
        top = subprocess.run(
            ["git", "-C", target, "rev-parse", "--show-toplevel"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
            check=False,
        )
        return top.stdout.strip() if top.returncode == 0 else ""
    except Exception:
        return ""


def find_nested_git_repos(roots: list[str], budget_sec: float = SCAN_BUDGET_SEC) -> list[str]:
    """Shallow-scan workspace roots (depth <= SCAN_MAX_DEPTH) for nested .git repos."""
    found: list[str] = []
    deadline = time.monotonic() + budget_sec
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        queue: list[tuple[str, int]] = [(root, 0)]
        while queue and time.monotonic() < deadline and len(found) < MAX_REPOS * 2:
            cur, depth = queue.pop(0)
            if depth > 0 and os.path.exists(os.path.join(cur, ".git")):
                found.append(cur)
                # Keep scanning one level deeper only if depth < SCAN_MAX_DEPTH
            if depth >= SCAN_MAX_DEPTH:
                continue
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if time.monotonic() >= deadline:
                            break
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        name = entry.name
                        if name in SKIP_DIRS or name.startswith("."):
                            continue
                        queue.append((entry.path, depth + 1))
            except OSError:
                continue
    return found


def git_summary(root: str) -> tuple[str, bool]:
    """Return (formatted_markdown_line, is_dirty) for a git repo root."""
    if not root or not os.path.isdir(root):
        return "", False
    try:
        head = subprocess.run(
            ["git", "-C", root, "log", "-1", "--format=%h %s (%D)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
            check=False,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", root, "status", "--short"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
            check=False,
        ).stdout.strip().splitlines()
        dirty = ", ".join(status[:15]) if status else "clean"
        if len(status) > 15:
            dirty += f" (+{len(status) - 15} more)"
        return f"- `{root}`: `{head}` | status: {dirty}", bool(status)
    except Exception:
        return "", False


def discover_repos(cwd: str, workspaces: list[str], mentioned_paths: list[str]) -> list[str]:
    """Return deduplicated git roots: cwd + mentioned + workspace + nested repos."""
    ordered_candidates: list[str] = []
    if cwd:
        ordered_candidates.append(cwd)
    ordered_candidates.extend(mentioned_paths)
    ordered_candidates.extend(workspaces)
    ordered_candidates.extend(find_nested_git_repos([p for p in ([cwd] + list(workspaces)) if p]))

    roots: list[str] = []
    seen: set[str] = set()
    for cand in ordered_candidates:
        if len(roots) >= MAX_REPOS:
            break
        root = resolve_git_root(cand)
        if root and root not in seen:
            seen.add(root)
            roots.append(root)
    return roots


def load_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            return json.loads(state_path.read_text())
        except Exception:
            pass
    return {}


def save_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2))


def _memory_paths_for_anchor(anchor: str) -> tuple[Path, Path, str]:
    norm = os.path.realpath(anchor) if anchor and os.path.exists(anchor) else (anchor or "default")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(norm).name or "workspace")[:40]
    digest = hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:12]
    base = f"{slug}_{digest}"
    return (
        WORKSPACE_MEMORY_DIR / f"{base}.json",
        WORKSPACE_MEMORY_DIR / f"{base}.md",
        norm,
    )


def all_workspace_anchors(payload: dict) -> list[str]:
    """Return deduplicated realpaths for all workspacePaths + cwd."""
    raw = list(payload.get("workspacePaths") or [])
    cwd = payload.get("cwd", "")
    if cwd:
        raw.append(cwd)
    anchors: list[str] = []
    seen: set[str] = set()
    for p in raw:
        if not p:
            continue
        norm = os.path.realpath(p) if os.path.exists(p) else p
        if norm not in seen:
            seen.add(norm)
            anchors.append(norm)
    return anchors or ["default"]


def workspace_memory_paths(payload: dict) -> tuple[Path, Path, str]:
    """Return (json_path, md_path, workspace_key) for primary workspace memory."""
    return _memory_paths_for_anchor(all_workspace_anchors(payload)[0])


def conversation_key(payload: dict, scratch: Path) -> str:
    return (
        str(payload.get("conversationId") or "")
        or str(payload.get("artifactDirectoryPath") or "")
        or str(scratch)
    )


def render_workspace_memory_md(workspace_key: str, entries: list[dict]) -> str:
    lines = [
        f"# Workspace Session Memory ({len(entries)}/{MAX_MEMORY_ENTRIES})",
        f"- Workspace: `{workspace_key}`",
        "",
    ]
    for idx, entry in enumerate(entries, start=1):
        updated = entry.get("updatedAt", "")[:16].replace("T", " ")
        lines.append(f"## {idx}. {updated} UTC")
        repos = entry.get("repos") or []
        if repos:
            lines.append("Repos: " + " | ".join(repos[:4]))
        notes = (entry.get("notes") or "").strip()
        if notes:
            lines.append(notes)
        else:
            reqs = entry.get("recentRequests") or []
            if reqs:
                lines.append("Requests: " + "; ".join(reqs[-2:]))
            summary = (entry.get("lastSummary") or "").strip()
            if summary:
                lines.append("Summary: " + summary)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def update_workspace_memory(
    payload: dict,
    scratch: Path,
    user_inputs: list[str],
    last_reply: str,
    mentioned_paths: list[str],
) -> None:
    """Upsert this conversation's compact summary into the 10-entry workspace ring buffer."""
    json_path, md_path, ws_key = workspace_memory_paths(payload)
    conv_id = conversation_key(payload, scratch)

    cwd = payload.get("cwd", "")
    workspaces = payload.get("workspacePaths") or []
    repo_briefs: list[str] = []
    for root in discover_repos(cwd, list(workspaces), mentioned_paths)[:4]:
        line, _ = git_summary(root)
        if line:
            # Compact: "<repo_name>: <sha> <subject>"
            short = line.replace(f"- `{root}`: ", f"`{Path(root).name}`: ")
            repo_briefs.append(trim_at_line_boundary(short, 140))

    notes_excerpt = ""
    notes_file = scratch / "session_notes.md"
    if notes_file.exists():
        raw_notes = notes_file.read_text(errors="replace").strip()
        if raw_notes:
            notes_excerpt = trim_at_line_boundary(raw_notes, 450)

    entry = {
        "conversationId": conv_id,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "repos": repo_briefs,
        "notes": notes_excerpt,
        "recentRequests": [r[:120] for r in user_inputs[-2:]],
        "lastSummary": trim_at_line_boundary(" ".join(last_reply.split()), 260),
    }

    WORKSPACE_MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    # Write to every active workspace anchor so cold starts from any root in a
    # multi-workspace setup find the same recent session memory.
    for anchor in all_workspace_anchors(payload):
        json_path, md_path, ws_key = _memory_paths_for_anchor(anchor)
        existing: list[dict] = []
        if json_path.exists():
            try:
                data = json.loads(json_path.read_text())
                if isinstance(data, dict) and isinstance(data.get("entries"), list):
                    existing = data["entries"]
            except Exception:
                existing = []

        # Upsert by conversationId, keep newest first, cap at MAX_MEMORY_ENTRIES (10)
        filtered = [e for e in existing if e.get("conversationId") != conv_id]
        entries = ([entry] + filtered)[:MAX_MEMORY_ENTRIES]

        json_path.write_text(
            json.dumps(
                {
                    "workspace": ws_key,
                    "maxEntries": MAX_MEMORY_ENTRIES,
                    "entries": entries,
                },
                indent=2,
            )
        )
        md_path.write_text(render_workspace_memory_md(ws_key, entries))


def load_cold_start_memory(payload: dict, scratch: Path) -> tuple[str, Path]:
    """Load prior sessions' memory across all active workspace anchors (up to MAX_MEMORY_ENTRIES)."""
    conv_id = conversation_key(payload, scratch)
    primary_json, primary_md, primary_ws = workspace_memory_paths(payload)
    merged: dict[str, dict] = {}
    chosen_md = primary_md

    for anchor in all_workspace_anchors(payload):
        json_path, md_path, _ = _memory_paths_for_anchor(anchor)
        if not json_path.exists():
            continue
        try:
            data = json.loads(json_path.read_text())
            entries = data.get("entries") if isinstance(data, dict) else []
        except Exception:
            continue
        if not isinstance(entries, list):
            continue
        for e in entries:
            cid = e.get("conversationId")
            if not cid or cid == conv_id:
                continue
            prev = merged.get(cid)
            if not prev or str(e.get("updatedAt", "")) > str(prev.get("updatedAt", "")):
                merged[cid] = e
        if merged and chosen_md == primary_md and not primary_json.exists():
            chosen_md = md_path

    if not merged:
        return "", chosen_md

    prior = sorted(
        merged.values(),
        key=lambda e: str(e.get("updatedAt", "")),
        reverse=True,
    )[:MAX_MEMORY_ENTRIES]

    rendered = render_workspace_memory_md(primary_ws, prior)
    if len(rendered) > MAX_COLD_START_CHARS:
        rendered = (
            trim_at_line_boundary(rendered, MAX_COLD_START_CHARS)
            + f"\n... [truncated; full memory at {chosen_md}]"
        )
    return rendered, chosen_md


def build_snapshot(
    payload: dict,
    user_inputs: list[str],
    last_reply: str,
    mentioned_paths: list[str],
    scratch: Path,
) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cwd = payload.get("cwd", "")
    workspaces = payload.get("workspacePaths") or []

    parts = [
        "# Auto-Saved Session Context",
        f"- Updated: {now}",
        f"- CWD: `{cwd}`",
    ]

    git_lines: list[str] = []
    for root in discover_repos(cwd, list(workspaces), mentioned_paths):
        line, _ = git_summary(root)
        if line:
            git_lines.append(line)
    if git_lines:
        parts.append("\n## Active Repositories")
        parts.extend(git_lines)

    notes_file = scratch / "session_notes.md"
    if notes_file.exists():
        age_sec = time.time() - notes_file.stat().st_mtime
        if age_sec > MAX_NOTES_AGE_SEC:
            age_h = age_sec / 3600.0
            parts.append(
                f"\n## Persistent Session Notes\n"
                f"- Skipped stale `session_notes.md` ({age_h:.1f}h old > "
                f"{MAX_NOTES_AGE_SEC // 3600}h limit); update it for the current branch/task."
            )
        else:
            notes = notes_file.read_text(errors="replace").strip()
            if notes:
                parts.append("\n## Persistent Session Notes")
                trimmed = trim_at_line_boundary(notes, 2000)
                if len(trimmed) < len(notes):
                    trimmed += f"\n... [truncated; full notes at {notes_file}]"
                parts.append(trimmed)

    if user_inputs:
        parts.append("\n## Recent User Requests")
        for req in user_inputs:
            parts.append(f"- {req}")

    if last_reply:
        parts.append("\n## Last Assistant Summary")
        parts.append(last_reply)

    return "\n".join(parts).strip() + "\n"


def handle_stop(payload: dict, scratch: Path, state_path: Path) -> dict:
    transcript = payload.get("transcriptPath", "")
    latest_cp, user_inputs, last_reply, mentioned_paths, _ = scan_transcript(transcript)

    snap_path = scratch / "compact_context.md"
    scratch.mkdir(parents=True, exist_ok=True)
    snap_path.write_text(
        build_snapshot(payload, user_inputs, last_reply, mentioned_paths, scratch)
    )
    update_workspace_memory(payload, scratch, user_inputs, last_reply, mentioned_paths)

    state = load_state(state_path)
    # Record checkpoint baseline if not set yet so we only trigger on NEW /compact events
    if "lastInjectedCheckpoint" not in state:
        state["lastInjectedCheckpoint"] = latest_cp
    state["lastSnapshotAt"] = datetime.now(timezone.utc).isoformat()
    save_state(state_path, state)
    return {}


def handle_pre_invocation(payload: dict, scratch: Path, state_path: Path) -> dict:
    # Only check once per user turn (invocationNum == 0)
    if payload.get("invocationNum", 0) != 0:
        return {}

    transcript = payload.get("transcriptPath", "")
    latest_cp, user_inputs, _, _, latest_ctx = scan_transcript(transcript)
    state = load_state(state_path)

    # Case 0: Cold start of a brand-new conversation — inject cross-session workspace memory once
    if (
        not state.get("coldStartInjected")
        and latest_cp < 0
        and len(user_inputs) <= 1
    ):
        state["coldStartInjected"] = True
        save_state(state_path, state)
        memory_text, md_path = load_cold_start_memory(payload, scratch)
        if memory_text:
            msg = (
                f"[Cross-session workspace memory (up to {MAX_MEMORY_ENTRIES} recent sessions)]\n"
                f"Memory file: {md_path}\n"
                f"Use this to avoid re-exploring the repo on cold starts; verify current `git status` before editing.\n\n"
                f"{memory_text}"
            )
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": msg,
                        }
                    }
                ]
            }

    # Case 0b: Idle-gap cold resume of a large existing conversation (>55m idle, >=100k ctx)
    last_snap_iso = state.get("lastSnapshotAt")
    if last_snap_iso and latest_ctx >= IDLE_WARN_MIN_CTX:
        try:
            last_dt = datetime.fromisoformat(last_snap_iso)
            idle_sec = (datetime.now(timezone.utc) - last_dt).total_seconds()
        except Exception:
            idle_sec = 0.0
        if idle_sec >= IDLE_CACHE_EXPIRE_SEC and state.get("lastIdleWarnSnap") != last_snap_iso:
            state["lastIdleWarnSnap"] = last_snap_iso
            save_state(state_path, state)
            idle_h = idle_sec / 3600.0
            msg = (
                f"[Idle cold-start alert: {idle_h:.1f}h idle with ~{latest_ctx // 1000}k context — "
                f"server prompt cache likely expired (0% hit = full uncached re-read)]\n"
                f"Tell the user that resuming a large idle session re-ingests ~{latest_ctx // 1000}k fresh tokens; "
                f"recommend running `/compact` first or starting a fresh conversation (which auto-loads compact workspace memory at <5k tokens)."
            )
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": msg,
                        }
                    }
                ]
            }

    # Case 1: New /compact checkpoint — inject saved snapshot once + run_compact reminder
    last_injected = state.get("lastInjectedCheckpoint", -1)
    if latest_cp >= 0 and latest_cp > last_injected:
        state["lastInjectedCheckpoint"] = latest_cp
        state["lastWarnedCheckpoint"] = latest_cp
        state["lastWarnedTier"] = 0
        save_state(state_path, state)

        snap_path = scratch / "compact_context.md"
        if not snap_path.exists():
            return {}

        content = snap_path.read_text(errors="replace").strip()
        if not content:
            return {}
        if len(content) > MAX_INJECT_CHARS:
            content = (
                trim_at_line_boundary(content, MAX_INJECT_CHARS)
                + "\n... [truncated; full snapshot at "
                + str(snap_path)
                + "]"
            )

        msg = (
            f"[Auto-restored context after /compact (checkpoint step {latest_cp})]\n"
            f"Snapshot source: {snap_path}\n"
            f"Token-efficiency: wrap noisy commands and background builds with "
            f"`python3 {RUN_COMPACT_PATH} -- <cmd>` (batch SSH/reads; avoid 50-line paging).\n\n"
            f"{content}"
        )
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": msg,
                    }
                }
            ]
        }

    # Case 2: Proactive /compact nudge when uncompacted prompt crosses tier thresholds
    hit_tier = 0
    for tier in CTX_WARN_TIERS:
        if latest_ctx >= tier:
            hit_tier = tier
    if hit_tier > 0:
        warned_cp = state.get("lastWarnedCheckpoint", -2)
        warned_tier = state.get("lastWarnedTier", 0)
        if warned_cp != latest_cp or hit_tier > warned_tier:
            state["lastWarnedCheckpoint"] = latest_cp
            state["lastWarnedTier"] = hit_tier
            save_state(state_path, state)
            icon = "🔴" if hit_tier >= 280_000 else "🟡"
            msg = (
                f"[{icon} Context Warning: context reached ~{latest_ctx // 1000}k tokens "
                f"(tier {hit_tier // 1000}k; <180k ok | 180k-280k warn | >=280k urgent)]\n"
                f"Update `{scratch / 'session_notes.md'}` (<=120 lines / <=6 KB) with active state "
                f"and show `{icon} **Context Warning (~{latest_ctx // 1000}k tokens)**` (do not write literal RED/YELLOW text) "
                f"asking the user to run `/compact` (the agent cannot invoke `/compact` directly; built-in auto-compact remains active if enabled). "
                f"Avoid switching models mid-task (resets cache to 0%). "
                f"Wrap noisy/background commands with `python3 {RUN_COMPACT_PATH} -- <cmd>`."
            )
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": msg,
                        }
                    }
                ]
            }

    return {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return 0

    artifact_dir = payload.get("artifactDirectoryPath") or "/tmp/agy_compact_context"
    scratch = Path(artifact_dir) / "scratch"
    state_path = scratch / ".compact_hook_state.json"
    event = payload.get("hookEventName", "")

    try:
        if event == "Stop":
            result = handle_stop(payload, scratch, state_path)
        elif event == "PreInvocation":
            result = handle_pre_invocation(payload, scratch, state_path)
        else:
            result = {}
    except Exception:
        result = {}

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
