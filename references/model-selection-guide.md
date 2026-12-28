# Model Selection Guide (Advisory Suggestions Only)

> **Non-binding reference:** Never lock or force these models automatically. Step 1b (`roundtable`) always lets the user pick any provider model (`null` CLI default or explicit override). Use this guide only as a cost-vs-capability suggestion when users ask which model fits a task.

## 1. Model Tiers & Cost Reference (`per 1M tokens`)

| Model | CLI | Input / Cache / Output | Context (CLI / API) | Best Used For (Suggestion) | Notes / Caveats |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`gpt-6.3-astra`** | `codex` | `$8.00 / $0.40 / $40.00` *(2x `>272k`)* | `272K` / `1.05M` | **High-stakes Skeptic, concurrency/race audits, tricky SQL/PromQL migrations, exploitability reviews** | Reserve for high-blast-radius tasks; avoid past `272K` ctx where rates double (`$16/$60`) |
| **`gpt-6.2-sol`** / `6.1-sol` | `codex` | `$2.00 / $0.10 / $10.00` | `500K` / `1.05M` | **Everyday coding & standard debates** (`4×` cheaper than Astra, larger `500K` CLI ctx) | Default value pick for Codex seats & Verify Agent |
| **`gpt-6-luna`** | `codex` | `$0.10 / — / $0.50` | `272K` / `1.1M` | Ultra-cheap formatting, quick `ratify` checks, low-cost Verify Agent | Not for complex architecture or adversarial bug hunting |
| **`gemini-4-neon`** | `agy` | `$3.00 / $0.15 / $15.00` | `1M` | **Default strong Gemini Architect/Analyst** (`~59–61` index w/ `xhigh`, faster & `25%` cheaper than Carbon) | Watch `agy` 429 quota when 2+ seats use `gemini` |
| **`gemini-4-carbon`** | `agy` | `$4.00 / $0.20 / $20.00` | `1M` | Deliberate long-horizon multi-file horizon audits when raw breadth matters | Slow + heavy R1 `read_file` burn; prefer `neon` unless needed |
| **`gemini-helium` / `4-hydrogen`** | `agy` | `$1.50 / $0.075 / $7.50` | `1M` | Fast parallel subagents, docs/RFC synthesis, lightweight seats (`2×` throughput) | Shallower critique on tricky distributed systems |
| **`glm-5.4`** (`opus` proxy) | `claude` | `$1.40 / $0.26 / $4.40` | `1M` | **Marathon causal chains, security/Helm ops, subtle contradiction catching** | Set `effort: medium` to prevent `900s` R1 timeouts; CLI display bills as Opus |
| **`GLM-5.3-Flash`** (`sonnet` proxy) | `claude` | `$0.15 / ~$0.03 / $0.50` | `1M` | High-speed multimodal triage / lightweight Claude seat (`10×` cheaper than `glm-5.4`) | Lower deep-reasoning ceiling than `glm-5.4` |
| **`claude-opus-5-5` / `sonnet-5-5`** | `agy` | `$4/$20` · `$2/$10` | `1M` | Native Anthropic reasoning diversity | Shares `agy` quota pool |

## 2. Suggested Task-to-Panel Recipes (Optional)

- **Balanced Everyday Roundtable (3 seats):** `gemini-4-neon` (`medium`, Architect) + `gpt-6.2-sol` (`high`, Skeptic) + `claude` (`glm-5.4`, `medium`, Ops/Security).
- **High-Risk Production / Migration Audit (3–4 seats):** Upgrade Skeptic to **`gpt-6.3-astra` (`high`)** while keeping Architect on `gemini-4-neon` and Ops on `glm-5.4` (`medium`).
- **Large Repo (`>272K` context):** Prefer `gemini-4-neon` (`1M`) + `gpt-6.2-sol` (`500K`) + `glm-5.4` (`1M`) to stay clear of `gpt-6.3-astra`'s `272K` long-context price doubling.
- **Invisible Verify Agent (`1e`):** Suggest `codex` with `gpt-6.2-sol` or `gpt-6-luna` — keeps independent quota from `agy` panels and tiny per-round cost.
- **Phase Effort Hint:** Use `"phase_profiles": {"r1": {"effort": "high"}, "debate": {"effort": "medium"}, "ratify": {"effort": "low"}}` on heavy seats instead of keeping `high`/`xhigh` through ratification.
