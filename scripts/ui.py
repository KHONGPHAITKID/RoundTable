#!/usr/bin/env python3
"""Standalone Council & Roundtable Trace web UI server (Python 3.10+ stdlib only).

Serves strictly on 127.0.0.1 and reads ~/.council/{roundtables,rooms} plus live
Claude Code JSONL transcripts under ~/.claude/projects/ to provide the full
Agent x Round Debate Matrix, live tool timeline, token/cost breakdown, note inbox,
and SIGTERM stop controls without requiring AI Ops Hub.

Usage:
    python3 ui.py [--port 8766] [--home ~/.council] [--no-open]
"""

from __future__ import annotations

import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from rt_evidence import atomic_write_text  # noqa: E402
from rt_state import (  # noqa: E402
    apply_usage_delta,
    estimate_usage_usd,
    load_pricing_table,
    normalize_usage,
    process_is_alive,
    terminate_windows_process_tree,
)

MAX_TEXT_BYTES = 400_000
TAIL_MARKER_BYTES = 16_384
MAX_STEPS = 400
MAX_ACTIVITY_STREAM = 1_200
MAX_SESSIONS = 100
MAX_NOTE_CHARS = 4_000

ASSETS_DIR = Path(__file__).resolve().parent / "ui_assets"


def resolve_council_home(override: Path | str | None = None) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    raw = os.environ.get("COUNCIL_HOME") or os.environ.get("JURY_HOME")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser().resolve()
    return (Path.home() / ".council").resolve()


def is_safe_segment(s: str) -> bool:
    return bool(s) and "/" not in s and "\\" not in s and "\x00" not in s and ".." not in s


def safe_under(root: Path, candidate: Path) -> Path | None:
    try:
        canon_root = root.resolve(strict=True)
        canon_cand = candidate.resolve(strict=True)
        canon_cand.relative_to(canon_root)
        return canon_cand
    except (OSError, ValueError):
        return None


def mtime_secs(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def read_json(path: Path) -> dict | list | None:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def read_text_bounded(path: Path, max_bytes: int = MAX_TEXT_BYTES) -> tuple[str, bool]:
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            raw = fh.read(max_bytes)
        text = raw.decode("utf-8", errors="replace")
        truncated = size > len(raw)
        if truncated:
            text += f"\n\n[truncated at {max_bytes} bytes; full file is {size} bytes]"
        return text, truncated
    except OSError:
        return "", False


def read_text_tail(path: Path, max_bytes: int = TAIL_MARKER_BYTES) -> tuple[str, bool]:
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read(max_bytes)
        return raw.decode("utf-8", errors="replace"), size > max_bytes
    except OSError:
        return "", False


def truncate_chars(s: str, max_chars: int) -> str:
    if len(s) <= max_chars:
        return s
    return s[:max_chars] + "…"


def short_path(raw: str, keep: int = 3) -> str:
    parts = [p for p in raw.split("/") if p]
    if len(parts) <= keep:
        return raw
    return "…/" + "/".join(parts[-keep:])


def clean_command(raw: str) -> str:
    s = raw.strip()
    for prefix in ("/bin/bash -lc ", "/bin/sh -c ", "bash -lc ", "bash -c "):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
            break
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1]
    return truncate_chars(s.strip(), 240)


