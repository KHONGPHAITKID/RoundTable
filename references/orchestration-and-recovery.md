# Orchestration, Recovery & Live Trace UI

## Evidence Pack, Typed Ledger & Path Promotion

When `--prepare` runs (or automatically when a session starts with context), `roundtable.py` writes an immutable baseline `session_dir/context/context_pack.md` and `session_dir/context/evidence_ledger.json` containing content-addressed `[EV-...]` entries:
- Problem statement wrapped in taint-fencing delimiters (`<<<UNTRUSTED_PROBLEM>>>`), mode, and `cwd` (plus read-only git snapshots in `repo` mode).
- Deterministic host adapters from `evidence_sources` (`file_slice`, `symbol_outline`, `git_diff`, and SSRF-guarded opt-in `url` snapshots when `allow_url_fetch: true`).
- Excerpts of validated `context_files` and full `extra_context` (without silently truncating at 12 KB).

`session_dir/context` is passed via `--read` to `ask.py` so every seat (including read-file-only `gemini` seats) has read-only access while sibling `seats/` directories stay hidden during blind Round 1. File citations with explicit `file:line` or inside `EVIDENCE:` bullets are mechanically verified (containment + line bounds) before appending to `evidence_paths.md` and `evidence_ledger.json`. Out-of-range line citations are logged to `evidence_rejections.json`.

## Structured Delta Debate, Phase Routing & Stopping

- **Phase Routing & Budget Caps:** `phase_profiles` (`r1` / `debate` / `ratify`) forward `--model` and `--effort` on both initial and resumed `ask.py` calls. `--max-cost-usd`, `--max-tokens`, and `--max-tokens-per-seat` enforce circuit breakers across metered and unpriced CLIs without recounting sleeping seats.
- **Round 1 (Blind):** Parallel execution with capability-aware read hints (provider names and models stay hidden).
- **Rounds 2+ (Structured Deltas):** Seats end with strict `PROPOSAL: <one-line>` and `STATUS: CONVERGED | OPEN | NEED_USER`, and may include `OBJECTIONS:`, `CONCESSIONS:`, and `EVIDENCE:` sections. Peer briefs transmit compact deltas preserving `PROPOSAL:`, blocking `OBJECTIONS:`, analytical rationale prose, and cite-by-ID `[EV-...]` references inside neutralized `<<<PEER_RESPONSE ...>>>` boundaries. When seats enter `ratify` or hold aligned proposals, briefs surface the canonical `PROPOSAL:` text so agreeing peers can reproduce it verbatim.
- **Invisible Verify Agent (Optional, Post-Round):** When enabled via `verify_agent` / `--verify-agent`, an isolated read-only audit runs after each round finishes (using a private room and `verifier/` directory blocked from council seats). It observes without modifying round outcomes, writing `verifier/rN-audit.json` plus `verifier/incidents.md` and `~/.council/verifier-incidents.md` whenever cheating, coercion, or anti-debate behavior is detected (see `references/verifier-playbook.md`).
- **Objection-Routed Sleep & Strict Convergence:** With `adaptive_dispatch: true` (default), seats already converged on the exact `candidate_version` sleep only when no active blocking objection implicates them (never starting a sleep on `max_rounds`). `roundtable.py` enforces **exact unanimity**: every active seat must hold an identical, non-empty `PROPOSAL:` and have ratified `candidate_version` while awake.
- **Artifacts & Events:** Every round atomically checkpoints `result.json`, `state.json` (protected by exclusive `session.lock` lease), `transcript.md`, executive `report.md`, and structured `events.jsonl`.
- **Outcomes:**
  - `converged`: All active seats ratified the exact same non-empty proposal on Round ≥ 2 with zero open blocking objections.
  - `stalled`: Two consecutive peer rounds produced unchanged proposals/statuses/objections without clean convergence.
  - `need_user`: A seat flagged `NEED_USER` (Round 1 `NEED_USER` is deferred one round unless `max_rounds == 1`).
  - `paused_user_notes`: Notes arrived in the room inbox (persisted before inbox acknowledgement).
  - `cap_reached`: `max_rounds`, metered `max_cost_usd`, `max_tokens`, or `max_tokens_per_seat` reached.
  - `cancelled`: Session stopped via `SIGTERM`/`SIGINT` or Trace UI `cancel.flag` without counting seat failure strikes.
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
