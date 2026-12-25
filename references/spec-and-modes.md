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
  "max_rounds": 4,
  "timeout": 600,
  "max_cost_usd": null,
  "adaptive_dispatch": true,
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

- List presets & suggested role templates:
  `python3 SCRIPTS/roundtable.py --presets`
- Check binaries, `ask.py` path, and spec paths (zero model quota used):
  `python3 SCRIPTS/roundtable.py --doctor --spec - <<'EOF' ... EOF`
- Ping providers live (`--check` uses tiny test quota):
  `python3 SCRIPTS/roundtable.py --check`
- Materialize validated evidence pack only (`session_dir/context/context_pack.md`):
  `python3 SCRIPTS/roundtable.py --prepare --spec - <<'EOF' ... EOF`

## Claude Auth Forwarding

For `claude` seats, `roundtable.py` reads allowlisted API vars (`ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_MODEL`, `API_TIMEOUT_MS`) from `~/.claude/settings.json` into the `claude` child env only—never logging or storing secrets. When `effort` is omitted on `claude`, `roundtable.py` defaults to `"medium"` (disclosed in `spec.json` and `result.json`) unless explicitly set.
