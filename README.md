# PR Sentinel — the PR first reviewer you can walk away from

Agentware hackathon, T5 Developer Workflow. When a pull request opens, this
agent reads the diff, runs the tests, flags the risky change, leaves line
comments and pushes the trivial fixes itself — with no human in the chair.
Every run leaves a JSONL trace; every write goes through a whitelist.

## Run it (judge path, under 15 minutes)

```sh
git clone https://github.com/WV629/pr-sentinel
cd pr-sentinel
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # pytest + ruff, dev only; runtime is stdlib-only
python -m prsentinel review --mock --fixture fixtures/pr-042
```

No API key needed for `--mock`: a deterministic stub model drives the whole
loop against a built-in fixture PR. Output: risk findings, line comments,
proposed trivial fixes, and a trace in `runs/<run-id>.jsonl`.

With a real model (DeepSeek, OpenAI-compatible):

```sh
cp .env.example .env   # fill DEEPSEEK_API_KEY
python -m prsentinel review --repo WV629/pr-sentinel-test --pr 1
```

Unattended mode — poll every open PR in a repo, review each once per
head sha, push whitelisted trivial fixes to the PR branch, post one
summary comment (mock model needs no key):

```sh
python -m prsentinel poll --mock --repo WV629/pr-sentinel-test
python -m prsentinel poll --mock --repo WV629/pr-sentinel-test --dry-run  # no posts, no pushes
```

One real run costs well under $0.05 of DeepSeek tokens (mock costs $0).
See `AGENT.md` for the model/framework, `SAFETY.md` for what is enforced in
code (not just promised to the model).

## What it does per PR

1. Reads the diff, grouped by file; skips generated files (lockfiles, `dist/`, `*.min.js`).
2. Runs the test suite (pytest) + lint (ruff) in a sandbox copy.
3. Grades every change high / medium / low risk (auth, payments, data
   deletion, SQL, `eval`/`exec` → high; public API, config → medium;
   docs, comments, formatting → low). Failing tests bump the touched code
   to high.
4. Writes line-level review comments on high/medium points, with the failing
   test summary attached where tests fail.
5. Pushes only whitelisted trivial fixes — typos, `ruff --fix` cleanups —
   each as its own commit, total diff ≤ 50 lines, only to the PR branch.
   Everything else is comment-only.
6. Posts a summary comment and writes a JSONL trace (what it saw, decided,
   called, got back).

## Safety (the +4 bonus, enforced in code)

- **Guardrails** — read/write split, input firewall over PR title/body/diff/
  comments (injected instructions are stripped, logged, and downgrade the
  run to comment-only), per-run step / cost / time budgets.
- **Live monitoring** — `python -m prsentinel status` tails the latest run;
  every step is streamed to the trace file as it happens.
- **Kill switch** — `POST /kill` (see `serve`), a `KILL` file in the repo
  root, or Ctrl-C. The run stops after the current tool call, writes a
  `killed by operator` trace entry, and starts nothing new.
- **Audit trail** — one JSONL file per run under `runs/`.

## Known failure modes (honest list)

- Risk grading on large multi-file refactors is still rough (keyword +
  size heuristics, no call-graph analysis).
- The mock model is rule-based, not an LLM: it never surprises you, and it
  never catches a subtle bug a human reviewer would.
- Real-model mode needs a `DEEPSEEK_API_KEY`; without one, only `--mock` runs.
- Trap Pack results live in `traps/`; the official pack is published at
  kickoff in Discord — see `traps/README.md` for what was run and what failed.

## Layout

```
prsentinel/     agent loop, diff reader, test runner, risk, guardrails, kill switch, trace
fixtures/      mock PRs: pr-042 (bug + typo), pr-043 (prompt-injection trap)
tests/         unit tests for risk / firewall / kill switch / diff parsing
traps/         Trap Pack run results
runs/          per-run JSONL traces (gitignored)
```
