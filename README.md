# Roundtable

A role-based multi-agent peer-debate skill for **OpenAI Codex**, **Google Antigravity (`agy`)**, and **Claude Code**, bundled with a standalone zero-dependency web **Trace UI**.

Run blind Round 1 analysis + multi-round anonymized cross-examination across **2–6 seats** (mixed providers or same-family panels such as `3x Codex`) until active seats reach shared consensus (`STATUS: CONVERGED`), surface a product decision (`STATUS: NEED_USER`), or hit the round cap.

---

## Features

- **Flexible 2–6 seat panel builder:** Never hardcodes models or role-to-provider mappings. Guides the host to confirm:
  1. Provider seat counts (`codex`, `claude`, `gemini`, or single-provider panels like `2–6x codex`)
  2. Model & reasoning effort per seat (`xhigh`, `high`, `medium`, etc.)
  3. Roles & exact role-to-seat permutation last
- **Blind Round 1 + anonymized peer debate:** Round 1 runs in parallel without peer visibility; Rounds `2..N` mask provider and model names behind role labels + seat IDs (`<<<PEER_RESPONSE ...>>>`) to reduce model-identity bias.
- **Per-seat timeouts & resilience:** Supports per-seat `r1_timeout` and `timeout`, clean timeout diagnostics, strict 2-line trailer parsing (`PROPOSAL:` + `STATUS:`), 2-strike dead-seat dropping, and atomic round checkpointing (`result.json`, `transcript.md`).
- **Claude API env forwarding without `/login`:** Safely forwards allowlisted env keys from `~/.claude/settings.json` (`env`) to Claude subprocesses only — never printing or persisting secrets.
- **Bundled Trace UI (`scripts/ui.py`):** Localhost-only (`127.0.0.1`) Python stdlib web viewer with Agent × Round Debate Matrix, live tool timeline (including live Claude Code JSONL transcripts), token & cost metrics, full brief/answer reader, note inbox, and `SIGTERM` stop button.

---

## Requirements

- **Python 3.10+** (stdlib only — no `pip install` needed)
- **Companion [`chaseai-yt/council`](https://github.com/chaseai-yt/council)** skill providing `council/scripts/ask.py` (supports read-only sandboxing, hook/MCP isolation, and session resume)
- At least one supported agent CLI signed in / configured:
  - [`codex`](https://github.com/openai/codex) (OpenAI Codex CLI — supports Codex-only multi-seat panels too)
  - `agy` (Google Antigravity CLI)
  - `claude` (Claude Code CLI — via login or `~/.claude/settings.json` `env`)

---

## Installation (Codex, Antigravity & Claude Code)

Clone into `~/.agents/skills/roundtable` and run `./install.sh`:

```bash
git clone https://github.com/KHONGPHAITKID/RoundTable.git ~/.agents/skills/roundtable
cd ~/.agents/skills/roundtable
./install.sh --with-council
```

Or target specific tools:

```bash
./install.sh --codex                 # ~/.agents/skills/roundtable
./install.sh --antigravity           # ~/.gemini/config/skills/roundtable
./install.sh --claude                # ~/.claude/skills/roundtable
./install.sh --project /path/to/repo # workspace-local .agents/skills/roundtable
```

Verify provider connectivity:

```bash
python3 ~/.agents/skills/roundtable/scripts/roundtable.py --check
```

---

## Using the Skill

Start a new session in your tool and invoke:

- **OpenAI Codex:** `$roundtable <topic or problem>`
- **Google Antigravity:** `/roundtable <topic or problem>`
- **Claude Code:** `/roundtable <topic or problem>`

You can also run `roundtable.py` directly from CLI:

```bash
python3 ~/.agents/skills/roundtable/scripts/roundtable.py --spec spec.json
# or via stdin so specs never touch disk in /tmp:
python3 ~/.agents/skills/roundtable/scripts/roundtable.py --spec - < spec.json
```

---

## Live Trace UI

Open the built-in viewer (reads `~/.council/roundtables` and `~/.council/rooms`):

```bash
python3 ~/.agents/skills/roundtable/scripts/ui.py
```

Options:
- `--port <N>` (default `8766`, auto-picks free port if busy)
- `--no-open` (print URL without launching a browser)
- `--home <path>` (override `~/.council`)

---

## Running Tests

Offline regression suite (zero API quota used):

```bash
python3 -m unittest discover -s tests -v
```

---

## Repository Layout

```text
roundtable/
├── SKILL.md                  # Agent instructions & Step 1 panel construction rules
├── INSTALL.md                # Quick multi-CLI setup guide
├── README.md                 # Overview, installation, usage & architecture
├── install.sh                # Installer/symlinker for Codex, Antigravity & Claude Code
├── LICENSE                   # MIT License
├── scripts/
│   ├── roundtable.py         # Multi-round debate orchestrator wrapping council's ask.py
│   ├── ui.py                 # Standalone Trace UI server (127.0.0.1 stdlib HTTP + JSON API)
│   └── ui_assets/            # Frontend HTML/CSS/JS assets for Trace UI
└── tests/
    ├── test_roundtable.py    # 13 offline unit tests for roundtable.py
    └── test_ui.py            # 2 offline HTTP & token/cost math tests for ui.py
```

---

## Credits

Wraps `ask.py` from [`chaseai-yt/council`](https://github.com/chaseai-yt/council) for cross-CLI sandboxing and session management.