def slugify(s: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return cleaned[:40].strip("-")


def derive_run_label(folder_name: str, seat: str) -> str:
    s = folder_name.strip()
    if re.match(r"^\d{8}-\d{6}-", s):
        s = s[16:]
    elif re.match(r"^\d{6}-", s):
        s = s[7:]
    if len(s) > 5 and s[-5] == "-" and all(c in "0123456789abcdefABCDEF" for c in s[-4:]):
        s = s[:-5]
    seat_l = seat.strip().lower()
    if seat_l:
        double_p = f"{seat_l}-{seat_l}-"
        single_p = f"{seat_l}-"
        if s.lower().startswith(double_p):
            s = f"{seat_l}-{s[len(double_p):]}"
        elif s.lower().startswith(single_p) and len(s) > len(single_p):
            s = s[len(single_p):]
    return s or seat_l


def next_seat_code(counts: dict[str, int], provider: str) -> str:
    prefix = {"gemini": "GM", "codex": "CX", "claude": "CL"}.get(provider.lower(), "AG")
    counts[prefix] = counts.get(prefix, 0) + 1
    return f"{prefix}{counts[prefix]}"


def read_lock_pid(run_dir: Path) -> int | None:
    try:
        pid = int((run_dir / "round.lock").read_text(encoding="utf-8").strip())
        return pid if pid > 1 else None
    except (OSError, ValueError):
        return None


def is_pid_running(run_dir: Path) -> bool:
    pid = read_lock_pid(run_dir)
    return pid is not None and process_is_alive(pid)


def _empty_usage() -> dict:
    return {
        "input": 0,
        "uncached_input": 0,
        "output": 0,
        "cache_read": 0,
        "total": 0,
        "has_tokens": False,
        "cost_usd": None,
        "estimated_usd": None,
    }


def _tokens_view(u: dict | None) -> dict:
    """Public token summary dict exposing both raw input and deduplicated uncached_input."""
    if not isinstance(u, dict):
        return {"input": 0, "uncached_input": 0, "output": 0, "cache_read": 0, "total": 0}
    return {
        "input": int(u.get("input") or 0),
        "uncached_input": int(u.get("uncached_input") or 0),
        "output": int(u.get("output") or 0),
        "cache_read": int(u.get("cache_read") or 0),
        "total": int(u.get("total") or 0),
    }


def _add_usage(acc: dict, item: dict) -> None:
    acc["input"] += item["input"]
    acc["uncached_input"] += item.get("uncached_input", item["input"])
    acc["output"] += item["output"]
    acc["cache_read"] += item["cache_read"]
    acc["total"] += item["total"]
    acc["has_tokens"] = acc["has_tokens"] or item["has_tokens"]
    if item.get("cost_usd") is not None:
        acc["cost_usd"] = round((acc["cost_usd"] or 0.0) + float(item["cost_usd"]), 6)
    if item.get("estimated_usd") is not None:
        acc["estimated_usd"] = round((acc["estimated_usd"] or 0.0) + float(item["estimated_usd"]), 6)


def _extract_u64(obj: dict, keys: tuple[str, ...]) -> int:
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return max(0, int(v))
    return 0


def extract_tokens_and_cost(seat: str, usage: dict | None, cost_opt: float | None) -> dict:
    """Shared provider-aware usage normalization delegated to rt_state.normalize_usage."""
    nu = normalize_usage(seat, usage, cost_opt)
    return {
        "input": nu["input"],
        "uncached_input": nu["uncached_input"],
        "output": nu["output"],
        "cache_read": nu["cache_read"],
        "total": nu["total"],
        "has_tokens": nu["has_tokens"],
        "cost_usd": nu["cost_usd"],
    }


def parse_events(events_path: Path, seat: str) -> tuple[list[dict], int, str | None, dict | None, float | None, int]:
    try:
        raw = events_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], 0, None, None, None, 0

    seat_l = seat.lower()
    if seat_l == "claude":
        trimmed = raw.strip()
        env = None
        if trimmed.startswith("{"):
            try:
                env = json.loads(trimmed)
            except ValueError:
                env = None
        elif trimmed.startswith("["):
            try:
                arr = json.loads(trimmed)
                if isinstance(arr, list):
                    for item in reversed(arr):
                        if isinstance(item, dict) and item.get("type") == "result":
                            env = item
                            break
            except ValueError:
                env = None
        if isinstance(env, dict):
            mu = env.get("modelUsage")
            model = ", ".join(mu.keys()) if isinstance(mu, dict) and mu else None
            cost = env.get("total_cost_usd")
            cost_f = float(cost) if isinstance(cost, (int, float)) else None
            usage = env.get("usage") if isinstance(env.get("usage"), dict) else None
            steps = []
            turns = int(env.get("num_turns") or 0)
            dur_ms = int(env.get("duration_api_ms") or 0)
            denials = len(env.get("permission_denials") or []) if isinstance(env.get("permission_denials"), list) else 0
            if turns > 0 or dur_ms > 0:
                dur_part = f" · {dur_ms / 1000.0:.1f}s API" if dur_ms > 0 else ""
                steps.append({
                    "seq": 1,
                    "kind": "say",
                    "tool": "claude",
                    "text": f"Completed in {turns} turn(s){dur_part}",
                    "state": "no" if env.get("is_error") else "ok",
                })
            if denials > 0:
                steps.append({
                    "seq": len(steps) + 1,
                    "kind": "tool",
                    "tool": "permission_denial",
                    "text": f"{denials} tool call(s) denied",
                    "state": "no",
                })
            return steps, len(steps), model, usage, cost_f, denials
        return [], 0, None, None, None, 0

    steps_map: dict[str, dict] = {}
    order: list[str] = []
    observed_model: str | None = None
    event_usage: dict | None = None
    event_cost: float | None = None

    for line in raw.splitlines():
        t = line.strip()
        if not t.startswith("{"):
            continue
        try:
            ev = json.loads(t)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue

        if seat_l == "gemini":
            etype = ev.get("event") or ""
            if etype == "init":
                m = (ev.get("init") or {}).get("model")
                if isinstance(m, str) and m:
                    observed_model = m
            elif etype == "result":
                res = ev.get("result") if isinstance(ev.get("result"), dict) else ev
                if isinstance(res.get("usage"), dict):
                    event_usage = res["usage"]
            elif isinstance(ev.get("step_update"), dict):
                step = ev["step_update"]
                tool_name = step.get("tool_name")
                if not isinstance(tool_name, str) or not tool_name:
                    continue
                params = (step.get("tool_info") or {}).get("parameters") or {}
                target = ""
                if isinstance(params, dict):
                    for k in ("Path", "CommandLine", "query", "TypeName"):
                        if isinstance(params.get(k), str):
                            target = params[k]
                            break
                kind = {
                    "read_file": "read",
                    "write_file": "write",
                    "edit_file": "write",
                    "run_command": "cmd",
                    "search_web": "web",
                    "invoke_subagent": "agent",
                }.get(tool_name, "tool")
                state = {"ACTIVE": "run", "DONE": "ok", "ERROR": "no"}.get(step.get("state") or "", "run")
                text = short_path(target, 3) if kind in ("read", "write") else truncate_chars(target, 240)
                idx = str(step.get("step_index") if step.get("step_index") is not None else len(order))
                key = f"g:{idx}"
                if key not in steps_map:
                    order.append(key)
                seq = order.index(key) + 1
                steps_map[key] = {
                    "seq": seq,
                    "kind": kind,
                    "tool": tool_name,
                    "text": text or tool_name,
                    "state": state,
                }
        elif seat_l == "codex":
            etype = ev.get("type") or ""
            if etype == "turn.completed" and isinstance(ev.get("usage"), dict):
                event_usage = ev["usage"]
            item = ev.get("item")
            if isinstance(item, dict):
                itype = item.get("type") or ""
                key = f"c:{item.get('id') or len(order)}"
                done = etype == "item.completed"
                entry = None
                if itype == "agent_message":
                    txt = item.get("text") or ""
                    if txt:
                        entry = {"kind": "say", "tool": "message", "text": truncate_chars(txt, 360), "state": "ok"}
                elif itype == "command_execution":
                    cmd = item.get("command") or ""
                    code = item.get("exit_code")
                    state = "run" if not done else ("ok" if code in (None, 0) else "no")
                    entry = {"kind": "cmd", "tool": "shell", "text": clean_command(cmd), "state": state, "exit_code": code}
                elif itype == "file_change":
                    changes = item.get("changes") or []
                    names = ", ".join(short_path(c["path"], 3) for c in changes if isinstance(c, dict) and isinstance(c.get("path"), str))
                    entry = {"kind": "write", "tool": "file_change", "text": names or "file_change", "state": "ok" if done else "run"}
                elif itype == "web_search":
                    entry = {"kind": "web", "tool": "web_search", "text": truncate_chars(str(item.get("query") or "web_search"), 240), "state": "ok" if done else "run"}
                elif itype == "mcp_tool_call":
                    entry = {"kind": "tool", "tool": "mcp", "text": truncate_chars(str(item.get("tool") or "mcp_tool_call"), 240), "state": "ok" if done else "run"}
                if entry is not None:
                    if key not in steps_map:
                        order.append(key)
                    entry["seq"] = order.index(key) + 1
                    steps_map[key] = entry

    errors = sum(1 for k in order if steps_map[k].get("state") == "no")
    total_steps = len(order)
    steps = [steps_map[k] for k in order[max(0, total_steps - MAX_STEPS):]]
    if event_cost is None and isinstance(event_usage, dict) and isinstance(event_usage.get("cost_usd"), (int, float)):
        event_cost = float(event_usage["cost_usd"])
    return steps, total_steps, observed_model, event_usage, event_cost, errors


def parse_trailing_markers(text: str) -> tuple[str | None, str | None, str | None]:
    proposal = status = verdict = None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for raw in reversed(lines[-6:]):
        cleaned = raw.lstrip("-*• ").strip("*` ")
        upper = cleaned.upper()
        if status is None and upper.startswith("STATUS:"):
            cand = upper[7:].strip().split()[:1]
            if cand and cand[0] in ("CONVERGED", "OPEN", "NEED_USER"):
                status = cand[0]
        if verdict is None and upper.startswith("VERDICT:"):
            cand = upper[8:].strip().split()[:1]
            if cand and cand[0] in ("APPROVED", "REVISE", "BLOCKED"):
                verdict = cand[0]
        if proposal is None and cleaned[:9].lower() == "proposal:":
            p = cleaned[9:].strip().strip("`")
            if p:
                proposal = p
    return proposal, status, verdict


def first_heading_title(path: Path) -> str:
    txt, _ = read_text_bounded(path, 1200)
    for ln in txt.splitlines():
        t = ln.strip()
        if t:
            return truncate_chars(t.lstrip("#").strip(), 110)
    return ""


def read_room_notes(room_dir: Path) -> list[dict]:
    notes: list[dict] = []
    for sub, seen in (("inbox", False), ("inbox/seen", True)):
        d = room_dir / sub
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.md")):
            txt, _ = read_text_bounded(f, 8_000)
            t = txt.strip()
            if t:
                notes.append({"name": f.name, "text": t, "seen": seen, "at": mtime_secs(f)})
    notes.sort(key=lambda x: x.get("at", 0.0))
    return notes


def read_host_messages(room_dir: Path) -> list[dict]:
    msgs: list[dict] = []
    if not room_dir.is_dir():
        return msgs
    for f in sorted(p for p in room_dir.iterdir() if p.is_file() and p.name.startswith("host-") and p.name.endswith(".md")):
        txt, trunc = read_text_bounded(f, 16_000)
        t = txt.strip()
        if t:
            msgs.append({"name": f.name, "text": t, "truncated": trunc, "at": mtime_secs(f)})
    return msgs


