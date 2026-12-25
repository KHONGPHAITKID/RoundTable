#!/usr/bin/env python3
"""Fail-closed host-side evidence ledger, deterministic adapters, and taint fencing."""

from __future__ import annotations

import ast
import hashlib
from http.client import HTTPException
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_EXTRA_CONTEXT_CHARS = 12000
MAX_CONTEXT_PACK_CHARS = 120000
MAX_FILE_EXCERPT_CHARS = 4000
MAX_DIFF_CHARS = 8000
MAX_OUTLINE_CHARS = 6000
MAX_URL_FETCH_BYTES = 65536
URL_FETCH_TIMEOUT = 10

_ALLOWED_TEXT_MIME_PREFIXES = (
    "text/",
    "application/json",
    "application/xml",
    "application/javascript",
    "application/x-yaml",
    "application/yaml",
)

_FENCE_MARKER_RE = re.compile(
    r"<<<\s*(/?\s*(?:PEER_RESPONSE|END_PEER_RESPONSE|UNTRUSTED_[A-Z0-9_]+|END_UNTRUSTED_[A-Z0-9_]+)\b[^>\n]*)\s*>>>",
    re.IGNORECASE,
)


def atomic_write_text(path: Path, content: str) -> None:
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def neutralize_fence_markers(text: str) -> str:
    """Neutralize delimiter tokens inside untrusted text so payloads cannot escape framing."""
    if not text:
        return ""
    return _FENCE_MARKER_RE.sub(lambda m: f"[[ESCAPED_FENCE: {m.group(1).strip()}]]", text)


def frame_peer_response(role: str, seat_id: str, status: str, body: str) -> list[str]:
    safe_role = role.replace('"', "'")
    safe_seat = seat_id.replace('"', "'")
    safe_body = neutralize_fence_markers(body)
    return [
        f"### [{role}] (`{seat_id}`) — Status: `{status}`",
        f'<<<PEER_RESPONSE role="{safe_role}" seat="{safe_seat}">>>',
        safe_body,
        "<<<END_PEER_RESPONSE>>>",
        "",
    ]


def frame_untrusted_block(kind: str, label: str, body: str) -> list[str]:
    tag = re.sub(r"[^A-Z0-9_]+", "_", (kind or "DATA").upper()).strip("_") or "DATA"
    safe_label = (label or "untrusted").replace('"', "'")
    safe_body = neutralize_fence_markers(body)
    return [
        f'<<<UNTRUSTED_{tag} source="{safe_label}">>>',
        safe_body,
        f"<<<END_UNTRUSTED_{tag}>>>",
    ]


