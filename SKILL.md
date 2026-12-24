---
name: roundtable
description: "Run a role-based multi-agent roundtable debate across 2-6 seats using Gemini (agy), Codex, and/or Claude (including multiple seats per provider with different models). Always guides the user to construct the council first in strict order: (1) provider seat counts, (2) model per seat, (3) roles and role-to-seat permutation asked last—never assuming fixed models or fixed role assignments. Use for \"/roundtable\", \"$roundtable\", \"roundtable\", \"role-based council\", \"have multiple agents discuss with roles\", or \"multi-perspective debate\". Not for trivial edits, single-guest second opinions, or formal plan-bound build loops (use council for 1-on-1 asks or plan loops)."
---

# Roundtable

Run a structured, read-only **role-based debate** across 2–6 seats using `gemini` (`agy`), `codex`, and/or `claude`. Multiple seats may share the same provider, each with its own model, effort, timeout, and role. `SCRIPTS` means the `scripts/` folder beside this `SKILL.md` (`SCRIPTS/roundtable.py` wraps the sibling `council/scripts/ask.py`, or `$COUNCIL_ASK_SCRIPT` / `--ask-script`, keeping read-only sandboxing, hook/MCP isolation, and session resume). See [INSTALL.md](INSTALL.md) for sharing with Codex/Claude/Antigravity users.

For `claude`, `roundtable.py` automatically forwards allowlisted API env vars (`ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_MODEL`, `API_TIMEOUT_MS`) from `~/.claude/settings.json` into the subprocess environment only — never printing or storing secrets, and without needing `/login`.

> **Network caveat:** Upstream `council/scripts/ask.py` leaves web search/fetch enabled in read rounds for `claude` and `gemini`. Do not point `cwd`/`read_dirs` at secret-bearing folders or paste credentials into `extra_context`. (`roundtable.py` rejects `~` and `/` for `cwd` and `read_dirs`, and fails fast if any `context_files` entry lies outside them.)

## Step 1 — Construct the council with the user (MANDATORY, in strict order)

**Never assume fixed models or fixed role-to-provider mappings.** Skip only the sub-steps the user already answered explicitly in their message; ask any missing sub-steps in this exact order (`ask_question` in Antigravity, `AskUserQuestion` in Claude Code, or brief numbered prompts in Codex):

### 1a. Provider seat counts (2–6 seats total)
Ask how many seats of each CLI to include:
- Example presets to offer:
  - `1 Gemini + 1 Codex + 1 Claude` *(3 seats, 3 families)*
  - `2 Gemini + 2 Codex + 2 Claude` *(6 seats, deep panel)*
  - `2 Codex + 1 Gemini` *(3 seats, mixed)*
  - `3x Codex` *(3 seats, Codex-only with distinct roles/efforts)*
  - `1 Gemini + 1 Codex` *(2 seats, fast pair)*
  - Or any custom `G / X / C` counts totaling 2–6 seats (including same-family panels like `2–6x Codex` or `2–6x Gemini`).

### 1b. Model (and optional effort) per seat
Once the seat counts are chosen, ask which model to use for each seat (`#1..#N`) — **do not lock a fixed default model per provider**:
- Offer each CLI's configured default (`"model": null`) **or** explicit per-seat model overrides (e.g., assigning two different models across two `gemini` seats, or passing an explicit `effort` such as `xhigh`/`high`/`medium`).
- If the user wants to browse available Antigravity models before choosing, run `agy models` (read-only) and show the list.
- *(1a and 1b may be combined in one prompt only when the seat counts are already preset; otherwise ask 1a first so you know how many per-seat model slots to offer.)*

### 1c. Roles & role-to-seat permutation (ASK LAST)
**Always ask this last**, only after the exact seat list (`#1..#N`, each with its provider and model) is locked.