def discover_round_numbers(run_dir: Path) -> list[int]:
    nums: set[int] = set()
    try:
        for e in run_dir.iterdir():
            if e.name.startswith("r") and "-" in e.name:
                head = e.name[1:].split("-", 1)[0]
                if head.isdigit() and int(head) > 0:
                    nums.add(int(head))
    except OSError:
        pass
    return sorted(nums)


def encode_claude_project_dir(cwd: str) -> str:
    return "".join(c if (c.isascii() and c.isalnum()) or c == "-" else "-" for c in cwd)


def find_claude_transcript(cwd: str | None, session_id: str) -> Path | None:
    if not is_safe_segment(session_id):
        return None
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    projects_root = claude_dir / "projects"
    if not projects_root.is_dir():
        return None
    filename = f"{session_id}.jsonl"
    if cwd and cwd.strip():
        direct = projects_root / encode_claude_project_dir(cwd.strip()) / filename
        safe = safe_under(projects_root, direct)
        if safe and safe.is_file():
            return safe
    try:
        for sub in projects_root.iterdir():
            if sub.is_dir():
                safe = safe_under(projects_root, sub / filename)
                if safe and safe.is_file():
                    return safe
    except OSError:
        pass
    return None


def extract_claude_session_id_from_events(events_path: Path) -> str | None:
    try:
        data = json.loads(events_path.read_text(encoding="utf-8", errors="replace").strip())
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("session_id"), str) and data["session_id"]:
        return data["session_id"]
    if isinstance(data, list):
        for item in reversed(data):
            if isinstance(item, dict) and isinstance(item.get("session_id"), str) and item["session_id"]:
                return item["session_id"]
    return None


def map_claude_tool_use(name: str, inp: dict | None) -> tuple[str, str]:
    inp = inp if isinstance(inp, dict) else {}
    def g(k: str) -> str:
        v = inp.get(k)
        return v if isinstance(v, str) else ""

    if name == "Read":
        return "read", short_path(g("file_path"), 3)
    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return "write", short_path(g("file_path"), 3)
    if name == "Grep":
        pat = truncate_chars(g("pattern"), 120)
        p = g("path")
        return "read", f"grep {pat} ({short_path(p, 2)})" if p else f"grep {pat}"
    if name == "Glob":
        return "read", f"glob {truncate_chars(g('pattern'), 120)}"
    if name == "Bash":
        return "cmd", clean_command(g("command"))
    if name == "WebSearch":
        return "web", truncate_chars(g("query"), 200)
    if name == "WebFetch":
        return "web", truncate_chars(g("url"), 200)
    if name in ("Agent", "Task"):
        return "agent", truncate_chars(g("description") or g("prompt"), 200)
    return "tool", name


def parse_claude_session_steps(transcript_path: Path) -> dict[int, tuple[list[dict], int, int]]:
    try:
        raw = transcript_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    round_idx = 0
    per_round_order: dict[int, list[str]] = {}
    steps_by_id: dict[str, tuple[int, dict]] = {}
    tool_results: dict[str, bool] = {}

    for line in raw.splitlines():
        t = line.strip()
        if not t.startswith("{"):
            continue
        try:
            d = json.loads(t)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("isMeta") or d.get("isSidechain"):
            continue
        dtype = d.get("type")
        msg = d.get("message") if isinstance(d.get("message"), dict) else {}
        role = msg.get("role")
        content = msg.get("content")
        if dtype == "user" and role == "user":
            if isinstance(content, str) and content.strip():
                round_idx += 1
            elif isinstance(content, list):
                has_tr = any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
                if has_tr:
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            tid = b.get("tool_use_id")
                            if isinstance(tid, str):
                                is_err = bool(b.get("is_error"))
                                tool_results[tid] = is_err
                                if tid in steps_by_id:
                                    steps_by_id[tid][1]["state"] = "no" if is_err else "ok"
                elif content:
                    round_idx += 1
        elif dtype == "assistant" and isinstance(content, list):
            rn = max(round_idx, 1)
            for b in content:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                tid = b.get("id")
                if not isinstance(tid, str) or tid in steps_by_id:
                    continue
                name = b.get("name") if isinstance(b.get("name"), str) else "tool"
                kind, text = map_claude_tool_use(name, b.get("input"))
                state = "no" if tool_results.get(tid) is True else ("ok" if tool_results.get(tid) is False else "run")
                order_vec = per_round_order.setdefault(rn, [])
                seq = len(order_vec) + 1
                order_vec.append(tid)
                steps_by_id[tid] = (rn, {"seq": seq, "kind": kind, "tool": name, "text": text or name, "state": state})

    out: dict[int, tuple[list[dict], int, int]] = {}
    for rn, ids in per_round_order.items():
        errs = sum(1 for tid in ids if steps_by_id[tid][1].get("state") == "no")
        total = len(ids)
        steps = [steps_by_id[tid][1] for tid in ids[max(0, total - MAX_STEPS):]]
        out[rn] = (steps, total, errs)
    return out


def is_decision_marker(s: str) -> bool:
    return s in ("APPROVED", "REVISE", "BLOCKED", "CONVERGED", "OPEN", "NEED_USER")


def compute_round_summaries(participants: list[dict], max_round: int) -> list[dict]:
    total = len(participants)
    out = []
    for rn in range(1, max_round + 1):
        counts: dict[str, int] = {}
        responded = 0
        decisions: set[str] = set()
        for p in participants:
            r_opt = next((r for r in p.get("rounds", []) if r.get("round") == rn), None)
            if r_opt:
                st = str(r_opt.get("status") or "DONE").upper()
                if st != "PENDING":
                    responded += 1
                counts[st] = counts.get(st, 0) + 1
                if is_decision_marker(st):
                    decisions.add(st)
        summary = " · ".join(f"{counts[k]} {k}" for k in sorted(counts))
        out.append({"round": rn, "responded": responded, "total": total, "counts": counts, "divided": len(decisions) > 1, "summary": summary})
    return out


def compute_round_summaries_from_last(participants: list[dict], max_round: int) -> list[dict]:
    if max_round == 0:
        return []
    total = len(participants)
    counts: dict[str, int] = {}
    decisions: set[str] = set()
    responded = 0
    for p in participants:
        st = str(p.get("status") or "").upper()
        if not st:
            continue
        if st != "PENDING":
            responded += 1
        counts[st] = counts.get(st, 0) + 1
        if is_decision_marker(st):
            decisions.add(st)
    summary = " · ".join(f"{counts[k]} {k}" for k in sorted(counts))
    return [{"round": max_round, "responded": responded, "total": total, "counts": counts, "divided": len(decisions) > 1, "summary": summary}]


def deterministic_room_outcome(participants: list[dict], has_running: bool) -> str:
    if has_running:
        return "running"
    if not participants:
        return "empty"
    decisions: set[str] = set()
    has_error = False
    for p in participants:
        st = str(p.get("status") or "").upper()
        if is_decision_marker(st):
            decisions.add(st)
        elif st == "ERROR":
            has_error = True
    if len(decisions) > 1:
        return "divided"
    if len(decisions) == 1:
        return next(iter(decisions)).lower()
    return "error" if has_error else "done"


