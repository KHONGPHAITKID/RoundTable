# Roundtable Spec, Modes & Presets

Pass JSON via `--spec -` (stdin recommended so specs never touch `/tmp`).

## Task Modes (`mode`)

- `"repo"` *(default)*: Code/architecture reviews in a git repository (`cwd` required; citations use `file:line` or verified tool output).
- `"docs"`: Specification, RFC, policy, or document audits (`cwd` optional if `context_files` / `read_dirs` or `extra_context` are supplied; citations use section/heading names).
- `"general"`: Open-ended product, strategy, debugging, or non-code decisions (`cwd` optional; creates an isolated session context directory automatically).

## Full Spec Schema

```json
{
  "topic": "Short title",
  "problem": "Concrete question, constraints, and decision criteria",
  "mode": "repo",
  "cwd": "/abs/path/to/repo",
  "read_dirs": [],
  "context_files": ["/abs/path/to/file.py"],
  "extra_context": "Optional git SHA, diffs, logs, or pasted text",
  "host": "gemini",
  "max_rounds": 5,
  "timeout": 600,
  "max_cost_usd": null,
  "max_tokens": null,
  "max_tokens_per_seat": null,
  "adaptive_dispatch": true,
  "allow_url_fetch": false,
  "verify_agent": {
    "enabled": false,
    "provider": "codex",
    "model": null,
    "effort": null,
    "timeout": 180,
    "action": "document"
  },
  "phase_profiles": {
    "r1": {"effort": "high"},
    "debate": {"effort": "medium"},
    "ratify": {"effort": "low"}
  },
  "evidence_sources": [
    {"type": "file_slice", "path": "src/app.py", "start_line": 1, "end_line": 120},
    {"type": "symbol_outline", "path": "src/app.py"},
    {"type": "git_diff", "ref": "HEAD~1..HEAD"}
  ],
  "seats": [
    {
      "id": "seat-1-slug",
      "role": "Assigned Role",
      "provider": "gemini",
      "model": null,
      "effort": null,
      "r1_timeout": 900,
      "timeout": 900,
      "mandate": "Specific perspective to enforce"
    }
  ]
}
```

## Presets & Doctor CLI

- `max_rounds`: integer `1..15` (default `5`; debates stop early once unanimous convergence is reached).

- List presets & suggested role templates:
  `python3 SCRIPTS/roundtable.py --presets`
- Check binaries, `ask.py` path, and spec paths (zero model quota used):
  `python3 SCRIPTS/roundtable.py --doctor --spec - <<'EOF' ... EOF`
- Ping providers live (`--check` uses tiny test quota; filter with `--providers` if needed):
  `python3 SCRIPTS/roundtable.py --check [--providers codex,claude]`
- Materialize validated evidence pack, `evidence_ledger.json`, and resumable `state.json` (chain directly via `--session <dir> --continue`):
  `python3 SCRIPTS/roundtable.py --prepare --spec - <<'EOF' ... EOF`

## Optional Invisible Verify Agent (`verify_agent`)

Set `"verify_agent": true` or pass `--verify-agent` (plus optional `--verify-provider`, `--verify-model`, `--verify-effort`) to enable silent post-round behavioral auditing:
- Purely observe-and-document (`action: "document"`): writes `<session_dir>/verifier/r<N>-audit.json`, `<session_dir>/verifier/incidents.md`, and appends flagged anomalies to `~/.council/verifier-incidents.md` (override/disable global log via `"incident_log": false` in tests).
- Never exposed to council seats (`spec.seats`, `briefs/`, `context/`, and `promoted_paths` exclude it; `validate_spec` and `rt_evidence.py` block seat access to verifier paths). See `references/verifier-playbook.md`.

## Claude Auth Forwarding

For `claude` seats, `roundtable.py` reads allowlisted API vars (`ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_MODEL`, `API_TIMEOUT_MS`) from `~/.claude/settings.json` into the `claude` child env only—never logging or storing secrets. When `effort` is omitted on `claude`, `roundtable.py` defaults to `"medium"` (disclosed in `spec.json` and `result.json`) unless explicitly set.