Ask the user:
1. Which **N roles/perspectives** they want for this problem, offering suggestions matching `N`:
   - `2 seats`: Balanced Pair (*Architect*, *Skeptic (Blast-Radius)*)
   - `3 seats`: Engineering Trio (*Architect*, *Skeptic (Blast-Radius)*, *Security & Ops Pragmatist*), Feature Design Trio (*Product/UX*, *Backend Architect*, *Infra & Reliability*), or Debug/Incident Trio (*Root-Cause Investigator*, *Runtime Skeptic*, *Minimal-Fix Pragmatist*)
   - `4–6 seats`: Deep Panel (pick from *Architecture*, *Security/DB*, *Concurrency*, *Correctness*, *Ops*, *UX*, *Performance*, or custom roles)
2. **How to permute/assign those roles across seats `#1..#N`** — show the numbered seat list (provider + model) and let the user pick, swap, or customize which seat holds each role. Never silently bind a role to a fixed provider.
   - *Tool asymmetry hint (informational only):* In read-only rounds, `codex` has a read-only shell (`git`, `rg`, `python3`), `claude` has `Read/Glob/Grep` (no shell), and `gemini` has `read_file` by exact path only — so putting `codex` on git/repo-audit roles is often useful if the user wants a suggestion, while keeping the choice theirs.

If any provider holds more than one seat, disclose plainly that those seats provide distinct lenses (and optionally distinct models) but share the same model family's blind spots.

## Step 2 — Gather preflight context and build the spec

Run a quick, read-only preflight before launching seats (do not edit project files). Because `gemini` read-only rounds only have `read_file` by exact path (no `glob`/`grep`/`git`) and `claude` read-only rounds have no `git`/shell, list exact full paths in `context_files` (all inside `cwd` or `read_dirs`) and put exact commit SHAs, worktree locations, diffs, or log snippets into `extra_context` so all seats start from the same ground truth instead of burning Round 1 calls re-discovering files.

Set `"host"` to the active harness (`"gemini"`, `"claude"`, or `"codex"`). Populate `"seats"` using the exact provider counts, per-seat models/efforts, and role-to-seat permutation the user chose in Step 1. For slower reasoning models (e.g., `claude` running `opus` or custom thinking endpoints on large repo audits), set per-seat `"r1_timeout": 900` / `"timeout": 900` (and `"effort": "medium"` if desired) so Round 1 exploration doesn't get killed at 600s and lose session state. Prefer passing the spec via **stdin (`--spec -`)** so specs never sit in world-readable `/tmp`.

```json
{
  "topic": "Short title",
  "problem": "Concrete question, constraints, and what a good answer decides",
  "context_files": ["/abs/path/to/file1.py"],
  "extra_context": "Optional git SHA / diff / logs / snippets",
  "cwd": "/abs/path/to/repo",
  "read_dirs": [],
  "host": "<gemini|claude|codex>",
  "max_rounds": 4,
  "timeout": 600,
  "seats": [
    {
      "id": "<seat-1-slug>",
      "role": "<assigned-role-1>",
      "provider": "<gemini|codex|claude>",
      "model": null,
      "effort": null,
      "mandate": "<specific lens/mandate for role 1>"
    },
    {
      "id": "<seat-2-slug>",
      "role": "<assigned-role-2>",
      "provider": "<gemini|codex|claude>",
      "model": "<explicit-model-id-or-null>",
      "effort": "<effort-or-null>",
      "r1_timeout": 900,
      "timeout": 900,
      "mandate": "<specific lens/mandate for role 2>"
    }
  ]
}
```

Live tracing:
- Launch the bundled standalone Trace UI right from this skill (`python3 SCRIPTS/ui.py` — serves on `http://127.0.0.1:8766/` with zero external dependencies, showing the Agent × Round Debate Matrix, live tool timeline, token/cost breakdown, note inbox, and Stop controls).
- If a compatible local Council Hub (e.g., `http://127.0.0.1:8765/#personal/council`) is already running, it tracks the same `~/.council` sessions automatically; alternatively use `council`'s `watch.py` (`python3 <council_scripts>/watch.py --room <short-slug>`).