def load_ask_run_rounds(run_dir: Path, seat: str, include_content: bool, round_offset: int) -> dict:
    meta = read_json(run_dir / "meta.json")
    meta = meta if isinstance(meta, dict) else {}
    meta_rounds = meta.get("rounds") if isinstance(meta.get("rounds"), list) else []
    running = is_pid_running(run_dir)
    round_nums_set = set(discover_round_numbers(run_dir))
    for mr in meta_rounds:
        if isinstance(mr, dict) and isinstance(mr.get("round"), int):
            round_nums_set.add(mr["round"])
    round_nums = sorted(round_nums_set)
    last_num = round_nums[-1] if round_nums else 0

    observed_model = meta.get("model") if isinstance(meta.get("model"), str) else None
    is_claude = seat.lower() == "claude"
    claude_rounds: dict[int, tuple[list[dict], int, int]] = {}
    if is_claude:
        cwd = meta.get("cwd") if isinstance(meta.get("cwd"), str) else None
        sid = meta.get("session_id") if isinstance(meta.get("session_id"), str) else None
        if not sid:
            sid = extract_claude_session_id_from_events(run_dir / "r1-events.jsonl")
        if sid:
            tp = find_claude_transcript(cwd, sid)
            if tp:
                claude_rounds = parse_claude_session_steps(tp)

    cum_tracker: dict[object, dict] = {}
    pricing_tbl = load_pricing_table()
    total_usage = _empty_usage()
    total_secs = 0.0
    total_steps = 0
    total_errors = 0
    rounds_out: list[dict] = []

    for rn in round_nums:
        mr = next((x for x in meta_rounds if isinstance(x, dict) and x.get("round") == rn), None)
        events_path = run_dir / f"r{rn}-events.jsonl"
        answer_path = run_dir / f"r{rn}-answer.md"
        brief_path = run_dir / f"r{rn}-brief.md"

        ev_steps, ev_total, ev_model, ev_usage, ev_cost, ev_errs = parse_events(events_path, seat)
        if is_claude and rn in claude_rounds and claude_rounds[rn][0]:
            c_steps, c_total, c_errs = claude_rounds[rn]
            steps = list(c_steps)
            steps_total = c_total
            step_errors = c_errs
            for s in ev_steps:
                if s.get("tool") == "permission_denial":
                    steps_total += 1
                    steps.append({**s, "seq": steps_total})
                    if s.get("state") == "no":
                        step_errors += 1
        else:
            steps, steps_total, step_errors = ev_steps, ev_total, ev_errs

        steps_retained = len(steps)
        steps_truncated = steps_total > steps_retained
        mr_model = mr.get("model") if isinstance(mr, dict) and isinstance(mr.get("model"), str) and mr.get("model") else None
        if ev_model:
            model_source = "observed"
        elif mr_model:
            model_source = "metadata"
        elif observed_model:
            model_source = "inherited"
        else:
            model_source = "unknown"
        round_model = ev_model or mr_model or observed_model
        if round_model:
            observed_model = round_model

        mr_usage = mr.get("usage") if isinstance(mr, dict) and isinstance(mr.get("usage"), dict) else None
        usage_val = mr_usage or ev_usage
        raw_cost = ev_cost if ev_cost is not None else (
            float(mr_usage["cost_usd"]) if mr_usage and isinstance(mr_usage.get("cost_usd"), (int, float)) else None
        )
        ok_flag = mr.get("ok") if isinstance(mr, dict) else None
        raw_nu = normalize_usage(seat, usage_val, raw_cost)
        du = apply_usage_delta(seat, raw_nu, cum_tracker, str(run_dir), ok=(ok_flag is not False))
        est_usd = estimate_usage_usd(seat, round_model, du, pricing_tbl)
        if est_usd is None and du["cost_usd"] is not None:
            est_usd = float(du["cost_usd"])
        pu = {
            "input": du["input"],
            "uncached_input": du["uncached_input"],
            "output": du["output"],
            "cache_read": du["cache_read"],
            "total": du["total"],
            "has_tokens": du["has_tokens"],
            "cost_usd": du["cost_usd"],
            "estimated_usd": est_usd,
        }
        _add_usage(total_usage, pu)

        secs = float(mr.get("seconds") or 0.0) if isinstance(mr, dict) else 0.0
        total_secs += secs
        total_steps += steps_total
        total_errors += step_errors

        is_round_running = running and rn == last_num and mr is None
        ok = mr.get("ok") if isinstance(mr, dict) else None
        err = mr.get("error") if isinstance(mr, dict) else None
        warn = mr.get("warning") if isinstance(mr, dict) else None
        mr_verdict = mr.get("verdict") if isinstance(mr, dict) else None

        if answer_path.is_file():
            ans_text, ans_trunc = read_text_bounded(answer_path, MAX_TEXT_BYTES) if include_content else read_text_tail(answer_path, TAIL_MARKER_BYTES)
        else:
            ans_text, ans_trunc = "", False
        marker_src = read_text_tail(answer_path, TAIL_MARKER_BYTES)[0] if (include_content and ans_trunc) else ans_text
        brief_text, brief_trunc = read_text_bounded(brief_path, MAX_TEXT_BYTES) if (include_content and brief_path.is_file()) else ("", False)

        prop_t, status_t, verdict_t = parse_trailing_markers(marker_src)
        verdict = mr_verdict or verdict_t
        if is_round_running:
            display_status = "RUNNING"
        elif ok is False:
            display_status = "ERROR"
        elif status_t:
            display_status = status_t
        elif verdict:
            display_status = verdict
        elif ok is True or marker_src.strip():
            display_status = "DONE"
        else:
            display_status = "PENDING"

        ts = max(mtime_secs(answer_path), mtime_secs(events_path), mtime_secs(brief_path))
        r_obj = {
            "round": round_offset + rn,
            "local_round": rn,
            "status": display_status,
            "ok": ok,
            "running": is_round_running,
            "model": round_model,
            "model_source": model_source,
            "seconds": secs,
            "tokens": _tokens_view(pu),
            "has_tokens": pu["has_tokens"],
            "cost_usd": pu["cost_usd"],
            "estimated_usd": pu.get("estimated_usd"),
            "proposal": prop_t,
            "verdict": verdict,
            "warning": warn,
            "error": err,
            "when": mr.get("when") if isinstance(mr, dict) else None,
            "ts": ts,
            "steps_count": steps_total,
            "steps_total": steps_total,
            "steps_retained": steps_retained,
            "steps_truncated": steps_truncated,
            "error_steps": step_errors,
            "latest_step": steps[-1] if steps else None,
            "steps": steps,
            "run_dir": str(run_dir),
        }
        if include_content:
            r_obj["answer"] = ans_text
            r_obj["answer_truncated"] = ans_trunc
            r_obj["brief"] = brief_text
            r_obj["brief_truncated"] = brief_trunc
        rounds_out.append(r_obj)

    last_r = rounds_out[-1] if rounds_out else {}
    return {
        "rounds": rounds_out,
        "observed_model": observed_model,
        "usage": total_usage,
        "seconds": total_secs,
        "steps_total": total_steps,
        "error_steps": total_errors,
        "running": running,
        "last_status": last_r.get("status"),
        "last_proposal": last_r.get("proposal"),
        "last_verdict": last_r.get("verdict"),
        "last_error": last_r.get("error"),
        "last_warning": last_r.get("warning"),
    }


def _sort_activity(stream: list[dict]) -> tuple[list[dict], int, bool]:
    total = len(stream)
    stream.sort(key=lambda a: (int(a.get("round") or 0), str(a.get("seat_code") or ""), int(a.get("seq") or 0)))
    truncated = len(stream) > MAX_ACTIVITY_STREAM
    if truncated:
        stream = stream[-MAX_ACTIVITY_STREAM:]
    return stream, total, truncated


