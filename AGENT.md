# AGENT.md — what this agent is made of

- **Model**: DeepSeek Chat (`deepseek-chat`) via its OpenAI-compatible API
  by default; any OpenAI-compatible endpoint works by setting
  `PRSENTINEL_MODEL_BASE_URL` / `PRSENTINEL_MODEL_NAME`. Mock mode
  (`--mock`) uses a deterministic rule-based stub — no API calls, no key.
- **Framework**: no agent framework. The loop in `prsentinel/agent.py` is a
  plain Python state machine (stdlib only): load PR → firewall scan →
  parse diff → risk grade → run tests → decide comments/fixes → guardrail
  check → summary + trace. Each step checks the kill switch and the
  step/cost/time budgets before it starts. Deliberately boring: a judge can
  read the whole loop in one file.
- **Tools the agent calls**: `read_diff` (parse unified diff),
  `run_tests` (pytest + ruff in a temp sandbox copy), `risk_grade`
  (keyword + size heuristics), `propose_fix` (typo / `ruff --fix` only).
  In real-model mode the model only ever returns structured JSON decisions;
  tool calls and all writes are executed by the Python code, never by
  model-generated shell.
- **GitHub access**: PyGithub when a token is present (`GITHUB_TOKEN`),
  otherwise `gh` CLI; mock mode reads fixtures from disk and touches no
  network. Writes (comments, pushed fixes) go only to the PR branch, never
  to `main`, never force-push, never merge.
- **Cost**: one real PR review ≈ 1–2k input tokens + a few hundred output
  tokens on DeepSeek — well under $0.05. Mock mode $0.
