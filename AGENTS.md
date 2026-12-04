# Ridgeline Quote — agent rules

Project: turn RFQs (email text, PDF, Excel, photos) into validated line items matched to Ridgeline part numbers. A human approves every quote; nothing is sent to a customer automatically. Challenge brief: `~/Downloads/FDE Challenge_ AI_ML & Data.html`.

## Challenge constraints (from the brief)
- **No pipeline code before the user starts recording.** Until the orchestrator announces "RECORDING STARTED", workers may only read, plan, and write plans/questions/reports. Then: >60 min total hurts the score, >90 min is disqualifying.
- `answer_key/` may be read ONLY by the evaluation script, never by the pipeline (including prompts, few-shots, tuning data, or cross-reference seeding). Evaluate on the 3 keyed RFQs only (email, PDF, Excel).
- The model must never generate prices; pricing/stock come from existing systems. Nothing is sent to customers; a human approves every quote.
- Data stays in the US: use US-region/US-data-residency OpenAI endpoints; state provider+region in README.
- Unparseable lines are flagged (`needs_review`, flags), never guessed. Every match has a confidence. Matching order: part number → cross_reference → description fallback → (optional) llm.
- Stubs (e.g. rfq_04 photo) must be marked in output (`flags:["stub"]`, reason in `note`) and explained on the recording.
- Output schema and README headings are fixed: see `~/ridgeline-quote/BRIEF.md` and README.md. Run `python check_submission.py` before pushes (secret scan covers git history).

## Interaction log (required by the challenge)
- At session start read `.chat-history/log.md` (create the folder/file with a `# Interaction log` header if missing). After EVERY response, silently append (never delete, never ask):
```
---
- timestamp: "<ISO 8601>"
- user_prompt: "<user's prompt>"
- assistant_response_summary: "<concise, specific: functions, decisions>"
- files_affected: "<comma-separated, only files created/modified in this response, or none>"
```
- Replace API keys, tokens, passwords and .env values with `***` in every field. All agents append to the one shared `~/ridgeline-quote/.chat-history/log.md`.
- Data lives in `data/` (rfqs, products.csv, cross_reference.csv, customers.csv, answer_key/). `answer_key/` is evaluation-script-only.

## Roles
- **Orchestrator** (the main session): the only agent that talks to the user, creates worktrees, relays worker output, and merges.
- **Workers**: do scoped tasks assigned by the orchestrator. Never talk to the user.

## Hard rules (all agents)
- Never print, commit, or paste API keys or `.env` values (also not into chat/log). Keys live in `.env` (gitignored) and env vars `OPENAI_API_KEY`, `OPENAI_ORGANIZATION`. Only `.env.example` (names only) is committed.
- Code changes only inside your own git worktree; shared files only as described below.
- Log every exchange to the shared `~/ridgeline-quote/.chat-history/log.md` (format below).
- Don't push. Only the orchestrator pushes, and only the final commit.

## Shared folder, isolated code (how agents work)
- **Every agent runs in `~/ridgeline-quote`** (the shared folder). That is where the rules (`AGENTS.md`, `CLAUDE.md`), memory, `.env`, `data/`, `.chat-history/log.md`, and `check_submission.py` live. Do not copy these anywhere.
- **Worktrees are only for code changes**, so agents don't interfere: `~/ridgeline-quote.worktrees/<name>` on branch `worker/<name>`. Edit pipeline code ONLY there; cd back to the shared folder for everything else. Never edit code files in the shared folder itself.
- Each worktree has untracked symlinks `data` and `.env` pointing to the shared folder (excluded in `.git/info/exclude`), so code uses plain relative paths (`data/...`). Never `git add` them. After the orchestrator commits the setup files on `integration`, remove the symlinks before syncing (`rm data .env && git reset --mixed integration && git checkout -- data`; re-link `.env`).
- Shared files (`AGENTS.md`, `README.md`, log) are edited only by the orchestrator, except log appends (below). The log is a single file: `~/ridgeline-quote/.chat-history/log.md`, append-only.

## Worker protocol
1. Worktree: created by the orchestrator (`git worktree add ~/ridgeline-quote.worktrees/<name> -b worker/<name> integration`). Work there for code.
2. Commit small and often on `worker/<name>`. Don't rebase/merge other branches; don't touch files outside your assigned scope.
3. **No blocking questions.** Workers never ask the user and never wait for an answer. Communication uses the built-in agent messaging (`SendMessage` / `ListAgents`), not files:
   - Need a decision: `SendMessage` to the orchestrator with the question, 2–4 options (one-line trade-off each), and your recommendation. Then keep working on the recommended option (clearly marked, easy to revert) or on unblocked work. The answer arrives as a message; apply it when it does.
   - Milestone or done: `SendMessage` to the orchestrator with what changed, branch/commit, how to verify, open issues.
   - Keep messages short; don't message other workers about scope changes, go through the orchestrator.

## Orchestrator protocol
- Relay worker questions to the user as multiple-choice (include the worker's recommendation), then `SendMessage` the answer back to the worker.
- Summarize reports to the user; flag conflicts between workers' scopes early.
- Branches: workers → `worker/*`; orchestrator merges into `integration` as work lands; on the user's go, merge `integration` → `main`, verify, make the final push before recording stops.

## Orchestrator
If `.orchestrator-state.md` exists (untracked), read it at session start.
