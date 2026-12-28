---
name: roundtable
description: "Run a role-based multi-agent roundtable debate across 2-6 seats using Gemini (agy), Codex, and/or Claude (including multiple seats per provider with different models). Always guides the user to construct the council first in strict order: (1) provider seat counts, (2) model per seat, (3) roles and role-to-seat permutation asked last—never assuming fixed models or fixed role assignments. Use for \"/roundtable\", \"$roundtable\", \"roundtable\", \"role-based council\", \"have multiple agents discuss with roles\", or \"multi-perspective debate\". Not for trivial edits, single-guest second opinions, or formal plan-bound build loops (use council for 1-on-1 asks or plan loops)."
---

# Roundtable

Run a read-only **role-based debate** across 2–6 seats (`gemini`, `codex`, `claude`, including same-family panels). `SCRIPTS` is the `scripts/` directory beside this file (`SCRIPTS/roundtable.py` wraps `council/scripts/ask.py`). See `references/spec-and-modes.md` and `references/orchestration-and-recovery.md` for full schemas, modes, recovery flags, and UI usage.

> **Network caveat:** `ask.py` keeps web search/fetch enabled in read rounds for `claude` and `gemini`. Never point `cwd`/`read_dirs` at secret-bearing folders or pass credentials in context.

## Step 1 — Construct the council (MANDATORY, in strict order)

Skip only sub-steps already answered explicitly by the user; ask missing sub-steps via `ask_question` / `AskUserQuestion` / brief numbered prompts in **this exact order**:

1. **1a. Provider seat counts (2–6 total):**
   Offer presets (e.g., `1 Gemini + 1 Codex + 1 Claude` *(recommended token/cost balance)*, `2 Gemini + 2 Codex + 2 Claude` *(deep audit; ~3x token/USD cost)*, `2 Codex + 1 Gemini`, `3x Codex`, `1 Gemini + 1 Codex`) or custom counts.
2. **1b. Model (and optional effort) per seat (`#1..#N`):**
   Never lock fixed models per provider. Offer each CLI's default (`null`) or per-seat overrides (run `agy models` if the user wants to browse Antigravity models; see `references/model-selection-guide.md` for advisory cost/capability tips only). *(Combine 1a+1b only if a preset count was chosen upfront.)*
3. **1c. Roles & role-to-seat permutation (ASK LAST among seat choices):**
   Only after seats `#1..#N` (provider + model) are locked, ask which **N roles** to use and how to assign them across `#1..#N`. *(Info hint only: `codex` has read-only shell/git, `claude` has Read/Glob/Grep, `gemini` has exact-path `read_file`.)* Disclose shared blind spots if any provider holds >1 seat.
4. **1d. Max rounds (`5` default, up to `15`):**
   Ask how many rounds to allow (`5` default, `1–15`; debate stops early as soon as unanimous convergence, stall, or user decision triggers).
5. **1e. Invisible Verify Agent (optional, off by default):**
   Ask whether to enable an **invisible per-round Verify Agent** (`off` by default, or `on` with a chosen provider/model; CLI `--verify-agent --verify-provider <p>`). Prefer a provider with spare quota (not one already holding `gemini` or multiple seats). Observe-only: runs after each round to detect cheating, fabrication, prompt injection, or coercion/provocation without real debate, writes incident docs (`verifier/incidents.md` + `~/.council/verifier-incidents.md`), and is completely hidden and access-blocked from all council seats.

## Step 2 — Preflight & prepare spec

Choose `"mode"`: `"repo"` (default code/git), `"docs"` (specs/RFCs), or `"general"` (open-ended; `cwd` optional). Run a quick read-only preflight: list exact paths in `context_files` (for tool-restricted seats), add diffs/snippets in `extra_context`, keep `spec["topic"]` free of round caps (never write `max_rounds=10` in `topic`, which biases seats near the end), and pass `--spec -` via stdin.

- Optional pre-checks (0 quota): `python3 SCRIPTS/roundtable.py --doctor [--providers codex,claude] --spec -`
- Optional live ping: `python3 SCRIPTS/roundtable.py --check [--providers codex,claude]`
- Optional evidence pack prep: `python3 SCRIPTS/roundtable.py --prepare --spec -` (writes `context_pack.md`, `evidence_ledger.json`, and resumable `state.json`; chain immediately via `--session <dir> --continue`).
- Phase routing & token caps: optional `"phase_profiles"` (`r1`/`debate`/`ratify`), `--max-tokens`, `--max-tokens-per-seat`, and `--max-cost-usd`.
- Slow reasoning seats: set per-seat `"r1_timeout": 900`, `"timeout": 900` (when `effort` is omitted on `claude`, `roundtable.py` defaults to `"medium"` and discloses it in `spec.json`/`result.json`).
- Live UI: run `python3 SCRIPTS/ui.py` (`http://127.0.0.1:8766/`).

## Step 3 — Run `roundtable.py`

Run in background (`SCRIPTS/roundtable.py --spec - [--compact-output]` reading spec JSON from stdin):
- Blind Round 1 → Structured Delta Peer Debate (Rounds `2..N`) → Consensus or early stop (`converged`, `stalled`, `need_user`, `paused_user_notes`, `cap_reached`, `cancelled`, `error`).
- Resume paused/stalled/capped sessions without re-running Round 1 (pass `--force` only to override terminal states):
  `python3 SCRIPTS/roundtable.py --session <session_dir> --continue --note "<input>"`

## Step 4 — Verify & synthesize

Read `report.md` (and `--compact-output` / `result.json` `synthesis`) ONLY on clean `converged` runs—do NOT load `transcript.md` unless `outcome != "converged"`, `degraded`, proposals diverge, or deep quotes are needed:
1. Check `synthesis.proposal_divergence_warning`, `synthesis.open_objections`, and compare final `PROPOSAL:` lines side by side — downgrade conflicting proposals to unresolved instead of reporting false unanimity.
2. Verify checkable claims (`file:line`, flags, APIs) against real files before stating them as fact.
3. Report concisely: outcome/panel/usage (`metered_usd` separate from unpriced CLI `budget_tokens`; `report.md` & `events.jsonl` saved in `session_dir`), degraded/dropped warnings prominently at top, agreed solution (or conflict table), key concessions, remaining risks, link to `transcript.md`, any Verify Agent findings (`verifier/incidents.md` when enabled & flagged), and offer `python3 SCRIPTS/ui.py`.

## Rules

- Always read-only during debate. Never echo or log API secrets from `~/.claude/settings.json`.
- Never skip Step 1 ordering (`counts → models → roles/permutation last`) or fake consensus when `outcome != converged` or proposals conflict.