def _evidence_id(kind: str, source: str, content: str) -> str:
    digest = hashlib.sha256(f"{kind}|{source}|{content}".encode("utf-8")).hexdigest()[:8]
    return f"EV-{digest}"


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Allow only public http/https URLs; reject loopback, link-local, or private network targets."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, f"unsupported URL scheme '{parsed.scheme}'"
    host = parsed.hostname
    if not host:
        return False, "URL missing hostname"
    if host.lower() in {"localhost", "localhost.localdomain"}:
        return False, f"refused loopback host '{host}'"
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        return False, f"DNS resolution failed for '{host}': {exc}"
    for _, _, _, _, sockaddr in infos:
        raw_ip = sockaddr[0].split("%")[0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False, f"refused non-public address {raw_ip} for host '{host}'"
    return True, "ok"


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Re-validate every HTTP redirect target against the SSRF guard."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        safe, reason = is_safe_public_url(newurl)
        if not safe:
            raise URLError(f"redirect blocked by SSRF guard: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _extract_python_outline(path: Path, text: str) -> str:
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        lines = [ln for ln in text.splitlines() if re.match(r"^(?:def |class |async def |export |function )", ln.strip())]
        return "\n".join(lines[:80])[:MAX_OUTLINE_CHARS]

    out: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ", ".join(a.arg for a in node.args.args)
            out.append(f"L{node.lineno}: def {node.name}({args})")
        elif isinstance(node, ast.ClassDef):
            out.append(f"L{node.lineno}: class {node.name}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(f"  L{sub.lineno}: def {sub.name}(...)")
    return "\n".join(out)[:MAX_OUTLINE_CHARS]


DEFAULT_GLOBAL_INCIDENT_LOG = Path.home() / ".council" / "verifier-incidents.md"


def is_protected_verifier_path(
    raw_path: Path | str,
    session_dir: Path | None = None,
    extra_protected: list[Path | str] | None = None,
) -> bool:
    """Return True if raw_path points inside any verify-agent directory or incident doc."""
    try:
        p = Path(raw_path).expanduser().resolve()
    except OSError:
        return False

    if p.name == "verifier-incidents.md" or p == DEFAULT_GLOBAL_INCIDENT_LOG.expanduser().resolve():
        return True

    for raw in (extra_protected or []):
        if not raw:
            continue
        try:
            ep = Path(str(raw)).expanduser().resolve()
            if p == ep or ep in p.parents:
                return True
        except OSError:
            continue

    if session_dir is not None:
        try:
            vdir = Path(session_dir).expanduser().resolve() / "verifier"
            if p == vdir or vdir in p.parents:
                return True
        except OSError:
            pass

    parts = [part.lower() for part in p.parts]
    for idx, part in enumerate(parts):
        if part != "verifier":
            continue
        if ".council" in parts[:idx] or (idx > 0 and parts[idx - 1] in (".council", "roundtables")):
            return True
        cand_vdir = Path(*p.parts[: idx + 1])
        parent_dir = cand_vdir.parent
        if (cand_vdir / "incidents.md").is_file() or (cand_vdir / "r1-audit.json").is_file():
            return True
        if (parent_dir / "spec.json").is_file() or (parent_dir / "state.json").is_file():
            return True
    return False


def _resolve_in_scope(
    raw_path: str,
    allowed_roots: list[Path],
    *,
    extra_protected: list[Path | str] | None = None,
) -> Path | None:
    """Fail-closed containment check: empty allowed_roots or verifier paths refuse access."""
    if not allowed_roots or not raw_path:
        return None
    p = Path(raw_path)
    candidates = [p] if p.is_absolute() else [root / p for root in allowed_roots]
    for cand in candidates:
        try:
            resolved = cand.resolve(strict=True)
        except OSError:
            continue
        if is_protected_verifier_path(resolved, extra_protected=extra_protected):
            return None
        if resolved.is_file() and any(resolved.is_relative_to(r) for r in allowed_roots):
            return resolved
    return None


def _spec_fingerprint(spec: dict) -> str:
    payload = {
        "problem": spec.get("problem"),
        "mode": spec.get("mode"),
        "cwd": spec.get("cwd"),
        "context_files": spec.get("context_files") or [],
        "extra_context": spec.get("extra_context") or "",
        "evidence_sources": spec.get("evidence_sources") or [],
        "allow_url_fetch": bool(spec.get("allow_url_fetch", False)),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def load_evidence_ledger(context_dir: Path) -> list[dict]:
    ledger_path = context_dir / "evidence_ledger.json"
    if not ledger_path.is_file():
        return []
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def load_evidence_manifest(context_dir: Path) -> dict:
    m_path = context_dir / "evidence_manifest.json"
    if not m_path.is_file():
        return {}
    try:
        raw = json.loads(m_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def save_evidence_ledger(context_dir: Path, items: list[dict]) -> Path:
    ledger_path = context_dir / "evidence_ledger.json"
    atomic_write_text(ledger_path, json.dumps(items, indent=2))
    return ledger_path


def _add_ledger_item(items: list[dict], by_id: dict[str, dict], entry: dict) -> dict:
    eid = entry["id"]
    if eid not in by_id:
        by_id[eid] = entry
        items.append(entry)
    return by_id[eid]


def _write_snapshot(context_dir: Path, eid: str, text: str) -> Path:
    snap_dir = context_dir / "evidence"
    snap_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    snap_file = snap_dir / f"{eid}.txt"
    atomic_write_text(snap_file, text)
    return snap_file


def check_evidence_drift(spec: dict, context_dir: Path) -> list[str]:
    """Detect source deletions, hash drift, or incomplete manifest since context pack prep."""
    manifest = load_evidence_manifest(context_dir)
    if not manifest or not manifest.get("complete"):
        return ["evidence_manifest missing or incomplete"]
    warnings: list[str] = []
    if manifest.get("spec_fingerprint") != _spec_fingerprint(spec):
        warnings.append("spec inputs changed since evidence pack preparation")
    for item in manifest.get("items") or []:
        itype = item.get("type")
        if itype in ("context_file", "file_slice", "symbol_outline"):
            src = Path(str(item.get("source") or ""))
            expected_file_hash = item.get("source_file_sha256")
            if not src.is_file():
                warnings.append(f"source deleted after pack prep: {src}")
            elif expected_file_hash:
                try:
                    cur = hashlib.sha256(src.read_bytes()).hexdigest()[:16]
                    if cur != expected_file_hash:
                        warnings.append(f"source modified after pack prep: {src}")
                except OSError:
                    warnings.append(f"source unreadable during drift check: {src}")
        elif itype == "git_snapshot" and item.get("source") == "HEAD" and spec.get("cwd"):
            try:
                res = subprocess.run(
                    ["git", "--no-optional-locks", "log", "-1", "--format=%h %ci %s"],
                    cwd=spec["cwd"], capture_output=True, text=True, timeout=5,
                )
                if res.returncode == 0 and res.stdout.strip():
                    cur_hash = hashlib.sha256(res.stdout.strip()[:2500].encode("utf-8")).hexdigest()[:16]
                    if cur_hash != item.get("sha256"):
                        warnings.append("git HEAD changed since evidence pack prep")
            except (OSError, subprocess.SubprocessError):
                pass
    return warnings


def prepare_evidence_pack(spec: dict, session_dir: Path) -> Path:
    """Materialize immutable context_pack.md, evidence_ledger.json, and completeness-checked manifest."""
    context_dir = session_dir / "context"
    context_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    pack_path = context_dir / "context_pack.md"
    ledger_path = context_dir / "evidence_ledger.json"
    manifest_path = context_dir / "evidence_manifest.json"
    if pack_path.is_file() and ledger_path.is_file() and manifest_path.is_file():
        manifest = load_evidence_manifest(context_dir)
        if manifest.get("complete") and manifest.get("spec_fingerprint") == _spec_fingerprint(spec):
            return pack_path

    allowed_roots = [*( [Path(spec["cwd"])] if spec.get("cwd") else [] ), *[Path(p) for p in spec.get("read_dirs", [])]]
    ledger_items: list[dict] = []
    by_id: dict[str, dict] = {}
    rendered_blocks: list[str] = []
    pack_warnings: list[str] = []

    if spec["mode"] == "repo" and spec.get("cwd") and (Path(spec["cwd"]) / ".git").exists():
        git_lines: list[str] = []
        for label, git_args in (
            ("HEAD", ["git", "--no-optional-locks", "log", "-1", "--format=%h %ci %s"]),
            ("Status", ["git", "--no-optional-locks", "status", "--short", "--branch"]),
        ):
            try:
                res = subprocess.run(git_args, cwd=spec["cwd"], capture_output=True, text=True, timeout=5)
                if res.returncode == 0 and res.stdout.strip():
                    body = res.stdout.strip()[:2500]
                    eid = _evidence_id("git_snapshot", label, body)
                    _add_ledger_item(ledger_items, by_id, {
                        "id": eid,
                        "type": "git_snapshot",
                        "source": label,
                        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
                        "integrity": "host_hashed",
                        "origin": "host",
                    })
                    git_lines.append(f"### {label} [`{eid}`]\n" + "\n".join(frame_untrusted_block("GIT_SNAPSHOT", label, body)))
            except (OSError, subprocess.SubprocessError) as exc:
                git_lines.append(f"### {label}\n*(git snapshot unavailable: {exc})*")
        if git_lines:
            rendered_blocks += ["", "## Repository Snapshot", *git_lines]

    if spec.get("extra_context"):
        extra = spec["extra_context"]
        eid = _evidence_id("extra_context", "spec.extra_context", extra)
        snap_file = _write_snapshot(context_dir, eid, extra)
        extra_cap = 32000
        preview = extra[:extra_cap]
        truncated = len(extra) > extra_cap
        if truncated:
            preview += f"\n[...extra_context preview capped at 32K; read full snapshot at `{snap_file}`...]"
        _add_ledger_item(ledger_items, by_id, {
            "id": eid,
            "type": "extra_context",
            "source": "spec.extra_context",
            "snapshot_path": str(snap_file),
            "truncated": truncated,
            "sha256": hashlib.sha256(extra.encode("utf-8")).hexdigest()[:16],
            "integrity": "unverified_external",
            "origin": "user",
        })
        rendered_blocks += [
            "",
            f"## Full Provided Context [`{eid}`]",
            *frame_untrusted_block("CONTEXT", "spec.extra_context", preview),
        ]

    # Deterministic typed evidence_sources adapters via fail-closed containment/SSRF guards
    adapter_blocks: list[str] = []
    for idx, src in enumerate(spec.get("evidence_sources") or [], start=1):
        if not isinstance(src, dict):
            continue
        stype = str(src.get("type") or "").strip().lower()
        if stype == "file_slice":
            resolved = _resolve_in_scope(str(src.get("path") or ""), allowed_roots)
            if not resolved:
                pack_warnings.append(f"evidence_sources[{idx}] file_slice refused (out-of-scope or missing)")
                adapter_blocks.append(f"### Slice #{idx}\n*(refused: out-of-scope or missing file)*")
                continue
            raw_bytes = resolved.read_bytes()
            file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
            lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
            start = max(1, int(src.get("start_line") or 1))
            req_end = min(len(lines), int(src.get("end_line") or min(len(lines), start + 120)))
            if start > len(lines) or req_end < start:
                pack_warnings.append(f"evidence_sources[{idx}] invalid line range {start}-{req_end} for {resolved}")
                adapter_blocks.append(f"### `{resolved}:{start}-{req_end}`\n*(invalid line range; file has {len(lines)} lines)*")
                continue
            rendered_lines: list[str] = []
            used_c = 0
            actual_end = start - 1
            truncated = False
            for ln in range(start, req_end + 1):
                raw_row = f"{ln}: {lines[ln - 1]}"
                row = raw_row[:MAX_FILE_EXCERPT_CHARS]
                row_trimmed = len(raw_row) > MAX_FILE_EXCERPT_CHARS
                if rendered_lines and (used_c + len(row) + 1 > MAX_FILE_EXCERPT_CHARS or row_trimmed):
                    truncated = True
                    break
                rendered_lines.append(row)
                used_c += len(row) + 1
                actual_end = ln
                if row_trimmed or (used_c >= MAX_FILE_EXCERPT_CHARS and ln < req_end):
                    truncated = True
                    break
            excerpt = "\n".join(rendered_lines)
            eid = _evidence_id("file_slice", f"{resolved}:{start}-{actual_end}", excerpt)
            snap_file = _write_snapshot(context_dir, eid, excerpt)
            _add_ledger_item(ledger_items, by_id, {
                "id": eid,
                "type": "file_slice",
                "source": str(resolved),
                "snapshot_path": str(snap_file),
                "line_range": [start, actual_end],
                "requested_range": [start, req_end],
                "truncated": truncated,
                "total_lines": len(lines),
                "sha256": hashlib.sha256(excerpt.encode("utf-8")).hexdigest()[:16],
                "source_file_sha256": file_hash,
                "integrity": "host_hashed",
                "origin": "host",
            })
            trunc_note = " (truncated)" if truncated else ""
            adapter_blocks.append(
                f"### `{resolved}:{start}-{actual_end}` [`{eid}`{trunc_note}]\n"
                + "\n".join(frame_untrusted_block("FILE_SLICE", f"{resolved}:{start}-{actual_end}", excerpt))
            )

        elif stype == "symbol_outline":
            resolved = _resolve_in_scope(str(src.get("path") or ""), allowed_roots)
            if not resolved:
                pack_warnings.append(f"evidence_sources[{idx}] symbol_outline refused (out-of-scope or missing)")
                continue
            raw_bytes = resolved.read_bytes()
            file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
            outline = _extract_python_outline(resolved, raw_bytes.decode("utf-8", errors="replace"))
            if outline:
                eid = _evidence_id("symbol_outline", str(resolved), outline)
                snap_file = _write_snapshot(context_dir, eid, outline)
                _add_ledger_item(ledger_items, by_id, {
                    "id": eid,
                    "type": "symbol_outline",
                    "source": str(resolved),
                    "snapshot_path": str(snap_file),
                    "sha256": hashlib.sha256(outline.encode("utf-8")).hexdigest()[:16],
                    "source_file_sha256": file_hash,
                    "integrity": "host_hashed",
                    "origin": "host",
                })
                adapter_blocks.append(
                    f"### Outline `{resolved}` [`{eid}`]\n"
                    + "\n".join(frame_untrusted_block("SYMBOL_OUTLINE", str(resolved), outline))
                )

        elif stype == "git_diff" and spec["mode"] == "repo" and spec.get("cwd"):
            git_cmd = ["git", "--no-optional-locks", "diff"]
            ref = src.get("ref")
            if (isinstance(ref, str) and ref.strip() and not ref.strip().startswith("--")) or ref == "--cached":
                git_cmd.append(ref.strip())
            paths = [str(p) for p in (src.get("paths") or []) if isinstance(p, str) and not p.startswith("-")]
            if paths:
                git_cmd += ["--", *paths]
            try:
                res = subprocess.run(git_cmd, cwd=spec["cwd"], capture_output=True, text=True, timeout=8)
                if res.returncode == 0 and res.stdout.strip():
                    diff_txt = res.stdout.strip()[:MAX_DIFF_CHARS]
                    truncated = len(res.stdout.strip()) > MAX_DIFF_CHARS
                    eid = _evidence_id("git_diff", " ".join(git_cmd[2:]), diff_txt)
                    snap_file = _write_snapshot(context_dir, eid, diff_txt)
                    _add_ledger_item(ledger_items, by_id, {
                        "id": eid,
                        "type": "git_diff",
                        "source": " ".join(git_cmd[2:]),
                        "snapshot_path": str(snap_file),
                        "truncated": truncated,
                        "sha256": hashlib.sha256(diff_txt.encode("utf-8")).hexdigest()[:16],
                        "integrity": "host_hashed",
                        "origin": "host",
                    })
                    adapter_blocks.append(
                        f"### Git Diff [`{eid}`]\n"
                        + "\n".join(frame_untrusted_block("GIT_DIFF", " ".join(git_cmd[2:]), diff_txt))
                    )
            except (OSError, subprocess.SubprocessError) as exc:
                adapter_blocks.append(f"### Git Diff\n*(failed: {exc})*")

        elif stype == "url":
            url = str(src.get("url") or "").strip()
            if not (spec.get("allow_url_fetch") and src.get("allow_fetch", True)):
                pack_warnings.append(f"URL fetch blocked (allow_url_fetch=false): {url}")
                adapter_blocks.append(f"### URL `{url}`\n*(blocked: URL fetch requires spec allow_url_fetch=true)*")
                continue
            safe, reason = is_safe_public_url(url)
            if not safe:
                pack_warnings.append(f"URL blocked by SSRF guard ({reason}): {url}")
                adapter_blocks.append(f"### URL `{url}`\n*(blocked by SSRF guard: {reason})*")
                continue
            try:
                opener = build_opener(_SafeRedirectHandler())
                req = Request(url, headers={"User-Agent": "RoundTable-HostAdapter/1.0"})
                with opener.open(req, timeout=URL_FETCH_TIMEOUT) as resp:
                    ctype = str(resp.headers.get("Content-Type") or "text/plain").split(";")[0].strip().lower()
                    if not any(ctype.startswith(p) for p in _ALLOWED_TEXT_MIME_PREFIXES):
                        raise URLError(f"refused non-text content-type '{ctype}'")
                    raw_bytes = resp.read(MAX_URL_FETCH_BYTES + 1)
                truncated = len(raw_bytes) > MAX_URL_FETCH_BYTES
                body_txt = raw_bytes[:MAX_URL_FETCH_BYTES].decode("utf-8", errors="replace")
                if truncated:
                    body_txt += "\n[...URL snapshot truncated at 64 KB...]"
                eid = _evidence_id("url", url, body_txt)
                snap_file = _write_snapshot(context_dir, eid, body_txt)
                _add_ledger_item(ledger_items, by_id, {
                    "id": eid,
                    "type": "url",
                    "source": url,
                    "snapshot_path": str(snap_file),
                    "truncated": truncated,
                    "sha256": hashlib.sha256(body_txt.encode("utf-8")).hexdigest()[:16],
                    "integrity": "unverified_external",
                    "origin": "external_url",
                })
                adapter_blocks.append(
                    f"### URL Snapshot `{url}` [`{eid}`]\n"
                    + "\n".join(frame_untrusted_block("URL_SNAPSHOT", url, body_txt[:MAX_FILE_EXCERPT_CHARS]))
                )
            except (URLError, HTTPException, OSError, ValueError) as exc:
                pack_warnings.append(f"URL fetch failed for {url}: {exc}")
                adapter_blocks.append(f"### URL `{url}`\n*(fetch failed: {exc})*")

    if adapter_blocks:
        rendered_blocks += ["", "## Host Adapter Evidence", *adapter_blocks]

    sections = [
        f"# Context Pack: {spec['topic']}",
        "",
        f"- **Mode:** `{spec['mode']}`",
        f"- **Working Directory:** `{spec['cwd'] or str(context_dir)}`",
        "",
        "## Problem Statement",
        *frame_untrusted_block("PROBLEM", "spec.problem", spec["problem"]),
        *rendered_blocks,
    ]

    if spec.get("context_files"):
        sections += ["", "## Context File Excerpts (bounded previews)"]
        used_chars = sum(len(s) for s in sections)
        for cf in spec["context_files"]:
            p = Path(cf)
            if not p.is_file():
                pack_warnings.append(f"context_file missing on disk: {cf}")
                sections.append(f"### `{cf}`\n*(file not found on disk)*")
                continue
            try:
                raw_bytes = p.read_bytes()
            except OSError as exc:
                pack_warnings.append(f"context_file unreadable ({exc}): {cf}")
                sections.append(f"### `{cf}`\n*(unreadable: {exc})*")
                continue
            raw = raw_bytes.decode("utf-8", errors="replace")
            line_count = len(raw.splitlines())
            excerpt = raw[:MAX_FILE_EXCERPT_CHARS]
            if len(raw) > MAX_FILE_EXCERPT_CHARS:
                excerpt += "\n[...file excerpt truncated; open full file by path if needed...]"
            eid = _evidence_id("context_file", cf, raw[:MAX_FILE_EXCERPT_CHARS])
            file_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
            snap_file = _write_snapshot(context_dir, eid, raw)
            item_entry = {
                "id": eid,
                "type": "context_file",
                "source": str(cf),
                "snapshot_path": str(snap_file),
                "total_lines": line_count,
                "truncated": len(raw) > MAX_FILE_EXCERPT_CHARS,
                "sha256": file_hash,
                "source_file_sha256": file_hash,
                "integrity": "host_hashed",
                "origin": "host",
                "inline_included": False,
            }
            block = (
                f"### `{cf}` [`{eid}`, {line_count} lines]\n"
                + "\n".join(frame_untrusted_block("FILE_EXCERPT", str(cf), excerpt))
            )
            if used_chars + len(block) > MAX_CONTEXT_PACK_CHARS - 12000:
                pack_warnings.append(f"excerpt omitted in context_pack due to size cap (read snapshot): {cf}")
                sections.append(f"### `{cf}` [`{eid}`]\n*(listed in Key Files; excerpt omitted — read full snapshot `{snap_file}`)*")
            else:
                item_entry["inline_included"] = True
                item_entry["_pending_inline"] = True
                sections.append(block)
                used_chars += len(block)
            _add_ledger_item(ledger_items, by_id, item_entry)

    # Index-first placement: assemble manifest header right after Problem/Working Directory
    if ledger_items:
        index_lines = ["", "## Evidence Manifest & Ledger Index (cite by ID or read snapshot path directly)"]
        for it in ledger_items:
            rng = f":{it['line_range'][0]}-{it['line_range'][1]}" if it.get("line_range") else ""
            snap = f" -> `{it['snapshot_path']}`" if it.get("snapshot_path") else ""
            index_lines.append(
                f"- `{it['id']}` ({it['type']}, `{it['integrity']}`): `{it['source']}{rng}`{snap} (sha256:{it['sha256']})"
            )
        sections = sections[:4] + index_lines + sections[4:]

    # Fence-aware size capping: track exact open UNTRUSTED tags cleanly and update inline_included truthfully
    content_lines: list[str] = []
    acc_len = 0
    open_tags: list[str] = []
    for sec in sections:
        if acc_len + len(sec) + 1 > MAX_CONTEXT_PACK_CHARS and content_lines:
            while open_tags:
                t = open_tags.pop()
                content_lines.append(f"<<<END_UNTRUSTED_{t}>>>")
            pack_warnings.append(f"context_pack reached {MAX_CONTEXT_PACK_CHARS} chars; trailing sections omitted cleanly")
            content_lines.append("\n[...trailing context sections omitted cleanly at size cap...]\n")
            break
        content_lines.append(sec)
        acc_len += len(sec) + 1
        for m_open in re.finditer(r"^<<<UNTRUSTED_([A-Z0-9_]+)\b", sec, re.MULTILINE):
            open_tags.append(m_open.group(1))
        for m_close in re.finditer(r"^<<<END_UNTRUSTED_([A-Z0-9_]+)>>>", sec, re.MULTILINE):
            ctag = m_close.group(1)
            if ctag in open_tags:
                open_tags.remove(ctag)
    content = "\n".join(content_lines)
    for it in ledger_items:
        it.pop("_pending_inline", None)
        if it.get("inline_included") and f"### `{it['source']}`" not in content:
            it["inline_included"] = False

    manifest_obj = {
        "complete": True,
        "spec_fingerprint": _spec_fingerprint(spec),
        "manifest_path": str(manifest_path),
        "pack_warnings": pack_warnings,
        "items": ledger_items,
    }
    atomic_write_text(manifest_path, json.dumps(manifest_obj, indent=2))
    save_evidence_ledger(context_dir, ledger_items)
    atomic_write_text(pack_path, content + "\n")
    return pack_path


def promote_evidence_paths(
    spec: dict,
    round_results: dict[str, dict],
    context_dir: Path,
    already_promoted: list[str],
) -> list[str]:
    """Mechanically verify in-scope cited file[:line[-end]] references before promoting."""
    allowed_roots = [*( [Path(spec["cwd"])] if spec.get("cwd") else [] ), *[Path(p) for p in spec.get("read_dirs", [])]]
    if not allowed_roots:
        return []

    known = set(spec.get("context_files", [])) | set(already_promoted)
    newly_found: list[str] = []
    ledger = load_evidence_ledger(context_dir)
    by_id = {it["id"]: it for it in ledger if isinstance(it, dict) and "id" in it}
    rejected: list[dict] = []

    lined_pat = re.compile(r"`?([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8}):(\d+)(?:-(\d+))?`?")
    ev_bullet_pat = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8})(?::(\d+)(?:-(\d+))?)?`")
    ev_id_pat = re.compile(r"\b(EV-[0-9a-f]{8})\b", re.IGNORECASE)

    for sid, res in round_results.items():
        if not res.get("ok"):
            continue
        text = res.get("answer_text") or ""
        candidates_to_check: list[tuple[str, int | None, int | None]] = []

        for m in lined_pat.finditer(text):
            candidates_to_check.append((m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else None))

        in_ev = False
        for ln in text.splitlines():
            st = ln.strip()
            up = st.lstrip("#-*• ").rstrip("*` ").upper()
            if up.startswith("EVIDENCE:"):
                in_ev = True
            elif up.startswith(("OBJECTIONS:", "OBJECTION:", "CONCESSIONS:", "CONCESSION:", "PROPOSAL:", "STATUS:")):
                in_ev = False
            if in_ev:
                for m in ev_bullet_pat.finditer(st):
                    candidates_to_check.append((
                        m.group(1),
                        int(m.group(2)) if m.group(2) else None,
                        int(m.group(3)) if m.group(3) else None,
                    ))
                for m_id in ev_id_pat.finditer(st):
                    ev_id = "EV-" + m_id.group(1)[3:].lower()
                    if ev_id not in by_id:
                        rejected.append({"seat_id": sid, "evidence_id": ev_id, "reason": "unknown_evidence_id"})

        for cand_raw, start_ln, end_ln in candidates_to_check:
            if cand_raw.startswith(("http://", "https://")):
                continue
            vcfg = spec.get("verify_agent") if isinstance(spec.get("verify_agent"), dict) else {}
            extra_prot = [context_dir.parent / "verifier", vcfg.get("incident_log")]
            cand_path = Path(cand_raw)
            if not cand_path.is_absolute():
                cand_path = allowed_roots[0] / cand_path
            if is_protected_verifier_path(cand_path, extra_protected=extra_prot):
                rejected.append({"seat_id": sid, "path": cand_raw, "reason": "protected_verifier_path"})
                continue
            resolved = _resolve_in_scope(cand_raw, allowed_roots, extra_protected=extra_prot)
            if not resolved:
                if start_ln is not None:
                    rejected.append({"seat_id": sid, "path": cand_raw, "reason": "unresolved_or_out_of_scope"})
                continue
            try:
                raw_bytes = resolved.read_bytes()
            except OSError:
                continue
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            lines = raw_text.splitlines()
            if start_ln is not None:
                if start_ln < 1 or start_ln > len(lines) or (end_ln is not None and (end_ln < start_ln or end_ln > len(lines))):
                    rejected.append({
                        "seat_id": sid,
                        "path": str(resolved),
                        "line": start_ln,
                        "end_line": end_ln,
                        "total_lines": len(lines),
                        "reason": "line_out_of_bounds",
                    })
                    continue

            s = str(resolved)
            if s not in known:
                known.add(s)
                newly_found.append(s)
                rng = [start_ln, end_ln or start_ln] if start_ln is not None else None
                snippet = (
                    lines[start_ln - 1]
                    if start_ln is not None and 1 <= start_ln <= len(lines)
                    else raw_text[:200]
                )
                eid = _evidence_id("promoted_citation", f"{s}:{rng or 'file'}", snippet)
                _add_ledger_item(ledger, by_id, {
                    "id": eid,
                    "type": "promoted_citation",
                    "source": s,
                    "line_range": rng,
                    "total_lines": len(lines),
                    "sha256": hashlib.sha256(raw_bytes).hexdigest()[:16],
                    "integrity": "bounds_checked",
                    "promoted_by": sid,
                })

    if newly_found:
        save_evidence_ledger(context_dir, ledger)
        ep_file = context_dir / "evidence_paths.md"
        existing = ep_file.read_text(encoding="utf-8") if ep_file.is_file() else "# Promoted Evidence Paths\n\n"
        lines_out = []
        for p in newly_found:
            match = next((it for it in ledger if it.get("source") == p and it.get("type") == "promoted_citation"), None)
            tag = f"[{match['id']}] " if match else ""
            lines_out.append(f"- {tag}`{p}`")
        atomic_write_text(ep_file, existing + "\n".join(lines_out) + "\n")

    if rejected:
        rej_file = context_dir / "evidence_rejections.json"
        prior: list[dict] = []
        if rej_file.is_file():
            try:
                loaded = json.loads(rej_file.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    prior = loaded
            except (OSError, ValueError):
                prior = []
        atomic_write_text(rej_file, json.dumps(prior + rejected, indent=2))

    return newly_found
