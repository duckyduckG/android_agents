---
name: usage-improvement
description: >-
  Reduce agent input, cache-read, and output token usage by 30-60%+ without
  reducing code quality, reasoning depth, or verification rigor. Use in any
  session when searching codebases, reading files, inspecting logs or caches,
  running builds or tests, batching tool calls, or delegating broad research.
---

# Usage Improvement & Context Engineering

Treat context and turns as a finite budget: every extra turn replays the entire
prompt (100k–250k+ tokens), and output tokens cost ~3–5× input tokens. Optimize
**how data is retrieved and bounded** — never cut reasoning depth, caller
inspection, or build/runtime verification.

## 1. Non-Negotiable Quality Guarantee
- Never skip reading a relevant caller, lock, macro, state transition, or test
  needed to verify a fix.
- Never guess hardware registers, ioctl numbers, UAPI constants, units, or CLI
  flags — verify them in authoritative local headers/sources/DTS first before
  editing or calling `search_web`.
- Never declare a fix complete without verifying build/runtime exit status.

## 2. Turn Economics & Tool Batching
- **Batch independent work in 1 turn:** Issue all independent `read_file`,
  `rg`/`run_command`, and `edit_file` calls in parallel; combine tiny related
  shell checks into one labeled command (`&&` for dependent, `;` for
  independent) or one `ssh ... 'bash -s'` heredoc.
- **Keep quick probes `< 10 s` (avoid async turn-splitting):** A command that
  crosses the 10 s `WaitMsBeforeAsync` cap splits 1 turn into 3 (launch → wait
  reply → wakeup). Bound quick diagnostics so they finish synchronously (e.g.
  `logcat -d -t 500` instead of full `logcat -b all`, `journalctl -b 0 -n 80`,
  `--attempts 3` for smoke verification).
- **Never speculatively launch broader dumps before reading the first capture:**
  If you already saved a log, read it first instead of firing a second broader
  `logcat`/`dmesg` capture in parallel.
- **Explicit background stop rule:** After launching a long background task or
  subagent, either do unrelated work or **end the turn with zero tool calls**.
  Never poll `manage_task(Action="status")` or set `schedule` timers to wait —
  rely on reactive completion wakeup.
- **Output-token discipline:** Keep replies terse and structured (`file:line`,
  root cause, verification). Never echo diffs, file contents, or tool stdout
  verbatim.

## 3. Zero Unfiltered Output (Target: 0 Truncated Steps)
- **Wrap noisy commands & background jobs with `run_compact.py`:**
  `python3 <skill-dir>/scripts/run_compact.py -- <cmd>` (default `8500B` cap,
  saves full log, merges `stderr`, clips long lines). Use for all builds
  (`make`, `ninja`, `meson`, `cmake`, `cargo`, `build_*.sh`), test suites,
  verbose `git log`, and any command likely to run in the background. Never
  rely on `| tail` alone without `2>&1`.
- **Filter at the source / remote side:** Filter `ssh` and `adb shell` outputs
  *inside* the remote command before stdout returns (`grep -iE ... | tail -n 80`,
  `cut -c1-200`, `uniq`). Cap `rg`/`grep` with `-m <N>` or `| head -n 60`.
- **Logs & diffs:** Scope `dmesg`/`journalctl` (`-b 0`/`--since`/`-n 80`) and
  `logcat` (`-d -t 500`, tag filter). Use `git diff --stat` before
  `git diff -- <path>`, `-q` on bulk git ops, and `GIT_PAGER=cat`/`--no-pager`.
- **Never re-run a command just to reformat/grep its output:** Inspect the saved
  log (`/tmp/agent_compact_*.log` or `local/results/*.log`) with `sed -n` or
  `rg -n`.

## 4. File-Read & Search Discipline
- **`<= 400` lines vs `> 400` lines:**
  - Read `<= 400`-line scripts/configs/docs **whole in one `read_file` call**
    (avoid 50-line sequential paging that wastes turns and misses later blocks).
  - For files `> 400` lines (or unknown size), run `rg -n` first for exact line
    anchors, then read the complete enclosing function/block in one
    `StartLine`/`EndLine` call.
- **Never re-read unchanged files or overlapping slices:** Reuse in-context
  reads and `file:line` anchors; use `git status -s` / `git diff --stat` to
  confirm changes.
- **Exclude generated/build trees & prefer `git grep`:** Never search or read
  `out/`, `out-work/`, `build/`, `work/`, `dist/`, `target/`, `.cache/`,
  `.git/`, `node_modules/`, `__pycache__/`, `*.ninja`, `*.log`, `*.patch`
  unless asked. Inside git repos, always prefer `git grep -n` or `rg -n`
  (respects `.gitignore`) over raw `grep -rn` (which crawls huge untracked
  build trees and times out).
- **Verify paths & git repos first:** Check exact filenames (`ls`/glob) before
  opening; guard exploratory git commands with `git -C DIR rev-parse --git-dir`.
  Never run unbounded `git log --grep` on large monorepos without `base..HEAD`
  or a pathspec.
- **Targeted edits & safe staging:** Prefer `edit_file` hunks over full-file
  `write_file`. Never run `git add`/`git commit` in parallel with `edit_file`
  on the same file, and never run `git add -A` right after editing `.gitignore`
  or moving ignored build directories — check `git status -s | head -n 30` or
  stage explicit paths first.

