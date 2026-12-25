# Orchestration, Recovery & Live Trace UI

## Evidence Pack & Path Promotion

When `--prepare` runs (or automatically when a session starts with context), `roundtable.py` writes an immutable baseline `session_dir/context/context_pack.md` containing:
- Problem statement, mode, and `cwd` (plus read-only `git rev-parse` / `git status` / `git diff --stat` in `repo` mode when inside a git repo).
- Excerpts of validated `context_files` and full `extra_context` (without silently truncating at 12 KB).

`session_dir/context` is passed via `--read` to `ask.py` so every seat (including read-file-only `gemini` seats) has read-only access while sibling `seats/` directories stay hidden during blind Round 1. Verified file paths cited by seats in Round 1 are validated for containment and appended to `session_dir/context/evidence_paths.md` for Rounds 2+.

## Structured Delta Debate & Stopping

- **Round 1 (Blind):** Parallel execution with capability-aware read hints (provider names and models stay hidden).
- **Rounds 2+ (Structured Deltas):** Seats end with strict `PROPOSAL: <one-line>` and `STATUS: CONVERGED | OPEN | NEED_USER`, and may include `OBJECTIONS:`, `CONCESSIONS:`, and `EVIDENCE:` sections. Peer briefs transmit compact capped deltas (preserving unresolved objections verbatim) instead of full verbatim essays, and strip repeated static instructions on resumed sessions.
- **Selective Redispatch & Final Ratification:** With `adaptive_dispatch: true` (default), seats that already voted `CONVERGED` in Round ≥ 2 can sleep if proposals and objections are unchanged, waking automatically if challenged or for a mandatory final ratification round.
- **Outcomes:**
  - `converged`: All active seats ratified the same version on Round ≥ 2 (check `degraded`, `dropped_seats`, and `synthesis.proposal_divergence_warning`).
  - `stalled`: Two consecutive peer rounds produced unchanged `OPEN` proposals/statuses (saves wasted rounds).
  - `need_user`: A seat flagged `NEED_USER` (Round 1 `NEED_USER` is deferred one round unless `max_rounds == 1`).
  - `paused_user_notes`: Notes arrived in the room inbox.
  - `cap_reached`: `max_rounds` or metered `max_cost_usd` reached.
  - `error`: `< 2` active seats remain, `0` seats succeeded, or an uncertain process kill occurred (`UNCERTAIN_KILL_MARKER`).

## Resuming Sessions

Inspect status or resume any `need_user`, `paused_user_notes`, `stalled`, or `cap_reached` session without re-running Round 1:

```bash
python3 SCRIPTS/roundtable.py --session /path/to/session --status
python3 SCRIPTS/roundtable.py --session /path/to/session --continue --note "Use Postgres; skip Redis" --max-rounds 6
```

## Live Trace UI

- Standalone zero-dependency local dashboard: `python3 SCRIPTS/ui.py` (`http://127.0.0.1:8766/`).
- Compatible local hubs (such as AI Ops Hub on `:8765`) or `council/scripts/watch.py --room <slug>` also work.