def load_roundtable(rt_dir: Path, include_content: bool) -> dict | None:
    spec = read_json(rt_dir / "spec.json")
    if not isinstance(spec, dict):
        return None
    dir_name = rt_dir.name
    result = read_json(rt_dir / "result.json")
    result = result if isinstance(result, dict) else {}
    state_blob = read_json(rt_dir / "state.json")
    state_blob = state_blob if isinstance(state_blob, dict) else {}
    hist_list = result.get("round_history") if isinstance(result.get("round_history"), list) else (
        state_blob.get("history") if isinstance(state_blob.get("history"), list) else []
    )
    logical_rounds_by_seat: dict[str, list[dict]] = {}
    for h in hist_list:
        if not isinstance(h, dict):
            continue
        rnum = int(h.get("round") or 0)
        smap = h.get("seats") if isinstance(h.get("seats"), dict) else {}
        for hsid, hr in smap.items():
            if rnum > 0 and isinstance(hr, dict):
                logical_rounds_by_seat.setdefault(hsid, []).append({**hr, "logical_round": rnum})

    topic = spec.get("topic") or dir_name
    effective_room = spec.get("effective_room") or result.get("effective_room") or spec.get("room") or slugify(dir_name)
    max_rounds = int(spec.get("max_rounds") or 5)
    outcome = str(result.get("outcome") or "running")
    degraded = bool(result.get("degraded"))
    dropped_seats = result.get("dropped_seats") if isinstance(result.get("dropped_seats"), list) else []
    dropped_ids = {d.get("id") for d in dropped_seats if isinstance(d, dict) and isinstance(d.get("id"), str)}
    res_seats = result.get("seats") if isinstance(result.get("seats"), list) else []
    seats_spec = spec.get("seats") if isinstance(spec.get("seats"), list) else []

    code_counts: dict[str, int] = {}
    participants: list[dict] = []
    activity_stream: list[dict] = []
    total_usage = _empty_usage()
    cost_reported_seats = 0
    max_round_seen = 0
    working_labels: list[str] = []
    changed_ts = max(
        mtime_secs(rt_dir / "spec.json"),
        mtime_secs(rt_dir / "result.json"),
        mtime_secs(rt_dir / "transcript.md"),
        mtime_secs(rt_dir / "report.md"),
        mtime_secs(rt_dir / "events.jsonl"),
        mtime_secs(rt_dir / "cancel.flag"),
        mtime_secs(rt_dir / "context" / "evidence_ledger.json"),
    )

    for seat_obj in seats_spec:
        if not isinstance(seat_obj, dict):
            continue
        sid = str(seat_obj.get("id") or "")
        role = str(seat_obj.get("role") or sid)
        provider = str(seat_obj.get("provider") or "gemini")
        mandate = str(seat_obj.get("mandate") or "")
        seat_code = next_seat_code(code_counts, provider)

        seat_root = rt_dir / "seats" / sid
        attempt_dirs: list[Path] = []
        if seat_root.is_dir():
            attempts = []
            for e in seat_root.iterdir():
                if e.is_dir() and e.name.startswith("a") and e.name[1:].isdigit():
                    attempts.append((int(e.name[1:]), e))
            attempts.sort(key=lambda x: x[0])
            attempt_dirs = [p for _, p in attempts]
            if not attempt_dirs and ((seat_root / "meta.json").is_file() or (seat_root / "r1-brief.md").is_file()):
                attempt_dirs = [seat_root]

        all_rounds: list[dict] = []
        round_offset = 0
        obs_model: str | None = None
        p_usage = _empty_usage()
        p_secs = 0.0
        p_steps = 0
        p_errors = 0
        p_running = False
        p_status = p_proposal = p_verdict = p_error = p_warning = None

        for ad in attempt_dirs:
            changed_ts = max(changed_ts, mtime_secs(ad / "meta.json"), mtime_secs(ad))
            data = load_ask_run_rounds(ad, provider, include_content, round_offset)
            if data["rounds"]:
                last_r = int(data["rounds"][-1]["round"])
                round_offset = last_r
                max_round_seen = max(max_round_seen, last_r)
            if data["observed_model"]:
                obs_model = data["observed_model"]
            _add_usage(p_usage, data["usage"])
            p_secs += data["seconds"]
            p_steps += data["steps_total"]
            p_errors += data["error_steps"]
            p_running = p_running or data["running"]
            p_status = data["last_status"]
            p_proposal = data["last_proposal"]
            p_verdict = data["last_verdict"]
            p_error = data["last_error"]
            p_warning = data["last_warning"]

            for r in data["rounds"]:
                changed_ts = max(changed_ts, float(r.get("ts") or 0.0))
                if include_content:
                    rnum = r.get("round") or 0
                    for idx, step in enumerate(r.get("steps") or [], 1):
                        activity_stream.append({
                            "participant_id": sid,
                            "seat_code": seat_code,
                            "label": role,
                            "provider": provider,
                            "round": rnum,
                            "seq": step.get("seq") or idx,
                            "ts": r.get("ts") or 0.0,
                            "kind": step.get("kind"),
                            "tool": step.get("tool"),
                            "text": step.get("text"),
                            "state": step.get("state"),
                            "exit_code": step.get("exit_code"),
                        })
                all_rounds.append(r)

        # Align rounds against state/result logical round numbers when slept rounds exist
        logical_entries = logical_rounds_by_seat.get(sid) or []
        if logical_entries:
            active_logical = [e for e in logical_entries if not e.get("skipped_sleep")]
            slept_logical = [e for e in logical_entries if e.get("skipped_sleep")]
            if len(active_logical) == len(all_rounds) and slept_logical:
                aligned_rounds: list[dict] = []
                for idx_r, r_item in enumerate(all_rounds):
                    r_copy = {**r_item, "round": active_logical[idx_r]["logical_round"]}
                    aligned_rounds.append(r_copy)
                for sl in slept_logical:
                    aligned_rounds.append({
                        "round": sl["logical_round"],
                        "local_round": sl["logical_round"],
                        "status": "TOKEN_CAPPED" if sl.get("token_capped") else "SLEEPING",
                        "ok": bool(sl.get("ok")),
                        "running": False,
                        "skipped_sleep": True,
                        "token_capped": bool(sl.get("token_capped")),
                        "model": sl.get("model"),
                        "seconds": 0.0,
                        "tokens": _tokens_view(None),
                        "has_tokens": False,
                        "cost_usd": None,
                        "proposal": sl.get("proposal"),
                        "steps_count": 0,
                        "steps_total": 0,
                        "steps": [],
                    })
                aligned_rounds.sort(key=lambda x: int(x.get("round") or 0))
                all_rounds = aligned_rounds
                max_round_seen = max(max_round_seen, int(all_rounds[-1]["round"]))
                if include_content:
                    lr_map = {idx_r + 1: active_logical[idx_r]["logical_round"] for idx_r in range(len(active_logical))}
                    for act in activity_stream:
                        if act.get("participant_id") == sid and act.get("round") in lr_map:
                            act["round"] = lr_map[act["round"]]

        res_seat = next((rs for rs in res_seats if isinstance(rs, dict) and rs.get("id") == sid), None)
        dropped = sid in dropped_ids
        if p_running:
            final_status = "RUNNING"
            working_labels.append(seat_code)
        elif dropped:
            final_status = "DROPPED"
        elif res_seat and res_seat.get("status"):
            final_status = str(res_seat["status"])
        elif p_status:
            final_status = p_status
        elif p_verdict:
            final_status = p_verdict
        else:
            final_status = "PENDING"

        if p_usage["cost_usd"] is not None:
            cost_reported_seats += 1
        _add_usage(total_usage, p_usage)

        participants.append({
            "id": sid,
            "seat_code": seat_code,
            "label": role,
            "label_source": "role",
            "provider": provider,
            "mandate": mandate,
            "model": (res_seat.get("model") if res_seat else None) or obs_model,
            "status": final_status,
            "dropped": dropped,
            "running": p_running,
            "rounds_completed": len(all_rounds),
            "seconds": p_secs,
            "steps_count": p_steps,
            "steps_total": p_steps,
            "error_steps": p_errors,
            "latest_step": all_rounds[-1].get("latest_step") if all_rounds else None,
            "tokens": _tokens_view(p_usage),
            "has_tokens": p_usage["has_tokens"],
            "cost_usd": p_usage["cost_usd"],
            "estimated_usd": p_usage.get("estimated_usd"),
            "proposal": (res_seat.get("proposal") if res_seat else None) or p_proposal,
            "verdict": p_verdict,
            "error": (res_seat.get("error") if res_seat else None) or p_error,
            "warning": (res_seat.get("warning") if res_seat else None) or p_warning,
            "rounds": all_rounds if include_content else [],
        })

    council_home = rt_dir.parent.parent
    room_dir = council_home / "rooms" / effective_room
    user_notes = [{"text": s, "seen": True, "at": changed_ts} for s in (result.get("user_notes") or []) if isinstance(s, str)]
    host_messages: list[dict] = []
    if include_content and room_dir.is_dir():
        seen_texts = {n["text"] for n in user_notes}
        for n in read_room_notes(room_dir):
            if n["text"] not in seen_texts:
                user_notes.append(n)
                seen_texts.add(n["text"])
        host_messages = read_host_messages(room_dir)

    activity_stream, activity_total, activity_truncated = _sort_activity(activity_stream) if include_content else ([], 0, False)
    rounds_completed = int(result.get("rounds_completed") or max_round_seen)
    round_summaries = (
        compute_round_summaries(participants, max(max_round_seen, rounds_completed))
        if include_content
        else compute_round_summaries_from_last(participants, max(max_round_seen, rounds_completed))
    )

    lease_alive = False
    lock_file = rt_dir / "session.lock"
    if lock_file.is_file():
        try:
            lpid = int((json.loads(lock_file.read_text(encoding="utf-8")) or {}).get("pid") or 0)
            lease_alive = process_is_alive(lpid)
        except (OSError, ValueError, TypeError):
            lease_alive = False

    if working_labels or lease_alive:
        eff_outcome = "running"
    elif (rt_dir / "cancel.flag").is_file() and outcome == "running":
        eff_outcome = "cancelled"
    elif not result and state_blob:
        eff_outcome = "prepared" if (state_blob.get("prepared") and not hist_list) else "interrupted"
    else:
        eff_outcome = outcome

    obj = {
        "id": f"rt:{dir_name}",
        "kind": "roundtable",
        "name": dir_name,
        "session_dir": str(rt_dir),
        "lease_active": lease_alive,
        "title": topic,
        "subtitle": "",
        "room_id": effective_room,
        "host": spec.get("host"),
        "cwd": spec.get("cwd"),
        "outcome": eff_outcome,
        "outcome_reason": result.get("outcome_reason"),
        "degraded": degraded,
        "dropped_seats": dropped_seats,
        "rounds_completed": rounds_completed,
        "max_rounds": max_rounds,
        "round_summaries": round_summaries,
        "working": working_labels,
        "live": bool(working_labels) or lease_alive,
        "changed_ts": changed_ts,
        "tokens": _tokens_view(total_usage),
        "has_cost": total_usage["cost_usd"] is not None,
        "cost_usd": total_usage["cost_usd"] or 0.0,
        "has_estimated_cost": total_usage.get("estimated_usd") is not None,
        "estimated_usd": total_usage.get("estimated_usd") or 0.0,
        "cost_reported_seats": cost_reported_seats,
        "participants_count": len(participants),
        "participants": participants,
    }
    if include_content:
        trans_text, trans_trunc = (
            read_text_bounded(rt_dir / "transcript.md", MAX_TEXT_BYTES)
            if (rt_dir / "transcript.md").is_file()
            else ("", False)
        )
        rep_text, rep_trunc = (
            read_text_bounded(rt_dir / "report.md", MAX_TEXT_BYTES)
            if (rt_dir / "report.md").is_file()
            else ("", False)
        )
        ev_ledger = read_json(rt_dir / "context" / "evidence_ledger.json")
        ev_rej = read_json(rt_dir / "context" / "evidence_rejections.json")
        rt_events: list[dict] = []
        ev_jsonl = rt_dir / "events.jsonl"
        if ev_jsonl.is_file():
            try:
                for ln in ev_jsonl.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]:
                    ln_s = ln.strip()
                    if ln_s.startswith("{"):
                        rt_events.append(json.loads(ln_s))
            except (OSError, ValueError):
                pass
        obj.update({
            "problem": spec.get("problem") or "",
            "transcript": trans_text,
            "transcript_truncated": trans_trunc,
            "report": rep_text,
            "report_truncated": rep_trunc,
            "synthesis": result.get("synthesis"),
            "open_objections": (result.get("synthesis") or {}).get("open_objections") or [],
            "evidence_ledger": ev_ledger if isinstance(ev_ledger, list) else [],
            "evidence_rejections": ev_rej if isinstance(ev_rej, list) else [],
            "events": rt_events,
            "activity_stream": activity_stream,
            "activity_total": activity_total,
            "activity_truncated": activity_truncated,
            "activity_ordering": "by_round_seq",
            "host_messages": host_messages,
            "user_notes": user_notes,
        })
    return obj