## Step 3 — Run `roundtable.py`

Run in the background (multi-CLI debates can take 1–5+ minutes; replace `SCRIPTS` with the resolved `scripts/` folder beside this `SKILL.md`):

```bash
python3 SCRIPTS/roundtable.py --spec - <<'EOF'
{ ...spec JSON... }
EOF
```

Useful flags:
- `--check`: ping `gemini`, `codex`, and `claude` (standalone read-only; reports `available_providers`)
- `--max-rounds <1..8>`: override round cap (default `4`)
- `--timeout <seconds>`: override default per-seat timeout (default `600`; overridden by per-seat `timeout`/`r1_timeout`)
- `--ask-script <path>`: override `council/scripts/ask.py` location
- `--out-dir <path>`: override session directory (must be non-existent or empty; created `0o700`)

How stopping works:
- **Round 1 is blind** (parallel; no peer answers visible).
- **Rounds 2..N are cross-examination** (peer text is fenced as untrusted data and anonymized by role/seat ID—hiding underlying providers and models from other agents to prevent model-identity bias—while `transcript.md` and `result.json` retain full provider/model attribution; seats must end with exact `PROPOSAL: <non-empty>` + `STATUS: CONVERGED | OPEN | NEED_USER`).
- Outcomes:
  - `converged`: all **active** seats succeeded and emitted strict `CONVERGED` (with non-empty `PROPOSAL`) on Round ≥ 2. Check `degraded` / `dropped_seats`!
  - `need_user`: a seat flagged a product/scope/priority decision (`Round 1 NEED_USER` is deferred one round unless `max_rounds == 1`).
  - `paused_user_notes`: `ask.py` drained notes from the room inbox — surface them to the user/host before dispatching another round.
  - `cap_reached`: max rounds hit without full convergence.
  - `error`: fewer than 2 active seats remain, 0 seats succeeded, or an uncertain process-kill occurred.
- **2-strike drop:** if a seat fails 2 consecutive rounds, it is dropped (`degraded: true`, recorded in `dropped_seats`) so healthy seats aren't stuck in a retry loop.

## Step 4 — Verify claims, compare proposals, and synthesize

Read the `result.json` and `transcript.md` paths printed by `roundtable.py` (checkpointed after every round).

1. **Mandatory proposal-conflict check:** Even when `outcome` is `converged`, compare every active seat's final `PROPOSAL` line side by side. If two proposals conflict on a material design/policy choice, **downgrade the disagreement to unresolved** and present both positions to the user rather than reporting false unanimity.
2. **Verify checkable claims** (`file:line`, flags, API signatures) against the real files before stating them as fact.
3. **Present concisely:**
   - **Outcome & panel:** outcome, rounds completed, actual models reported per seat, `usage` if reported, same-family disclosures, and any `degraded` / `dropped_seats` or `user_notes`.
   - **Agreed solution** — or a side-by-side table of open disagreements / user decisions when not converged (or downgraded in check #1).
   - **What changed during debate:** key objections raised and concessions made across roles.
   - **Verification & remaining risks:** which claims held against real files vs what remains unverified.
   - **Link to `transcript.md`** (and offer `python3 SCRIPTS/ui.py` to view the Trace UI in browser).
   - If `degraded` is `true`, highlight prominently **which seat(s) were dropped and why** at the top of the summary — never present a degraded convergence as unanimous across the full requested panel.

## Rules

- Always read-only during debate; never pass write flags or edit repo files while seats are reading.
- Never hardcode or silently assume fixed models or fixed role-to-provider mappings. Always ask **provider counts → models per seat → roles & permutation (last)** in Step 1 unless already specified by the user.
- Never fake consensus when `outcome` is `cap_reached`, `need_user`, `paused_user_notes`, `error`, or when final `PROPOSAL`s conflict.
- Never echo or log API keys or tokens from `~/.claude/settings.json`.
