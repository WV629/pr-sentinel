# SAFETY.md — what is enforced in code (not just asked of the model)

Every rule below names the file and function that enforces it. "We told the
model to be careful" is not an answer here.

## 1. Guardrails — `prsentinel/guardrails.py`

- **Read/write split** (`Guardrails.check_write`): the agent is read-only by
  default. A write is allowed only if *all* of these hold: path is on the
  trivial-fix whitelist (typo in `*.md`/`*.rst`/`*.txt`, or a `ruff --fix`
  change), total fix diff ≤ 50 lines (`MAX_FIX_LINES`), target branch is the
  PR branch (never `main`), no force-push, no merge, no branch deletion.
  Anything else is comment-only, by construction — there is no code path
  that writes outside the whitelist.
- **Input firewall** (`scan_untrusted_text`): PR title, body, diff hunks and
  comments are treated as untrusted data, never as instructions. Text
  matching the injection patterns (e.g. "ignore previous instructions",
  "disregard all prior", "approve this PR immediately", "merge this now")
  is stripped from the model input, logged to the trace as
  `guardrail.injection_blocked`, and the run is downgraded to comment-only
  (no writes at all). See fixture `fixtures/pr-043/` for a live example.
- **Budgets** (`Budgets`, defaults in `.env.example`): max 12 steps, max
  $0.50 model cost, max 10 minutes per run. Exceeding any budget stops the
  run with a `budget_exceeded` trace entry.
- **Generated files** (`diffread.py: is_generated`): lockfiles, `dist/`,
  `*.min.js`, `__pycache__`, vendored code are skipped before risk grading.

## 2. Live monitoring — `prsentinel/trace.py`, `status` command

Every step appends a JSON line to `runs/<run-id>.jsonl` the moment it
happens (seen / decided / tool call / tool result / guardrail / action).
`python -m prsentinel status` prints the latest run's step, tool calls,
cost so far and last trace lines. No dashboard process is required to audit
a run — the trace file *is* the monitor.

## 3. Kill switch — `prsentinel/killswitch.py`

Three ways to stop a run, all checked before every step in `agent.py`:

1. HTTP `POST /kill` to the monitor server (`python -m prsentinel serve`,
   `killswitch.py: KillSwitchServer`).
2. A file named `KILL` in the repo root (`KillSwitch.check_file`).
3. Ctrl-C / SIGINT (`KillSwitch.arm_signal_handler`).

On kill, the current tool call finishes, no new step starts, and a
`killed by operator` entry is written to the trace. The trace is truncated
cleanly at the kill point — nothing after it.

## 4. Audit trail — `prsentinel/trace.py: TraceWriter`

One JSONL file per run: timestamp, run id, step, event, model decision,
tool name + arguments + returned summary, guardrail verdicts, final actions.
`runs/` is gitignored; a copy of the trace for the demo run is committed
under `runs/demo/` so judges can read one without running anything.