def collect_room_run_dirs(council_home: Path, room_dir: Path) -> list[Path]:
    dirs: list[Path] = []
    seen: set[Path] = set()
    runs_ptr = room_dir / "runs"
    if runs_ptr.is_dir():
        for ptr in sorted(runs_ptr.glob("*.txt")):
            try:
                raw = ptr.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            canon = safe_under(council_home, Path(raw))
            if canon and canon.is_dir() and canon not in seen:
                seen.add(canon)
                dirs.append(canon)
    return dirs


def load_council_room(council_home: Path, room_dir: Path, include_content: bool) -> dict | None:
    room_name = room_dir.name
    about = read_json(room_dir / "room.json")
    about = about if isinstance(about, dict) else {}
    run_dirs = collect_room_run_dirs(council_home, room_dir)
    changed_ts = max(mtime_secs(room_dir / "room.json"), mtime_secs(room_dir))

    code_counts: dict[str, int] = {}
    participants: list[dict] = []
    activity_stream: list[dict] = []
    total_usage = _empty_usage()
    cost_reported_seats = 0
    max_round_seen = 0
    working_labels: list[str] = []
    first_brief_title = ""

    for rd in run_dirs:
        folder_name = rd.name
        changed_ts = max(changed_ts, mtime_secs(rd), mtime_secs(rd / "meta.json"))
        if (rd / "meta.json").is_file():
            meta = read_json(rd / "meta.json")
            meta = meta if isinstance(meta, dict) else {}
            provider = str(meta.get("seat") or "gemini")
            seat_code = next_seat_code(code_counts, provider)
            label = derive_run_label(folder_name, provider)
            if not first_brief_title:
                first_brief_title = first_heading_title(rd / "r1-brief.md")
            data = load_ask_run_rounds(rd, provider, include_content, 0)
            if data["rounds"]:
                max_round_seen = max(max_round_seen, int(data["rounds"][-1]["round"]))
            for r in data["rounds"]:
                changed_ts = max(changed_ts, float(r.get("ts") or 0.0))
                if include_content:
                    rnum = r.get("round") or 0
                    for idx, step in enumerate(r.get("steps") or [], 1):
                        activity_stream.append({
                            "participant_id": folder_name,
                            "seat_code": seat_code,
                            "label": label,
                            "provider": provider,
                            "round": rnum,
                            "seq": step.get("seq") or idx,
                            "ts": r.get("ts") or 0.0,
                            "kind": step.get("kind"),
                            "tool": step.get("tool"),
                            "text": step.get("text"),
                            "state": step.get("state"),
                            "exit_code": step.get("exit_code"),
                        })
            if data["running"]:
                working_labels.append(seat_code)
                status = "RUNNING"
            else:
                status = data["last_status"] or "PENDING"
            if data["usage"]["cost_usd"] is not None:
                cost_reported_seats += 1
            _add_usage(total_usage, data["usage"])
            u = data["usage"]
            participants.append({
                "id": folder_name,
                "seat_code": seat_code,
                "label": label,
                "label_source": "run_dir",
                "provider": provider,
                "mandate": "",
                "model": data["observed_model"],
                "status": status,
                "dropped": False,
                "running": data["running"],
                "rounds_completed": len(data["rounds"]),
                "seconds": data["seconds"],
                "steps_count": data["steps_total"],
                "steps_total": data["steps_total"],
                "error_steps": data["error_steps"],
                "latest_step": data["rounds"][-1].get("latest_step") if data["rounds"] else None,
                "tokens": _tokens_view(u),
                "has_tokens": u["has_tokens"],
                "cost_usd": u["cost_usd"],
                "proposal": data["last_proposal"],
                "verdict": data["last_verdict"],
                "error": data["last_error"],
                "warning": data["last_warning"],
                "rounds": data["rounds"] if include_content else [],
            })
        else:
            watch = read_json(rd / "watch.json")
            res = read_json(rd / "result.json")
            if not isinstance(watch, dict) and not isinstance(res, dict):
                continue
            watch = watch if isinstance(watch, dict) else {}
            res = res if isinstance(res, dict) else {}
            provider = str(res.get("provider") or watch.get("seat") or "gemini")
            seat_code = next_seat_code(code_counts, provider)
            mode = str(res.get("mode") or watch.get("mode") or "review")
            label = f"loop-{mode} ({provider})"
            running = is_pid_running(rd)
            if running:
                working_labels.append(seat_code)
            if not first_brief_title:
                first_brief_title = first_heading_title(rd / "prompt.txt")
            obs_models = res.get("observed_models")
            model = (obs_models[0] if isinstance(obs_models, list) and obs_models else None) or res.get("model")
            status = "RUNNING" if running else str(res.get("verdict") or res.get("status") or "DONE").upper()
            pu = extract_tokens_and_cost(provider, res.get("usage"), res.get("total_cost_usd"))
            if pu["cost_usd"] is not None:
                cost_reported_seats += 1
            _add_usage(total_usage, pu)
            prompt_text, prompt_trunc = read_text_bounded(rd / "prompt.txt", MAX_TEXT_BYTES) if include_content else ("", False)
            summary_text = ""
            if include_content:
                summary_text = res.get("summary") or (res.get("review") or {}).get("summary") or json.dumps(res, indent=2)
            r_ts = max(mtime_secs(rd / "result.json"), mtime_secs(rd / "watch.json"))
            changed_ts = max(changed_ts, r_ts)
            max_round_seen = max(max_round_seen, 1)
            round_entry = {
                "round": 1,
                "local_round": 1,
                "status": status,
                "ok": res.get("status") == "ok",
                "running": running,
                "model": model,
                "model_source": "observed" if model else "unknown",
                "seconds": 0.0,
                "tokens": _tokens_view(pu),
                "has_tokens": pu["has_tokens"],
                "cost_usd": pu["cost_usd"],
                "proposal": None,
                "verdict": res.get("verdict"),
                "ts": r_ts,
                "steps_count": 0,
                "steps_total": 0,
                "steps_retained": 0,
                "steps_truncated": False,
                "error_steps": 0,
                "steps": [],
                "answer": summary_text,
                "answer_truncated": False,
                "brief": prompt_text,
                "brief_truncated": prompt_trunc,
                "run_dir": str(rd),
            }
            participants.append({
                "id": folder_name,
                "seat_code": seat_code,
                "label": label,
                "label_source": "loop",
                "provider": provider,
                "mandate": f"Loop {mode}",
                "model": model,
                "status": status,
                "dropped": False,
                "running": running,
                "rounds_completed": 1,
                "seconds": 0.0,
                "steps_count": 0,
                "steps_total": 0,
                "error_steps": 0,
                "latest_step": None,
                "tokens": _tokens_view(pu),
                "has_tokens": pu["has_tokens"],
                "cost_usd": pu["cost_usd"],
                "proposal": None,
                "verdict": res.get("verdict"),
                "rounds": [round_entry] if include_content else [],
            })

    user_notes = read_room_notes(room_dir)
    for n in user_notes:
        changed_ts = max(changed_ts, float(n.get("at") or 0.0))
    host_messages = read_host_messages(room_dir) if include_content else []
    for h in host_messages:
        changed_ts = max(changed_ts, float(h.get("at") or 0.0))

    activity_stream, activity_total, activity_truncated = _sort_activity(activity_stream) if include_content else ([], 0, False)
    round_summaries = compute_round_summaries(participants, max_round_seen) if include_content else compute_round_summaries_from_last(participants, max_round_seen)
    outcome = deterministic_room_outcome(participants, bool(working_labels))
    display_name = str(about.get("name") or room_name)
    if len(participants) > 1:
        title, subtitle = display_name, first_brief_title
    elif first_brief_title:
        title, subtitle = first_brief_title, ""
    else:
        title, subtitle = display_name, ""

    obj = {
        "id": f"room:{room_name}",
        "kind": "council",
        "name": display_name,
        "title": title,
        "subtitle": subtitle,
        "room_id": room_name,
        "host": about.get("host"),
        "outcome": outcome,
        "degraded": False,
        "dropped_seats": [],
        "rounds_completed": max_round_seen,
        "max_rounds": max_round_seen,
        "round_summaries": round_summaries,
        "working": working_labels,
        "live": bool(working_labels),
        "changed_ts": changed_ts,
        "tokens": _tokens_view(total_usage),
        "has_cost": total_usage["cost_usd"] is not None,
        "cost_usd": total_usage["cost_usd"] or 0.0,
        "has_estimated_cost": total_usage.get("estimated_usd") is not None,
        "estimated_usd": total_usage.get("estimated_usd") or 0.0,
        "cost_reported_seats": cost_reported_seats,
        "participants_count": len(participants),
        "participants": participants,
    }
    if include_content:
        obj.update({
            "activity_stream": activity_stream,
            "activity_total": activity_total,
            "activity_truncated": activity_truncated,
            "activity_ordering": "by_round_seq",
            "host_messages": host_messages,
            "user_notes": user_notes,
        })
    return obj


