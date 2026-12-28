# Install Roundtable (Codex / Claude Code / Antigravity)

`roundtable` runs role-based multi-agent debates across 2–6 seats (`codex`, `claude`, and/or `gemini`), including same-family Codex-only panels (`2–6x codex`).

## Requirements

- **Python 3.10+**
- At least one supported CLI installed and configured (`codex`, `claude`, and/or `agy`).
  - **Codex-only works:** If you only have `codex` installed, `roundtable` supports `2–6` Codex seats with different roles, models, and reasoning efforts (`xhigh`, `high`, `medium`).
- **`council` skill installed** (provides `scripts/ask.py` and standalone `scripts/watch.py`).

## Install for Codex (and Antigravity)

Put **both** `roundtable/` and `council/` inside `~/.agents/skills/` (on Windows, `%USERPROFILE%\.agents\skills\`):

```text
~/.agents/skills/
  council/
    scripts/ask.py
    ...
  roundtable/
    SKILL.md
    INSTALL.md
    scripts/roundtable.py
    tests/test_roundtable.py
```

For Claude Code, also symlink or copy both folders into `~/.claude/skills/`.

## Windows PowerShell

From the Roundtable checkout, verify the installed Council dependency and run the offline test suite.

```powershell
python -B scripts/roundtable.py --doctor
python -B -m unittest discover -s tests -q
```

If Council lives outside the standard skill locations, set `COUNCIL_ASK_SCRIPT` to its `scripts/ask.py` path. Stopping a process tree requires access to `taskkill.exe` and permission to terminate the session's child processes. Session folders inherit the access permissions of their parent directory.

## Verify setup

```bash
python3 ~/.agents/skills/roundtable/scripts/roundtable.py --check
```

- Any CLI marked `"ok": true` in `providers` (listed in `available_providers`) is ready to use as a seat.
- Start a new Codex / Claude / Antigravity session and try:
  - Codex: `$roundtable` or *"use roundtable to debate..."*
  - Antigravity / Claude Code: `/roundtable ...`

## Live Trace UI (Included)

`roundtable` bundles a standalone web UI (`scripts/ui.py` + `scripts/ui_assets/`) with zero external dependencies — showing the Agent × Round Debate Matrix, live tool timeline, token/cost metrics, full brief/answer reader, user note inbox, and Stop controls for both `/roundtable` and `/council` sessions:

```bash
python3 ~/.agents/skills/roundtable/scripts/ui.py
```

- Opens on `http://127.0.0.1:8766/` automatically (pass `--no-open` or `--port <N>` to customize).
- Alternatively, for `council`'s room timeline viewer, add `"room": "my-debate"` to your spec and run:

```bash
python3 ~/.agents/skills/council/scripts/watch.py --room my-debate
```
