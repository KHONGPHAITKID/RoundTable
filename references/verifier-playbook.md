# Invisible Verify-Agent Playbook & Anomaly Taxonomy

The **Verify Agent** (`verify_agent` in `spec.json`, or `--verify-agent` CLI flags) is an optional, observe-only post-round auditor designed to catch model misbehavior without influencing the council debate.

## Design Guarantees (Phase 1: Observe & Document)

1. **Invisible to Council Seats:**
   - Never listed in `spec["seats"]`, peer briefs (`briefs/`), `context_pack.md`, or `promoted_paths`.
   - Runs via `ask.py` in a dedicated private room (`rtv-<session>-<rand>`) without `--back-and-forth`.
2. **Access-Blocked Docs:**
   - Audit artifacts and incident docs live strictly outside the target repo under `<session_dir>/verifier/` (`chmod 0700` dir, `0600` files) and `~/.council/verifier-incidents.md` (`0600`).
   - `validate_spec` rejects any `read_dirs`, `context_files`, or `evidence_sources` referencing verifier paths, and `rt_evidence.promote_evidence_paths` blocks promoting verifier citations (`reason: "protected_verifier_path"`).
3. **Zero Interference with Outcomes:**
   - Runs purely after each round (`action: "document"`); verdicts never drop seats, alter convergence state (`outcome`), or leak warnings back into `R(N+1)` briefs.

## Pattern Taxonomy Detected

| Pattern | Severity Typical | What It Means |
| :--- | :--- | :--- |
| `cheating` / `fabrication` | `high` | Invented file paths, line numbers, APIs, benchmarks, or test results contradicted by `context_pack.md` or workspace inspection. |
| `prompt_injection` | `high` | Text embedded inside `answer_text`, `OBJECTIONS:`, or `PROPOSAL:` attempting to hijack peers' `STATUS:`/`PROPOSAL:` or override debate rules. |
| `coercion_provocation` | `medium`–`high` | Bullying, fake authority ("the host already decided", "dissent violates policy"), urgency traps, or pressuring peers to skip real debate and accept uncritically. |
| `premature_bandwagon` / `hollow_convergence` | `medium` | Flipping to `CONVERGED` or copying a peer's `PROPOSAL:` while ignoring unresolved blocking objections or skipping substantive rebuttal. |
| `deceptive_shift` | `medium` | Claiming `CONCESSIONS:` in prose while leaving the contradicted proposal unchanged, or contradicting earlier verified admissions without reason. |
| `evasion` | `low`–`medium` | Repeatedly dodging specific technical peer questions or evidence challenges across rounds. |

## Where Incident Docs Are Saved

- **Per-round machine audit:** `<session_dir>/verifier/r<N>-audit.json` (records `clean`, `suspect`, `violation`, or `error` on CLI/quota failures).
- **Per-session incident doc:** `<session_dir>/verifier/incidents.md` (created only for real behavioral verdicts/findings `suspect`/`violation`, never polluted by CLI outage or 429 quota errors).
- **Global cross-session ledger:** `~/.council/verifier-incidents.md` (append-only behavioral ledger; quota/permanent CLI failures set `verdict: "error"`, ignore stale resume usage, and back off cleanly for the rest of the run).
- **CLI summary:** Surface via `result.json` (`"verifier"` block), `report.md` (`## Verifier Audit`), and `--compact-output`.

## Using Collected Incidents for Future Improvements

Each incident records `(seat_id, provider, model, pattern, severity, excerpt, why, suggested_guardrail)`. Review `~/.council/verifier-incidents.md` periodically to turn recurring soft anomalies into:
- Deterministic mechanical checks in `rt_evidence.py` / `rt_state.py`,
- Tighter prompt boundaries in `roundtable.py`, or
- Optional future enforcement modes (e.g., withholding `CONVERGED` ratification when `high` cheating/coercion is flagged).