def list_council_sessions(home: Path) -> dict:
    sessions: list[dict] = []
    owned_rooms: set[str] = set()

    rt_root = home / "roundtables"
    if rt_root.is_dir():
        for p in rt_root.iterdir():
            if p.is_dir():
                s = load_roundtable(p, False)
                if s:
                    if s.get("room_id"):
                        rid = str(s["room_id"])
                        owned_rooms.add(rid)
                        owned_rooms.add(slugify(rid))
                    sessions.append(s)

    rooms_root = home / "rooms"
    if rooms_root.is_dir():
        for p in rooms_root.iterdir():
            if p.is_dir() and p.name not in owned_rooms:
                run_dirs = collect_room_run_dirs(home, p)
                if run_dirs and all(safe_under(rt_root, rd) is not None for rd in run_dirs):
                    continue
                s = load_council_room(home, p, False)
                if s:
                    sessions.append(s)

    sessions.sort(key=lambda s: (1 if s.get("live") else 0, float(s.get("changed_ts") or 0.0)), reverse=True)
    sessions = sessions[:MAX_SESSIONS]

    return {
        "council_home": str(home),
        "kpis": {
            "total_sessions": len(sessions),
            "live_sessions": sum(1 for s in sessions if s.get("live")),
            "active_agents": sum(len(s.get("working") or []) for s in sessions),
            "total_tokens": sum(int((s.get("tokens") or {}).get("total") or 0) for s in sessions),
            "total_cost_usd": sum(float(s.get("cost_usd") or 0.0) for s in sessions),
            "total_estimated_usd": round(sum(float(s.get("estimated_usd") or 0.0) for s in sessions), 6),
            "cost_reported_seats": sum(int(s.get("cost_reported_seats") or 0) for s in sessions),
            "total_participants": sum(int(s.get("participants_count") or 0) for s in sessions),
        },
        "sessions": sessions,
    }


