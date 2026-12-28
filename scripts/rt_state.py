#!/usr/bin/env python3
"""Phase routing, process-tree reaping, normalized accounting, and convergence state machine."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time


MAX_PEER_DELTA_CHARS = 1800
MAX_RATIONALE_EXCERPT_CHARS = 700
UNCERTAIN_KILL_MARKER = "NOT be confirmed killed"

_PROPOSAL_STOPWORDS = {"use", "with", "and", "the", "for", "that", "this", "from", "into"}


def _extract_phase_entry(profiles: dict, provider: str, phase: str) -> dict | None:
    """Resolve provider-gated or generic phase entry cleanly."""
    if not isinstance(profiles, dict):
        return None
    # Provider-keyed form: {"codex": {"r1": {...}}}
    prov_sub = profiles.get(provider)
    if isinstance(prov_sub, dict):
        cand = prov_sub.get(phase) or (prov_sub.get("followup") if phase in ("debate", "ratify") else None)
        if isinstance(cand, dict):
            return cand
    # Phase-keyed form: {"r1": {"providers": ["codex"], "model": ..., "effort": ...}}
    cand = profiles.get(phase) or (profiles.get("followup") if phase in ("debate", "ratify") else None)
    if isinstance(cand, dict):
        allowed_provs = cand.get("providers")
        if allowed_provs is None or provider in allowed_provs:
            return cand
    return None


def resolve_seat_execution_profile(spec: dict, seat: dict, phase: str) -> tuple[str | None, str | None, str]:
    """Field-merge (model, effort) across seat defaults -> spec phase -> seat phase (provider-gated)."""
    provider = str(seat.get("provider") or "gemini").lower()
    model: str | None = seat.get("model") or None
    effort: str | None = seat.get("effort") or None
    sources: list[str] = ["seat"]

    for scope_name, profiles in (("spec_phase", spec.get("phase_profiles")), ("seat_phase", seat.get("phase_profiles"))):
        prof = _extract_phase_entry(profiles, provider, phase) if isinstance(profiles, dict) else None
        if isinstance(prof, dict):
            if "model" in prof and prof["model"] is not None:
                model = prof["model"] or None
            if "effort" in prof and prof["effort"] is not None:
                effort = prof["effort"] or None
            sources.append(f"{scope_name}:{phase}")

    return (model, effort, "+".join(sources))


def _pgid_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def process_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) terminates a process on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x00000102  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def terminate_windows_process_tree(pid: int) -> bool:
    """Use Windows' process-tree termination and report whether it succeeded."""
    taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
    try:
        result = subprocess.run(
            [str(taskkill), "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def kill_process_tree(proc: subprocess.Popen, grace_seconds: float = 2.0) -> bool:
    """Terminate the process tree. Return True only when cleanup is confirmed."""
    if os.name == "nt":
        # An exited parent cannot identify any remaining descendants.
        if proc.poll() is not None:
            return False
        tree_stopped = terminate_windows_process_tree(proc.pid)
        try:
            if not tree_stopped:
                proc.kill()
            proc.wait(timeout=3.0)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return tree_stopped

    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None

    if proc.poll() is not None and (pgid is None or not _pgid_alive(pgid)):
        return True

    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass

    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        child_dead = proc.poll() is not None
        group_dead = pgid is None or not _pgid_alive(pgid)
        if child_dead and group_dead:
            return True
        time.sleep(0.05)

    try:
        if pgid is not None:
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass

    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        return False

    if pgid is not None:
        end_wait = time.monotonic() + 1.0
        while time.monotonic() < end_wait:
            if not _pgid_alive(pgid):
                return proc.poll() is not None
            time.sleep(0.05)
        return not _pgid_alive(pgid) and proc.poll() is not None

    return proc.poll() is not None


def _strip_trailer_md(line: str) -> str:
    s = line.strip()
    s = re.sub(r"^[-*•]\s+", "", s)
    s = s.strip("*` ")
    return s.strip()


_NONE_ITEM_RE = re.compile(
    r"^(?:none|n/a|-|no\s+(?:open\s+)?(?:blocking\s+)?objections?)\.?\s*$"
    r"|^none\s*(?:\(\s*blocking\s*\)|blocking)\.?\s*$",
    re.IGNORECASE,
)
_LEADING_NONE_NONBLOCK_RE = re.compile(
    r"^none(?:\s+(?:\(\s*blocking\s*\)|blocking))?(?:\s*[.,:;—-]+\s+|\s+)(.+)$",
    re.IGNORECASE,
)


def _is_empty_section_item(raw_item: str) -> bool:
    s = raw_item.strip().strip("*` ")
    return not s or bool(_NONE_ITEM_RE.match(s))


def _make_objection_record(raw_item: str) -> dict:
    low = raw_item.lower().strip()
    m_none = _LEADING_NONE_NONBLOCK_RE.match(low)
    none_with_nonblocking = bool(m_none and "non-blocking" in m_none.group(1))
    non_blocking = (
        "[non-blocking]" in low
        or low.startswith("non-blocking:")
        or "(non-blocking)" in low
        or none_with_nonblocking
    )
    oid = "OBJ-" + hashlib.sha256(re.sub(r"\s+", " ", low).encode("utf-8")).hexdigest()[:8]
    return {"id": oid, "text": raw_item.strip(), "blocking": not non_blocking}


_COLON_SECTION_RE = re.compile(
    r"^(?:\*\*|__)?(OBJECTIONS?|CONCESSIONS?|EVIDENCE)(?:\*\*|__)?\s*:\s*(.*)$",
    re.IGNORECASE,
)
_BARE_SECTION_RE = re.compile(
    r"^(?:\*\*|__)?(OBJECTIONS?|CONCESSIONS?|EVIDENCE)(?:\*\*|__)?\s*$",
    re.IGNORECASE,
)
_SECTION_LABEL_MAP = {
    "OBJECTION": "objections",
    "OBJECTIONS": "objections",
    "CONCESSION": "concessions",
    "CONCESSIONS": "concessions",
    "EVIDENCE": "evidence",
}


def parse_structured_sections(text: str) -> dict:
    """Extract OBJECTIONS (multi-line safe), CONCESSIONS, EVIDENCE, and rationale prose."""
    sections: dict = {"objections": [], "concessions": [], "evidence": [], "objection_records": []}
    current: str | None = None
    pending_blank = False
    prose_lines: list[str] = []

    for raw_ln in (text or "").splitlines():
        stripped = raw_ln.strip()
        if not stripped:
            pending_blank = True
            if current is None and prose_lines and prose_lines[-1] != "":
                prose_lines.append("")
            continue
        hdr_cand = re.sub(r"^(?:[-*•]+\s+|#{1,6}\s+)", "", stripped).strip()
        hdr_cand = re.sub(r"^(?:\*\*|__)(.+?)(?:\*\*|__)$", r"\1", hdr_cand).strip()
        if re.match(r"^(PROPOSAL|STATUS|VERDICT):", hdr_cand, re.IGNORECASE):
            current = None
            pending_blank = False
            continue

        matched_key = None
        rest = ""
        m_sec = _COLON_SECTION_RE.match(hdr_cand) or _BARE_SECTION_RE.match(hdr_cand)
        if m_sec:
            matched_key = _SECTION_LABEL_MAP.get(m_sec.group(1).upper())
            rest = m_sec.group(2).strip() if m_sec.lastindex and m_sec.lastindex >= 2 else ""

        if matched_key:
            current = matched_key
            pending_blank = False
            if not _is_empty_section_item(rest):
                sections[current].append(rest)
                if matched_key == "objections":
                    sections["objection_records"].append(_make_objection_record(rest))
            continue

        if current and (stripped.startswith(("-", "*", "•")) or re.match(r"^\d+\.\s+", stripped)):
            pending_blank = False
            item = re.sub(r"^(?:[-*•]|\d+\.)\s+", "", stripped).strip()
            if not _is_empty_section_item(item):
                sections[current].append(item)
                if current == "objections":
                    sections["objection_records"].append(_make_objection_record(item))
            continue

        if current and re.match(r"^#{1,6}\s+", stripped):
            current = None
            pending_blank = False
            prose_lines.append(stripped)
            continue

        if current and not pending_blank and not sections[current] and _is_empty_section_item(stripped):
            current = None
            continue

        # Wrapped continuation line belonging to the current structured list item
        if current and not pending_blank and sections[current]:
            sections[current][-1] = f"{sections[current][-1]} {stripped}"
            if current == "objections" and sections["objection_records"]:
                sections["objection_records"][-1] = _make_objection_record(sections[current][-1])
            continue

        if current and pending_blank and prose_lines and prose_lines[-1] != "":
            prose_lines.append("")
        current = None
        pending_blank = False
        prose_lines.append(stripped)

    while prose_lines and not prose_lines[-1]:
        prose_lines.pop()
    sections["rationale_prose"] = "\n".join(prose_lines).strip()
    return sections


def _clause_trim(text: str, limit: int) -> str:
    """Trim text cleanly without splitting [EV-xxxxxxxx] IDs or markdown code spans."""
    if len(text) <= limit:
        return text
    cut = text[: max(16, limit - 1)]
    # Avoid breaking inside an [EV-xxxxxxxx] or backtick token
    m_partial = re.search(r"\[EV-[0-9a-f]{0,7}$|`[^`]*$", cut, re.IGNORECASE)
    if m_partial and m_partial.start() > 16:
        cut = cut[: m_partial.start()].rstrip()
    else:
        last_space = cut.rfind(" ")
        if last_space > max(16, limit // 2):
            cut = cut[:last_space].rstrip()
    return cut.rstrip(" ,;:") + "…"


def format_peer_delta(
    role: str,
    status: str,
    proposal: str | None,
    answer_text: str,
    max_chars: int = MAX_PEER_DELTA_CHARS,
) -> str:
    """Citation-safe, objection-first peer delta preserving blocking objections, [EV-...] IDs, and deduplicated rationale."""
    sections = parse_structured_sections(answer_text)
    status_line = f"STATUS: {status}"
    budget = max(350, max_chars - len(status_line) - 2)

    # Extract & deduplicate all [EV-xxxxxxxx] IDs so citations never vanish when evidence bullets trim
    ev_ids = list(dict.fromkeys("EV-" + m.lower() for m in re.findall(r"\bEV-([0-9a-f]{8})\b", answer_text or "", re.IGNORECASE)))

    prop_block = ""
    if proposal:
        prop_cap = min(380, max(160, budget // 3))
        prop_txt = proposal if len(proposal) <= prop_cap else _clause_trim(proposal, prop_cap)
        prop_block = f"PROPOSAL: {prop_txt}"

    obj_block = ""
    if sections["objections"]:
        obj_cap = max(240, min(int(budget * 0.45), budget - len(prop_block) - 80))
        kept_objs: list[str] = []
        used_o = len("OBJECTIONS:\n")
        for idx_o, o in enumerate(sections["objections"]):
            line = f"- {_clause_trim(o, min(380, max(280, obj_cap - 16)))}"
            if kept_objs and used_o + len(line) + 1 > obj_cap - 36:
                rem_o = len(sections["objections"]) - idx_o
                kept_objs.append(f"- [+{rem_o} more objection(s) in full transcript]")
                break
            kept_objs.append(line)
            used_o += len(line) + 1
        obj_block = "OBJECTIONS:\n" + "\n".join(kept_objs)

    ev_block = ""
    if sections["evidence"] or ev_ids:
        ev_lines = [f"- {_clause_trim(e, 180)}" for e in sections["evidence"][:5]]
        if len(sections["evidence"]) > 5:
            ev_lines.append(f"- [+{len(sections['evidence']) - 5} more citation(s)]")
        if ev_ids:
            id_line = f"- Cited ledger IDs: {', '.join(f'[{eid}]' for eid in ev_ids[:12])}"
            if id_line not in ev_lines:
                ev_lines.append(id_line)
        ev_block = "EVIDENCE:\n" + "\n".join(ev_lines)

    conc_block = ""
    if sections["concessions"]:
        conc_block = "CONCESSIONS:\n" + "\n".join(f"- {_clause_trim(c, 160)}" for c in sections["concessions"][:4])

    # Only fall back to raw body prose when NO structured sections were provided
    has_structured = bool(sections["objections"] or sections["concessions"] or sections["evidence"])
    rationale = (sections.get("rationale_prose") or "").strip()
    if not rationale and not has_structured:
        body_lines = (answer_text or "").splitlines()
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        for _ in range(2):
            if body_lines and re.match(r"^(PROPOSAL|STATUS|VERDICT):", _strip_trailer_md(body_lines[-1]), re.IGNORECASE):
                body_lines.pop()
                while body_lines and not body_lines[-1].strip():
                    body_lines.pop()
        rationale = "\n".join(body_lines).strip()

    assembled: list[str] = []
    used = 0
    for must_block in (prop_block, obj_block, ev_block):
        if must_block and (used + len(must_block) + 2 <= budget or not assembled):
            trimmed = must_block if len(must_block) <= budget - used else _clause_trim(must_block, max(60, budget - used))
            assembled.append(trimmed)
            used += len(trimmed) + 2

    remaining = budget - used
    if rationale and remaining > 110:
        conc_reserve = min(len(conc_block) + 2, remaining // 3) if conc_block else 0
        rat_budget = max(80, min(MAX_RATIONALE_EXCERPT_CHARS, remaining - conc_reserve - 20))
        excerpt = rationale if len(rationale) <= rat_budget else _clause_trim(rationale, rat_budget)
        if excerpt:
            rat_block = f"RATIONALE:\n{excerpt}"
            if len(rat_block) <= remaining:
                assembled.append(rat_block)
                used += len(rat_block) + 2
                remaining = budget - used

    if conc_block and remaining >= 40 and len(conc_block) <= remaining:
        assembled.append(conc_block)

    out = "\n\n".join(assembled)
    if len(out) > budget:
        out = _clause_trim(out, max(60, budget))
    return f"{out}\n{status_line}" if out else status_line


def _extract_u64(obj: dict, keys: tuple[str, ...]) -> int:
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0, int(v))
    return 0


def normalize_usage(provider: str, usage: dict | None, cost_opt: float | None = None) -> dict:
    """Shared provider-aware usage normalizer across roundtable.py and ui.py.

    - Codex: input_tokens already includes cached_input_tokens -> budget_tokens = uncached_input + output, total = input + output
    - Claude: input_tokens is uncached -> budget_tokens = input + output, total = input + cache_read + cache_creation + output
    - Gemini: input_tokens is uncached -> budget_tokens = input + output, total = input + cache_read + output
    """
    out = {
        "input": 0,
        "uncached_input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_creation": 0,
        "budget_tokens": 0,
        "total": 0,
        "has_tokens": False,
        "cost_usd": float(cost_opt) if isinstance(cost_opt, (int, float)) and cost_opt >= 0 else None,
    }
    if not isinstance(usage, dict):
        return out

    out["has_tokens"] = True
    inp = _extract_u64(usage, ("input_tokens",))
    outp = _extract_u64(usage, ("output_tokens",))
    cread = _extract_u64(usage, ("cached_input_tokens", "cache_read_tokens", "cache_read_input_tokens"))
    ccreate = _extract_u64(usage, ("cache_creation_input_tokens",))
    prov = (provider or "gemini").lower()

    out["input"] = inp
    out["output"] = outp
    out["cache_read"] = cread
    out["cache_creation"] = ccreate

    if prov == "codex":
        uncached = max(0, inp - cread)
        out["uncached_input"] = uncached
        out["budget_tokens"] = uncached + outp
        out["total"] = inp + outp
    elif prov == "claude":
        out["uncached_input"] = inp
        out["budget_tokens"] = inp + outp
        out["total"] = inp + cread + ccreate + outp
    else:
        out["uncached_input"] = inp
        out["budget_tokens"] = inp + outp
        out["total"] = inp + cread + outp

    if out["cost_usd"] is None:
        uc = usage.get("cost_usd")
        if isinstance(uc, (int, float)) and uc >= 0:
            out["cost_usd"] = float(uc)
    return out


DEFAULT_PRICING_PATH = Path.home() / ".council" / "pricing.json"
DEFAULT_MODEL_PRICING: dict[str, dict] = {
    "models": {
        "gemini-4-neon": {"input": 3.00, "cache_read": 0.15, "output": 15.00},
        "gemini-4-carbon": {"input": 4.00, "cache_read": 0.20, "output": 20.00},
        "gemini-helium": {"input": 1.50, "cache_read": 0.075, "output": 7.50},
        "gemini-4-hydrogen": {"input": 1.50, "cache_read": 0.075, "output": 7.50},
        "gemini-2.5-pro": {"input": 1.25, "cache_read": 0.125, "output": 10.00},
        "gemini-2.5-flash": {"input": 0.30, "cache_read": 0.03, "output": 2.50},
        "gpt-6.3-astra": {"input": 8.00, "cache_read": 0.40, "output": 40.00},
        "gpt-5.3-codex": {"input": 1.75, "cache_read": 0.175, "output": 14.00},
        "gpt-5.2-codex": {"input": 1.75, "cache_read": 0.175, "output": 14.00},
        "gpt-5.2": {"input": 1.75, "cache_read": 0.175, "output": 14.00},
        "glm-5.4": {"input": 1.40, "cache_read": 0.26, "output": 4.40},
    },
    "providers": {
        "gemini": {"input": 3.00, "cache_read": 0.15, "output": 15.00},
        "codex": {"input": 8.00, "cache_read": 0.40, "output": 40.00},
        "claude": {"input": 1.40, "cache_read": 0.26, "output": 4.40},
    },
}


def load_pricing_table(path: Path | None = None) -> dict:
    """Load built-in model/provider per-1M token rates merged with ~/.council/pricing.json overrides."""
    merged = {
        "models": {k.lower(): dict(v) for k, v in DEFAULT_MODEL_PRICING["models"].items()},
        "providers": {k.lower(): dict(v) for k, v in DEFAULT_MODEL_PRICING["providers"].items()},
    }
    p = path or DEFAULT_PRICING_PATH
    if isinstance(p, Path) and p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict):
            for section in ("models", "providers"):
                sub = raw.get(section)
                if isinstance(sub, dict):
                    for k, v in sub.items():
                        if isinstance(v, dict):
                            merged[section][str(k).strip().lower()] = dict(v)
    return merged


def lookup_model_pricing(provider: str, model: str | None, table: dict | None = None) -> dict | None:
    """Find best matching per-1M token pricing for (provider, model) using exact or prefix match."""
    tbl = table or load_pricing_table()
    models = tbl.get("models") or {}
    if model:
        candidates = [part.strip().lower() for part in str(model).split(",") if part.strip()]
        for cand in candidates:
            if cand in models:
                return models[cand]
            # Longest prefix match (e.g. 'gemini-4-neon-high' -> 'gemini-4-neon')
            matches = [k for k in models if cand.startswith(k)]
            if matches:
                best = max(matches, key=len)
                return models[best]
    prov = (provider or "").strip().lower()
    return (tbl.get("providers") or {}).get(prov)


def estimate_usage_usd(
    provider: str,
    model: str | None,
    usage_delta: dict | None,
    table: dict | None = None,
) -> float | None:
    """Estimate USD spend from deduplicated (uncached_input, cache_read, output) tokens."""
    if not isinstance(usage_delta, dict) or not usage_delta.get("has_tokens", True):
        return None
    rate = lookup_model_pricing(provider, model, table)
    if not isinstance(rate, dict):
        return None
    unc = float(usage_delta.get("uncached_input") or 0)
    cread = float(usage_delta.get("cache_read") or 0)
    outp = float(usage_delta.get("output") or 0)
    in_r = float(rate.get("input") or 0.0)
    cache_r = float(rate.get("cache_read") or 0.0)
    out_r = float(rate.get("output") or 0.0)
    est = (unc * in_r + cread * cache_r + outp * out_r) / 1_000_000.0
    return round(est, 6)


def apply_usage_delta(
    provider: str,
    nu: dict,
    cum_tracker: dict[object, dict],
    key: object | None,
    *,
    ok: bool = True,
) -> dict:
    """Convert cumulative CLI usage (gemini/codex tokens, claude cost_usd) into per-round deltas."""
    out = dict(nu)
    if key is None or not nu.get("has_tokens"):
        return out

    prov = (provider or "gemini").lower()
    if prov == "claude":
        raw_cost = nu.get("cost_usd")
        if raw_cost is not None:
            prev_cost = float((cum_tracker.get(key) or {}).get("cost_usd") or 0.0)
            delta_cost = (float(raw_cost) - prev_cost) if float(raw_cost) >= prev_cost else float(raw_cost)
            out["cost_usd"] = round(delta_cost, 6)
            cum_tracker[key] = {"cost_usd": float(raw_cost)}
        return out

    if prov in ("gemini", "codex"):
        prev = cum_tracker.get(key)
        fields = ("input", "uncached_input", "cache_read", "output")
        if isinstance(prev, dict):
            non_dec = all(nu[f] >= prev[f] for f in fields)
            any_inc = any(nu[f] > prev[f] for f in fields)
            if non_dec and (not ok or any_inc):
                d_in = nu["input"] - prev["input"]
                d_unc = nu["uncached_input"] - prev["uncached_input"]
                d_cache = nu["cache_read"] - prev["cache_read"]
                d_out = nu["output"] - prev["output"]
                d_cc = max(0, nu["cache_creation"] - prev.get("cache_creation", 0))
                out["input"] = d_in
                out["uncached_input"] = d_unc
                out["cache_read"] = d_cache
                out["output"] = d_out
                out["cache_creation"] = d_cc
                out["budget_tokens"] = d_unc + d_out
                out["total"] = (d_in + d_out) if prov == "codex" else (d_in + d_cache + d_out)
                cum_tracker[key] = dict(nu)
                return out
        cum_tracker[key] = dict(nu)
    return out


def compute_cost_summary(spec: dict, history: list[dict], pricing_table: dict | None = None) -> dict:
    """Track metered USD, model-rate estimated USD, and deduplicated non-cache budget tokens."""
    pricing = pricing_table or load_pricing_table()
    metered_by_seat: dict[str, float] = {}
    estimated_by_seat: dict[str, float] = {}
    estimated_by_provider: dict[str, float] = {}
    seat_spec_models = {s["id"]: s.get("model") for s in (spec.get("seats") or []) if isinstance(s, dict)}
    cum_tracker: dict[object, dict] = {}
    tokens_by_provider: dict[str, dict[str, int]] = {}
    tokens_by_seat: dict[str, dict[str, int]] = {}
    budget_tokens_by_seat: dict[str, int] = {}
    unknown_usage_seats: set[str] = set()

    for h in history:
        for sid, r in h["seats"].items():
            if r.get("skipped_sleep"):
                continue
            prov = (r.get("provider") or "gemini").lower()
            usage = r.get("usage")
            if not isinstance(usage, dict):
                unknown_usage_seats.add(sid)
                continue

            nu = normalize_usage(prov, usage)
            rd = r.get("run_dir")
            track_key = (sid, str(rd)) if rd else (sid if prov == "claude" else None)
            du = apply_usage_delta(prov, nu, cum_tracker, track_key, ok=bool(r.get("ok", True)))

            p_acc = tokens_by_provider.setdefault(prov, {"input": 0, "uncached_input": 0, "output": 0, "cache_read": 0})
            p_acc["input"] += du["input"]
            p_acc["uncached_input"] += du["uncached_input"]
            p_acc["output"] += du["output"]
            p_acc["cache_read"] += du["cache_read"]

            s_acc = tokens_by_seat.setdefault(
                sid,
                {"input": 0, "uncached_input": 0, "output": 0, "cache_read": 0, "budget_tokens": 0},
            )
            s_acc["input"] += du["input"]
            s_acc["uncached_input"] += du["uncached_input"]
            s_acc["output"] += du["output"]
            s_acc["cache_read"] += du["cache_read"]
            s_acc["budget_tokens"] += du["budget_tokens"]
            budget_tokens_by_seat[sid] = s_acc["budget_tokens"]

            delta_cost = du["cost_usd"]
            if delta_cost is not None:
                metered_by_seat[sid] = round(metered_by_seat.get(sid, 0.0) + float(delta_cost), 6)

            eff_mod = r.get("model") or seat_spec_models.get(sid)
            est_cost = estimate_usage_usd(prov, eff_mod, du, pricing)
            if est_cost is None and delta_cost is not None:
                est_cost = float(delta_cost)
            if est_cost is not None:
                estimated_by_seat[sid] = round(estimated_by_seat.get(sid, 0.0) + est_cost, 6)
                estimated_by_provider[prov] = round(estimated_by_provider.get(prov, 0.0) + est_cost, 6)

    metered_seats = sorted(metered_by_seat.keys())
    unpriced_seats = [s["id"] for s in spec["seats"] if s["id"] not in metered_by_seat]
    total_budget_tokens = sum(budget_tokens_by_seat.values())
    metered_usd = round(sum(metered_by_seat.values()), 6)
    estimated_usd = round(sum(estimated_by_seat.values()), 6)
    exceeded_seats = []
    if spec.get("max_tokens_per_seat") is not None:
        cap = int(spec["max_tokens_per_seat"])
        exceeded_seats = sorted(sid for sid, t in budget_tokens_by_seat.items() if t >= cap)

    return {
        "metered_usd": metered_usd,
        "metered_by_seat": metered_by_seat,
        "metered_seats": metered_seats,
        "estimated_usd": estimated_usd,
        "estimated_by_seat": estimated_by_seat,
        "estimated_by_provider": estimated_by_provider,
        "unpriced_seats": unpriced_seats,
        "tokens_by_provider": tokens_by_provider,
        "tokens_by_seat": tokens_by_seat,
        "total_budget_tokens": total_budget_tokens,
        "unknown_usage_seats": sorted(unknown_usage_seats),
        "budget": {
            "cap_usd": spec.get("max_cost_usd"),
            "metered_usd": metered_usd,
            "cap_tokens": spec.get("max_tokens"),
            "used_tokens": total_budget_tokens,
            "cap_per_seat": spec.get("max_tokens_per_seat"),
            "exceeded_seats": exceeded_seats,
            "unknown_usage": bool(unknown_usage_seats),
        },
    }


def compute_proposal_id(proposal: str | None) -> str | None:
    if not proposal or not str(proposal).strip():
        return None
    norm = re.sub(r"\s+", " ", str(proposal).strip().lower().strip(" .`"))
    return "prop-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]


def _normalize_proposal_tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _PROPOSAL_STOPWORDS}


def compute_candidate_version(seats: list[dict], results: dict[str, dict], active_ids: set[str]) -> str:
    items = []
    for s in seats:
        sid = s["id"]
        if sid not in active_ids:
            continue
        r = results.get(sid) or {}
        norm = re.sub(r"\s+", " ", str(r.get("proposal") or "").strip().lower())
        items.append(f"{sid}:{norm}")
    return hashlib.sha256("|".join(items).encode("utf-8")).hexdigest()[:10]


def analyze_proposals(final_seats: list[dict]) -> dict:
    """Compare final active proposals and enforce non-empty exact-unanimity metadata."""
    non_dropped = [s for s in final_seats if not s.get("dropped")]
    active_props: list[tuple[str, str]] = [
        (s["id"], str(s.get("proposal") or "").strip())
        for s in non_dropped
        if str(s.get("proposal") or "").strip()
    ]
    all_nonempty = bool(non_dropped) and (len(active_props) == len(non_dropped))
    if not active_props:
        return {
            "alignment": "none",
            "all_nonempty": False,
            "divergence_warning": None,
            "proposals_by_seat": {},
            "proposal_ids_by_seat": {},
        }

    by_seat = {sid: prop for sid, prop in active_props}
    ids_by_seat = {sid: compute_proposal_id(prop) for sid, prop in active_props}
    normalized = {re.sub(r"\s+", " ", p.lower().strip(" .`")) for _, p in active_props}
    if len(normalized) == 1 and all_nonempty:
        return {
            "alignment": "unanimous_exact",
            "all_nonempty": True,
            "divergence_warning": None,
            "proposals_by_seat": by_seat,
            "proposal_ids_by_seat": ids_by_seat,
        }

    tok_sets = [_normalize_proposal_tokens(p) for _, p in active_props]
    min_jaccard = 1.0
    for i in range(len(tok_sets)):
        for j in range(i + 1, len(tok_sets)):
            a, b = tok_sets[i], tok_sets[j]
            if not a or not b:
                min_jaccard = min(min_jaccard, 0.0)
            else:
                min_jaccard = min(min_jaccard, len(a & b) / len(a | b))

    if min_jaccard < 0.25 or not all_nonempty:
        return {
            "alignment": "divergent",
            "all_nonempty": all_nonempty,
            "divergence_warning": f"Active proposals have low overlap (min Jaccard {min_jaccard:.2f}); verify side by side before adopting.",
            "proposals_by_seat": by_seat,
            "proposal_ids_by_seat": ids_by_seat,
        }
    return {
        "alignment": "aligned",
        "all_nonempty": all_nonempty,
        "divergence_warning": "Active proposals are similar but not verbatim identical.",
        "proposals_by_seat": by_seat,
        "proposal_ids_by_seat": ids_by_seat,
    }


def select_candidate_proposal(
    seats: list[dict],
    prev_round_results: dict[str, dict],
    active_ids: set[str],
    *,
    require_consensus_hint: bool = False,
) -> tuple[str | None, bool]:
    """Pick a canonical candidate PROPOSAL hint when active seats agree or enter ratification.

    Returns (proposal_text, is_exact_match). When all active seats already produced
    the same normalized proposal, returns (text, True). Otherwise, if seats are entering
    ratification, any seat marked CONVERGED, or active proposals are aligned, returns the
    plurality/most-central proposal with is_exact_match=False so peers can copy it verbatim.
    """
    entries: list[tuple[int, str, str, str]] = []
    for idx, s in enumerate(seats):
        sid = s["id"]
        if sid not in active_ids:
            continue
        r = prev_round_results.get(sid) or {}
        if not r.get("ok"):
            continue
        prop = str(r.get("proposal") or "").strip()
        if prop:
            entries.append((idx, str(r.get("status") or ""), prop, _norm_prop_key(prop)))
    if not entries:
        return None, False

    norms = [e[3] for e in entries]
    all_active_answered = len(entries) == len(active_ids)
    if all_active_answered and len(set(norms)) == 1:
        return entries[0][2], True

    any_converged = any(e[1] == "CONVERGED" for e in entries)
    aligned = False
    if all_active_answered:
        aligned = analyze_proposals([{"id": str(e[0]), "dropped": False, "proposal": e[2]} for e in entries])["alignment"] == "aligned"
    if not (require_consensus_hint or any_converged or aligned):
        return None, False

    tok_sets = [_normalize_proposal_tokens(e[2]) for e in entries]
    groups: dict[str, dict] = {}
    for pos, (seat_idx, status, raw_prop, norm_key) in enumerate(entries):
        g = groups.setdefault(
            norm_key,
            {"raw": raw_prop, "first_idx": seat_idx, "converged": 0, "votes": 0, "j_sum": 0.0, "positions": []},
        )
        g["votes"] += 1
        if status == "CONVERGED":
            g["converged"] += 1
        g["positions"].append(pos)

    for g in groups.values():
        rep_pos = g["positions"][0]
        a = tok_sets[rep_pos]
        if entries:
            g["j_sum"] = sum(
                (len(a & b) / len(a | b)) if (a and b) else 0.0
                for b in tok_sets
            ) / len(entries)

    best = max(
        groups.values(),
        key=lambda g: (g["converged"], g["votes"], round(g["j_sum"], 6), -g["first_idx"]),
    )
    return best["raw"], False


def _norm_prop_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower().strip(" .`"))


def extract_open_objections(spec: dict, round_results: dict[str, dict], active_ids: set[str]) -> list[dict]:
    """Collect active blocking objections across active seats."""
    out: list[dict] = []
    for s in spec["seats"]:
        sid = s["id"]
        if sid not in active_ids:
            continue
        r = round_results.get(sid) or {}
        if not r.get("ok"):
            continue
        secs = parse_structured_sections(r.get("answer_text") or "")
        for rec in secs.get("objection_records") or []:
            if rec.get("blocking"):
                out.append({
                    "id": rec["id"],
                    "seat_id": sid,
                    "role": s["role"],
                    "text": rec["text"],
                })
    return out


def extract_round_concessions_and_risks(spec: dict, round_results: dict[str, dict], active_ids: set[str]) -> tuple[list[dict], list[dict]]:
    """Collect key CONCESSIONS and non-blocking risk caveats across active seats for report/synthesis."""
    concessions: list[dict] = []
    non_blocking_risks: list[dict] = []
    for s in spec["seats"]:
        sid = s["id"]
        if sid not in active_ids:
            continue
        r = round_results.get(sid) or {}
        if not r.get("ok"):
            continue
        secs = parse_structured_sections(r.get("answer_text") or "")
        for c in (secs.get("concessions") or [])[:4]:
            concessions.append({"seat_id": sid, "role": s["role"], "text": c})
        for rec in secs.get("objection_records") or []:
            if not rec.get("blocking"):
                non_blocking_risks.append({"id": rec["id"], "seat_id": sid, "role": s["role"], "text": rec["text"]})
    return concessions, non_blocking_risks


def _seat_implicated_by_objection(seat: dict, obj_text: str) -> bool:
    low = obj_text.lower()
    if re.search(r"\b" + re.escape(seat["id"].lower()) + r"\b", low):
        return True
    if re.search(r"\b" + re.escape(seat["role"].lower()) + r"\b", low):
        return True
    role_tokens = [
        w for w in re.findall(r"[a-z]{4,}", seat["role"].lower())
        if w not in {"lead", "seat", "agent", "mode"}
    ]
    return any(re.search(r"\b" + re.escape(tok) + r"\b", low) for tok in role_tokens)


def select_sleeping_seats(
    spec: dict,
    round_num: int,
    active_ids: set[str],
    prev_round_results: dict[str, dict],
    seat_state: dict[str, dict],
    last_ratified: dict[str, str],
    candidate_version: str,
    *,
    pending_guidance: list[str],
    new_promoted_this_round: list[str],
    exceeded_token_seats: set[str],
) -> set[str]:
    """Decide which seats sleep cleanly this round based on objections, changes, and token caps."""
    sleeping_ids: set[str] = set(exceeded_token_seats & active_ids)
    # Never start a new adaptive sleep on the final round (non-capped seats must be awake to ratify).
    if not (
        spec.get("adaptive_dispatch", True)
        and 3 <= round_num < spec["max_rounds"]
        and not pending_guidance
        and not new_promoted_this_round
    ):
        return sleeping_ids

    open_objs = extract_open_objections(spec, prev_round_results, active_ids)
    seat_by_id = {s["id"]: s for s in spec["seats"]}

    for sid in active_ids:
        if sid in sleeping_ids:
            continue
        prev_r = prev_round_results.get(sid) or {}
        if not (
            prev_r.get("ok")
            and prev_r.get("status") == "CONVERGED"
            and last_ratified.get(sid) == candidate_version
            and seat_state[sid].get("has_session")
            and seat_state[sid].get("can_continue")
        ):
            continue
        if any(o["seat_id"] == sid or _seat_implicated_by_objection(seat_by_id[sid], o["text"]) for o in open_objs):
            continue
        sleeping_ids.add(sid)

    awake_candidates = active_ids - sleeping_ids
    if not awake_candidates and not exceeded_token_seats:
        sleeping_ids.clear()
    elif len(sleeping_ids - exceeded_token_seats) == len(active_ids - exceeded_token_seats) and (active_ids - exceeded_token_seats):
        sleeping_ids = set(exceeded_token_seats & active_ids)

    return sleeping_ids


def round_fingerprint(seats: list[dict], round_results: dict[str, dict], active_ids: set[str]) -> str:
    """Clause/objection-aware stall fingerprint across active seats."""
    statuses = [(round_results.get(s["id"]) or {}).get("status") for s in seats if s["id"] in active_ids]
    norm_props = {
        re.sub(r"\s+", " ", str((round_results.get(s["id"]) or {}).get("proposal") or "").strip().lower())
        for s in seats if s["id"] in active_ids
    }
    all_converged_same_prop = (
        bool(statuses)
        and all(st == "CONVERGED" for st in statuses)
        and len(norm_props) == 1
        and bool(next(iter(norm_props)))
    )
    items = []
    for s in seats:
        sid = s["id"]
        if sid not in active_ids:
            continue
        r = round_results.get(sid) or {}
        norm_p = re.sub(r"\s+", " ", str(r.get("proposal") or "").strip().lower())
        objs = [
            o["id"] for o in (parse_structured_sections(r.get("answer_text") or "").get("objection_records") or [])
            if o.get("blocking")
        ]
        # Ignore minor rewording when all seats repeatedly emit CONVERGED + identical PROPOSAL + untagged blockers
        obj_sig = f"n={len(objs)}" if all_converged_same_prop else "+".join(sorted(objs))
        items.append(f"{sid}:{r.get('status')}:{norm_p}:{obj_sig}")
    return "|".join(items)


def evaluate_round_outcome(
    spec: dict,
    round_num: int,
    active_ids: set[str],
    round_results: dict[str, dict],
    last_ratified: dict[str, str],
    candidate_version: str,
    final_seats: list[dict],
    *,
    uncertain_kill: bool,
    collected_notes: list[str],
    deferred_need_user_r1: bool,
    stall_count: int,
    cancelled: bool = False,
) -> tuple[str, str | None, bool]:
    """Terminal-aware convergence evaluation. Prohibits false converged or dead capped loops."""
    if cancelled:
        return "cancelled", "stopped by cancel request", deferred_need_user_r1

    ok_active = [r for sid, r in round_results.items() if sid in active_ids and r.get("ok")]

    if uncertain_kill or len(active_ids) < 2 or len(ok_active) == 0:
        return "error", "fewer than 2 active seats or uncertain process kill", deferred_need_user_r1
    if collected_notes:
        return "paused_user_notes", "paused due to incoming user notes", deferred_need_user_r1
    if any(r.get("status") == "NEED_USER" for r in ok_active):
        if round_num >= 2 or spec["max_rounds"] == 1:
            return "need_user", None, deferred_need_user_r1
        return "running", None, True

    open_objs = extract_open_objections(spec, round_results, active_ids)
    capped_unratified = [
        sid for sid in active_ids
        if (round_results.get(sid) or {}).get("token_capped")
        and (last_ratified.get(sid) != candidate_version or (round_results.get(sid) or {}).get("skipped_sleep"))
    ]

    if (
        round_num >= 2
        and len(ok_active) == len(active_ids)
        and all(r.get("status") == "CONVERGED" for r in ok_active)
    ):
        if open_objs:
            if round_num >= 3 and stall_count >= 1:
                return "stalled", f"blocking objection(s) remained unchanged across consecutive peer rounds ({len(open_objs)})", deferred_need_user_r1
            if round_num == spec["max_rounds"]:
                return "cap_reached", f"blocking objection(s) remained open at max_rounds ({len(open_objs)})", deferred_need_user_r1
            return "running", "seats marked CONVERGED while untagged blocking objections remained", deferred_need_user_r1

        prop_analysis = analyze_proposals(final_seats)
        if prop_analysis["alignment"] != "unanimous_exact" or not prop_analysis.get("all_nonempty"):
            desc = "divergent" if prop_analysis["alignment"] == "divergent" else "non-identical"
            if round_num >= 3 and stall_count >= 1:
                return "stalled", f"{desc} proposals marked CONVERGED without movement across consecutive rounds", deferred_need_user_r1
            if round_num == spec["max_rounds"]:
                return "cap_reached", f"active seats marked CONVERGED on {desc} proposals (exact unanimity required)", deferred_need_user_r1
            return "running", f"seats marked CONVERGED on {desc} proposals; continuing debate for exact unanimity", deferred_need_user_r1

        unratified = [
            sid for sid in active_ids
            if last_ratified.get(sid) != candidate_version or (round_results.get(sid) or {}).get("skipped_sleep")
        ]
        if unratified:
            # Stop immediately if the only unratified seats are permanently token-capped (no dead rounds!).
            if set(unratified).issubset(set(capped_unratified)):
                return (
                    "cap_reached",
                    f"token-capped seat(s) cannot complete ratification ({', '.join(sorted(capped_unratified))})",
                    deferred_need_user_r1,
                )
            if round_num < spec["max_rounds"]:
                return "running", None, deferred_need_user_r1
            return (
                "cap_reached",
                f"unratified sleeping seat(s) at max_rounds ({', '.join(sorted(unratified))})",
                deferred_need_user_r1,
            )
        return "converged", None, deferred_need_user_r1

    if round_num >= 3 and stall_count >= 1:
        return "stalled", "no status, proposal, or blocking-objection movement across consecutive peer rounds", deferred_need_user_r1
    if round_num == spec["max_rounds"]:
        return "cap_reached", None, deferred_need_user_r1
    return "running", None, deferred_need_user_r1


def append_event(session_dir: Path, event_type: str, **fields: object) -> None:
    """Append structured runtime event into session_dir/events.jsonl."""
    ev_path = session_dir / "events.jsonl"
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": event_type,
        **fields,
    }
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with ev_path.open("a", encoding="utf-8") as fh:
        fh.write(line)


def render_report(
    spec: dict,
    session_dir: Path,
    outcome: str,
    outcome_reason: str | None,
    disclosures: list[str],
    final_seats: list[dict],
    synthesis: dict,
    open_objections: list[dict],
    evidence_ledger: list[dict],
    verifier_summary: dict | None = None,
) -> str:
    """Generate concise executive report.md for host agents and UI."""
    cost = synthesis.get("cost_summary") or {}
    budget = cost.get("budget") or {}
    lines = [
        f"# Roundtable Report: {spec['topic']}",
        "",
        f"- **Outcome:** `{outcome}`" + (f" ({outcome_reason})" if outcome_reason else ""),
        f"- **Mode:** `{spec['mode']}` | **Rounds:** {synthesis.get('rounds_completed')}/{spec['max_rounds']}",
        f"- **Proposal Alignment:** `{synthesis.get('proposal_alignment')}` (`candidate_version: {synthesis.get('candidate_version') or 'none'}`)",
    ]
    if synthesis.get("degraded"):
        lines.append(f"- **DEGRADED PANEL:** {len(synthesis.get('dropped_seats') or [])} seat(s) dropped")
    if synthesis.get("proposal_divergence_warning"):
        lines.append(f"- **WARNING:** {synthesis['proposal_divergence_warning']}")
    if disclosures:
        lines.append("- **Same-Family Disclosure:** " + "; ".join(disclosures))

    lines += ["", "## Final Seat Proposals", "", "| Seat | Role | Provider / Model | Status | Proposal |", "| --- | --- | --- | --- | --- |"]
    for s in final_seats:
        pm = f"{s['provider']}" + (f" / `{s['model']}`" if s.get("model") else "")
        prop = (s.get("proposal") or "—").replace("|", "\\|")
        lines.append(f"| `{s['id']}` | {s['role']} | {pm} | `{s['status']}` | {prop} |")

    if open_objections:
        lines += ["", "## Open Blocking Objections"]
        for obj in open_objections:
            lines.append(f"- `{obj['id']}` ({obj['role']}): {obj['text']}")

    if synthesis.get("concessions"):
        lines += ["", "## Key Concessions"]
        for c in synthesis["concessions"]:
            lines.append(f"- **{c['role']}:** {c['text']}")

    if synthesis.get("non_blocking_risks"):
        lines += ["", "## Remaining Risks & Caveats (non-blocking)"]
        for rk in synthesis["non_blocking_risks"]:
            lines.append(f"- `{rk['id']}` ({rk['role']}): {rk['text']}")

    if synthesis.get("promoted_paths"):
        lines += ["", "## Promoted Evidence Paths"]
        for p in synthesis["promoted_paths"]:
            lines.append(f"- `{p}`")

    if synthesis.get("pack_warnings"):
        lines += ["", "## Context Pack Warnings"]
        for w in synthesis["pack_warnings"]:
            lines.append(f"- {w}")

    if evidence_ledger:
        lines += ["", "## Evidence Ledger Summary (by integrity tier)"]
        for it in evidence_ledger[:25]:
            rng = f":{it['line_range'][0]}-{it['line_range'][1]}" if it.get("line_range") else ""
            tier = it.get("integrity") or ("verified" if it.get("verified") else "unverified")
            lines.append(f"- `{it['id']}` ({it['type']}, `{tier}`): `{it['source']}{rng}`")

    lines += [
        "",
        "## Usage & Budget Summary",
        f"- **Metered USD:** `${cost.get('metered_usd', 0.0):.6f}`"
        + (f" / cap `${budget['cap_usd']:.2f}`" if budget.get("cap_usd") is not None else "")
        + f" (seats: {', '.join(cost.get('metered_seats') or []) or 'none'})",
        f"- **Estimated Model-Rate USD:** `${cost.get('estimated_usd', 0.0):.4f}`"
        + (
            " (" + ", ".join(f"{k}: `${v:.4f}`" for k, v in sorted((cost.get("estimated_by_provider") or {}).items())) + ")"
            if cost.get("estimated_by_provider")
            else ""
        ),
        f"- **Unpriced Seats:** {', '.join(cost.get('unpriced_seats') or []) or 'none'}",
        f"- **Budget Tokens (`uncached input + output`):** {cost.get('total_budget_tokens', 0):,}"
        + (f" / cap `{budget['cap_tokens']:,}`" if budget.get("cap_tokens") is not None else ""),
    ]
    if budget.get("exceeded_seats"):
        lines.append(f"- **Token-Capped Seats:** {', '.join(budget['exceeded_seats'])}")
    if budget.get("unknown_usage"):
        lines.append(f"- **Unknown Usage Seats:** {', '.join(cost.get('unknown_usage_seats') or [])}")
    if isinstance(verifier_summary, dict) and verifier_summary.get("enabled"):
        err_cnt = int(verifier_summary.get("errors_count") or 0)
        err_note = f", {err_cnt} audit error(s)" if err_cnt else ""
        lines += [
            "",
            "## Verifier Audit (Invisible Observe-Only)",
            f"- **Verifier:** `{verifier_summary.get('provider')}`"
            + (f" / `{verifier_summary['model']}`" if verifier_summary.get("model") else "")
            + f" | **Rounds Audited:** {verifier_summary.get('rounds_audited', 0)}"
            + f" | **Verdict:** `{verifier_summary.get('verdict', 'clean')}`"
            + f" (`{verifier_summary.get('findings_count', 0)}` findings{err_note})",
        ]
        if verifier_summary.get("last_error"):
            lines.append(f"- **Last Verifier CLI Error (non-behavioral):** `{str(verifier_summary['last_error'])[:220]}`")
        if verifier_summary.get("incidents_path"):
            lines.append(f"- **Session Incident Doc (blocked from seats):** `{verifier_summary['incidents_path']}`")
        if verifier_summary.get("global_incidents_path"):
            lines.append(f"- **Global Incident Ledger:** `{verifier_summary['global_incidents_path']}`")
    lines.append(f"- **Full Transcript:** `{session_dir / 'transcript.md'}`")
    return "\n".join(lines) + "\n"