## 5. Avoid Failing Loops & Target-Runtime Gotchas
- **Stop after 2 identical failures:** If a command fails with the same exit
  code twice, stop retrying — inspect the saved log or header/Makefile first.
- **Update test assertions before running multi-suite tests:** After
  refactoring paths, flags, or log messages, run `git grep -n` against `tests/`
  and update matching assertions *before* executing the test suite so you avoid
  repeated edit→fail→rerun loops.
- **Check prerequisites inline:** Verify `[ "$(id -u)" = 0 ]`, `command -v`,
  and paths inside the same command; guard expected-miss `grep` with `|| true`
  under `set -e`/`pipefail`.
- **Target vs host shell differences:** Do not assume GNU tools (`file`, Pillow,
  procps `pkill`) exist on Android or minimal rootfs. On Android `toybox`,
  `pkill -f` can kill its own `adb shell` subshell — prefer exact service
  controls (`stop`/`start <svc>`, `systemctl`). Never stop critical core
  daemons (e.g. `vendor.qseecomd` on Qualcomm Android) without accounting for
  watchdog reboots.
- **Exclusive hardware devices:** Never open `/dev/media0`, `/dev/video*`,
  `/dev/elan_qsee`, or `/dev/dri/card0` from two parallel commands; serialize
  device probes and stop foreground holders first. Probe V4L2/GStreamer caps in
  the same SSH call before running capture pipelines.
- **Build-system hygiene:**
  - Use repo helpers (`build_linux_kernel.sh --local`, `build_submodule.sh`,
    `tools/ssh_*.sh`) instead of ad-hoc commands; cross-compile on host, never
    on target.
  - For out-of-tree Linux kernel builds (`O=$OUT`), **never** pass `M=drivers/...`
    for in-tree modules (it writes `.ko` into source and leaves stale `.ko` in
    `$OUT`); use incremental `make -C $KDIR O=$OUT ... modules` and verify
    `.ko` `mtime`/`sha256sum` before deploying.
  - After editing defconfig/Kconfig, verify the symbol in `.config`.
  - For bootloops/panics, capture `adb wait-for-device && adb shell dmesg -w`
    before hypothesizing or rebuilding.
  - Fold fixes for unpushed local commits into their originating commits.

## 6. Cache Prefix Stability & Context Thresholds
Only the **user** can run `/compact` (the agent can only warn; harness
auto-compact remains active if enabled). Single source of truth (matching
`compact_context_hook.py`):
- **Green (`< 180k` tokens):** Normal operation.
- **Yellow (`180k – 280k` tokens):** Update `session_notes.md` and show a
  colored **`🟡 Context Warning (~Xk tokens)`** (never print literal `"RED"` or
  `"YELLOW"` text) asking the user to run `/compact` at the next milestone;
  avoid long multi-step chains.
- **Red (`>= 280k` tokens):** Show a colored **`🔴 Context Warning (~Xk tokens)`**
  asking the user to run `/compact` immediately before large edits or builds.
- **Prefix immutability:** Keep system instructions, skills, and `<user_rules>`
  (`AGENTS.md`) static during active large sessions (`>= 100k`). Editing
  `AGENTS.md` mid-session mutates `<user_rules>` at the top of the prompt and
  drops cache hit `99% → 0%`. Batch rule edits right after `/compact` or at end
  of a work block unless explicitly requested.
- **No mid-task model switches:** Switching models invalidates the prompt cache
  (`0%` hit). Warn the user to `/compact`, finish the task, or start a new
  conversation first.
- **Idle cold-start (`> 1h` gap on `>= 100k`):** Server-side prompt cache
  expires after ~1h; resuming a 200k+ idle session re-bills the full context as
  fresh tokens. After hours/days away, run `/compact` first or start a **new
  conversation** (`compact_context_hook.py` injects bounded cross-session
  memory at `< 5k` tokens).

## 7. Subagent Isolation & Bounded Memory
- **Delegate selectively:** Offload noisy multi-step investigations (>6 files,
  binary RE, driver bisect) to a subagent with a strict return contract (root
  cause, `file:line`, patch, verification). Handle 1–3 targeted lookups directly.
- **Brief subagents on hygiene:** Subagents do not inherit skill reads. Include:
  *"Use `run_compact.py` for builds/logs, batch parallel calls, pass
  `StartLine`/`EndLine` on files >400 lines, check local trees before
  `search_web`, and cross-compile on host."*
- **Bounded `session_notes.md` (`<= 120` lines / `<= 6 KB`):** Update
  `<artifactDirectoryPath>/scratch/session_notes.md` at milestones with repo
  HEADs, verified `file:line` anchors, failed approaches, and exact next step
  (overwrite resolved items in place).
- **Hook-managed restore (`scripts/compact_context_hook.py`):**
  - `Stop` mirrors compact state into `~/.gemini/antigravity-cli/workspace_memory/`
    for **every** active workspace root + `cwd` (FIFO cap: **10 entries**).
  - `PreInvocation` auto-restores after `/compact`, merges cross-session memory
    on cold starts (`< 5k` tokens), alerts on idle (`>= 55m`, `>= 100k`) cache
    expiry, and warns at `180k` (Yellow) / `280k` (Red).