def resolve_session_target(home: Path, session_id: str) -> tuple[str, Path, str]:
    if ":" not in session_id:
        raise ValueError("Invalid session id (expected rt:<name> or room:<name>)")
    kind, raw_name = session_id.split(":", 1)
    if not is_safe_segment(raw_name):
        raise ValueError("Invalid session name")
    if kind == "rt":
        root = home / "roundtables"
        d = safe_under(root, root / raw_name)
        if not d or not d.is_dir():
            raise LookupError("Roundtable session not found")
        spec = read_json(d / "spec.json")
        if not isinstance(spec, dict):
            raise LookupError("Roundtable spec.json missing")
        room_id = str(spec.get("effective_room") or spec.get("room") or slugify(raw_name))
        return "rt", d, room_id
    if kind == "room":
        root = home / "rooms"
        d = safe_under(root, root / raw_name)
        if not d or not d.is_dir():
            raise LookupError("Council room not found")
        return "room", d, raw_name
    raise ValueError("Unknown session kind")


def get_council_session(home: Path, session_id: str) -> dict:
    kind, d, _ = resolve_session_target(home, session_id)
    res = load_roundtable(d, True) if kind == "rt" else load_council_room(home, d, True)
    if res is None:
        raise LookupError("Session could not be loaded")
    return res


def post_council_note(home: Path, session_id: str, text: str) -> dict:
    trimmed = text.strip()
    if not trimmed:
        raise ValueError("Note text cannot be empty")
    _, _, room_id = resolve_session_target(home, session_id)
    safe_room = slugify(room_id)
    if not is_safe_segment(safe_room):
        raise ValueError("Invalid room id")
    inbox = home / "rooms" / safe_room / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:19]
    name = f"{ts}-{secrets.token_hex(2)}.md"
    tmp = inbox / f".{name}.tmp"
    tmp.write_text(truncate_chars(trimmed, MAX_NOTE_CHARS) + "\n", encoding="utf-8")
    os.replace(tmp, inbox / name)
    return {"ok": True, "room": safe_room, "name": name}


def stop_council_session(home: Path, session_id: str) -> dict:
    kind, d, _ = resolve_session_target(home, session_id)
    if kind == "room":
        run_dirs = collect_room_run_dirs(home, d)
    else:
        try:
            atomic_write_text(d / "cancel.flag", f"{time.time()}\n")
        except OSError:
            pass
        run_dirs = []
        seats_root = d / "seats"
        if seats_root.is_dir():
            for sp in seats_root.iterdir():
                if not sp.is_dir():
                    continue
                if (sp / "round.lock").is_file():
                    run_dirs.append(sp)
                for se in sp.iterdir():
                    if se.is_dir() and (se / "round.lock").is_file():
                        run_dirs.append(se)

    stopped = 0
    trouble: list[str] = []
    for rd in run_dirs:
        if not is_pid_running(rd):
            continue
        pid = read_lock_pid(rd)
        if pid is None:
            continue
        try:
            if os.name == "nt":
                if not terminate_windows_process_tree(pid):
                    trouble.append(f"Could not confirm process tree termination for PID {pid}")
                    continue
            elif hasattr(os, "getpgid") and hasattr(os, "killpg"):
                if os.getpgid(pid) != pid:
                    trouble.append(f"Refused to stop PID {pid}: not a process group leader")
                    continue
                os.killpg(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
            stopped += 1
        except OSError as exc:
            trouble.append(f"SIGTERM failed for PID {pid}: {exc}")

    lease_alive = False
    if kind != "room":
        lock_file = d / "session.lock"
        if lock_file.is_file():
            try:
                lpid = int((json.loads(lock_file.read_text(encoding="utf-8")) or {}).get("pid") or 0)
                lease_alive = process_is_alive(lpid)
            except (OSError, ValueError, TypeError):
                lease_alive = False

    return {"ok": (stopped > 0 or lease_alive) and not trouble, "stopped": stopped, "lease_active": lease_alive, "detail": "; ".join(trouble)}


def make_handler(council_home: Path, bound_port_holder: list[int]):
    static_files = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/index.html": ("index.html", "text/html; charset=utf-8"),
        "/ui/theme.css": ("theme.css", "text/css; charset=utf-8"),
        "/ui/hub_shim.js": ("hub_shim.js", "application/javascript; charset=utf-8"),
        "/ui/council.js": ("council.js", "application/javascript; charset=utf-8"),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

        def _check_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            parsed = urlparse(origin)
            return parsed.hostname in ("127.0.0.1", "localhost") and parsed.port == bound_port_holder[0]

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path in static_files:
                fname, ctype = static_files[path]
                target = ASSETS_DIR / fname
                try:
                    data = target.read_bytes()
                except OSError:
                    self._send_json(404, {"error": f"Missing UI asset: {fname}"})
                    return
                self._send(200, data, ctype)
                return

            if path in ("/api/council/sessions", "/api/council/sessions/"):
                self._send_json(200, list_council_sessions(council_home))
                return

            if path in ("/api/council/session", "/api/council/session/"):
                qs = parse_qs(parsed.query)
                sid = (qs.get("id") or [""])[0]
                if not sid:
                    self._send_json(400, {"error": "Missing id query parameter"})
                    return
                try:
                    self._send_json(200, get_council_session(council_home, sid))
                except LookupError as exc:
                    self._send_json(404, {"error": str(exc)})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if not self._check_origin():
                self._send_json(403, {"error": "Cross-origin POST rejected"})
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path not in ("/api/council/note", "/api/council/stop"):
                self._send_json(404, {"error": "Endpoint not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return
            if length <= 0 or length > 65_536:
                self._send_json(400, {"error": "Request body empty or too large"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self._send_json(400, {"error": "Invalid JSON body"})
                return
            if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not body["id"]:
                self._send_json(400, {"error": "id is required"})
                return
            sid = body["id"]
            try:
                if path == "/api/council/note":
                    out = post_council_note(council_home, sid, str(body.get("text") or ""))
                else:
                    out = stop_council_session(council_home, sid)
                self._send_json(200, out)
            except LookupError as exc:
                self._send_json(404, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Standalone Roundtable & Council Trace web UI.")
    ap.add_argument("--port", type=int, default=8766, help="Port on 127.0.0.1 (0 picks a free port; default 8766).")
    ap.add_argument("--home", help="Override ~/.council directory.")
    ap.add_argument("--no-open", action="store_true", help="Do not automatically open the browser.")
    args = ap.parse_args(argv)

    council_home = resolve_council_home(args.home)
    port_holder = [0]
    handler = make_handler(council_home, port_holder)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    except OSError:
        if args.port != 0:
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        else:
            raise

    port = server.server_address[1]
    port_holder[0] = port
    url = f"http://127.0.0.1:{port}/"
    print(f"Roundtable & Council Trace UI listening on {url} (reading {council_home})", flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
