#!/usr/bin/env python3
"""Offline regression tests for roundtable.py using a fake ask.py (zero quota)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "roundtable.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))
import roundtable  # noqa: E402


FAKE_ASK_CODE = r'''#!/usr/bin/env python3
import argparse, json, os, pathlib, sys

ap = argparse.ArgumentParser()
ap.add_argument("seat", nargs="?")
ap.add_argument("--brief", required=True)
ap.add_argument("--run-dir", required=True)
ap.add_argument("--cwd")
ap.add_argument("--host")
ap.add_argument("--read", action="append", default=[])
ap.add_argument("--model")
ap.add_argument("--effort")
ap.add_argument("--room")
ap.add_argument("--back-and-forth", action="store_true")
ap.add_argument("--standalone", action="store_true")
ap.add_argument("--timeout", type=int)
a = ap.parse_args()

rd = pathlib.Path(a.run_dir)
rd.mkdir(parents=True, exist_ok=True)
log_path = os.environ.get("RT_CALL_LOG")
state = rd / "count.txt"
n = int(state.read_text()) + 1 if state.exists() else 1
state.write_text(str(n))

seat_name = a.seat or (rd / "seat.txt").read_text()
(rd / "seat.txt").write_text(seat_name)
brief_text = pathlib.Path(a.brief).read_text(encoding="utf-8")
role_dir_name = rd.parent.name if rd.name.startswith("a") and rd.name[1:].isdigit() else rd.name

if log_path:
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "seat": seat_name,
            "role_dir": role_dir_name,
            "run_dir": str(rd),
            "n": n,
            "resume": a.seat is None,
            "room": a.room,
            "back_and_forth": a.back_and_forth,
            "brief_has_peer_frame": "<<<PEER_RESPONSE" in brief_text,
            "brief_has_untrusted_rule": "untrusted" in brief_text.lower(),
            "brief_has_cwd": "Working Directory" in brief_text,
            "brief_has_extra": "EXTRA_MARKER" in brief_text,
            "brief_has_key_files": "Key Files to Inspect" in brief_text,
        }) + "\n")

mode = os.environ.get("RT_FAKE_MODE", "converge")
ok = True
err = None
can_continue = True
notes = None

if mode == "converge":
    if n == 1:
        assert "<<<PEER_RESPONSE" not in brief_text, "Round 1 must be blind"
        body = f"R1 from {seat_name}.\nPROPOSAL: Shared v1\nSTATUS: OPEN\n"
    else:
        body = f"R{n} agree.\nPROPOSAL: Shared v2\nSTATUS: CONVERGED\n"
elif mode == "record_timeouts":
    (rd / f"timeout-r{n}.txt").write_text(str(a.timeout), encoding="utf-8")
    body = f"R{n} ok.\nPROPOSAL: Plan T\nSTATUS: {'OPEN' if 'Round 1 (Blind)' in brief_text else 'CONVERGED'}\n"
elif mode == "claude_timeout_stderr":
    if seat_name == "claude":
        ok = False
        err = 'timed out after 600 s and was killed | stderr: [claude-code:unrecognized_model] {"model":"custom-reasoner","query_source":"sdk"}'
        body = ""
    else:
        body = f"R{n} ok.\nPROPOSAL: Plan C\nSTATUS: {'OPEN' if 'Round 1 (Blind)' in brief_text else 'CONVERGED'}\n"
elif mode == "stalled_debate":
    body = "Still disagreeing with peer.\nPROPOSAL: Separate option for " + role_dir_name + "\nSTATUS: OPEN\n"
elif mode == "selective_ratify":
    if "Round 1 (Blind)" in brief_text:
        body = f"R1 {role_dir_name}.\nPROPOSAL: Plan S\nSTATUS: OPEN\n"
    elif "Round 2" in brief_text:
        if role_dir_name == "arch":
            body = "Ready.\nPROPOSAL: Plan S\nSTATUS: CONVERGED\n"
        else:
            body = "Wait.\nPROPOSAL: Plan S\nSTATUS: OPEN\n"
    else:
        body = f"R3 {role_dir_name}.\nPROPOSAL: Plan S\nSTATUS: CONVERGED\n"
elif mode == "partial_salvage":
    if seat_name == "codex" and "Round 1 (Blind)" in brief_text:
        ok = False
        err = "timed out after 60 s and was killed"
        body = "PARTIAL_INSIGHT: Redis TTL race at cache.py:42\nSTATUS: CONVERGED\n"
    elif "Round 1 (Blind)" in brief_text:
        body = "R1 from peer.\nEVIDENCE: `sample.py:1`\nPROPOSAL: Plan P\nSTATUS: OPEN\n"
    else:
        body = "R2 done.\nPROPOSAL: Plan P\nSTATUS: CONVERGED\n"
elif mode == "budget_cap":
    cost = 2.0 * n if seat_name == "claude" else 0.0
    body = f"R{n} analysis.\nPROPOSAL: Plan B\nSTATUS: OPEN\n"
elif mode == "unconfirmed_resume":
    if n == 1:
        body = "R1 analysis.\nPROPOSAL: Plan A\nSTATUS: OPEN\n"
    else:
        can_continue = False
        body = "R2 lost context.\nPROPOSAL: Plan A\nSTATUS: CONVERGED\n"
elif mode == "foo_collision":
    if role_dir_name == "foo" and "Round 1 (Blind)" in brief_text:
        can_continue = False
        body = "foo R1.\nPROPOSAL: Plan X\nSTATUS: OPEN\n"
    elif "Round 1 (Blind)" in brief_text:
        body = f"{role_dir_name} R1.\nPROPOSAL: Plan X\nSTATUS: OPEN\n"
    else:
        body = f"{role_dir_name} R{n}.\nPROPOSAL: Plan X\nSTATUS: CONVERGED\n"
elif mode == "user_notes":
    body = "R1 analysis.\nPROPOSAL: Plan A\nSTATUS: OPEN\n"
    if seat_name == "codex":
        notes = ["Stop and consider Redis instead."]
elif mode == "need_user_r1":
    if "Round 1 (Blind)" in brief_text and seat_name == "codex":
        body = "Need user scope choice.\nPROPOSAL: Use Postgres or SQLite?\nSTATUS: NEED_USER\n"
    elif "Round 1 (Blind)" in brief_text:
        body = "R1 analysis.\nPROPOSAL: Use Postgres\nSTATUS: OPEN\n"
    else:
        body = "R2 resolved.\nPROPOSAL: Use Postgres\nSTATUS: CONVERGED\n"
elif mode == "need_user_r2":
    if "Round 1 (Blind)" in brief_text:
        body = "R1 analysis.\nPROPOSAL: Use Postgres\nSTATUS: OPEN\n"
    elif seat_name == "codex":
        body = "Still needs user.\nPROPOSAL: Use Postgres or SQLite?\nSTATUS: NEED_USER\n"
    else:
        body = "R2 analysis.\nPROPOSAL: Use Postgres\nSTATUS: OPEN\n"
elif mode == "drop_2strike":
    if seat_name == "claude":
        ok = False
        err = "quota exceeded"
        body = ""
    elif "Round 1 (Blind)" in brief_text:
        body = "R1 analysis.\nPROPOSAL: Shared v1\nSTATUS: OPEN\n"
    else:
        body = "R2 agree.\nPROPOSAL: Shared v2\nSTATUS: CONVERGED\n"
elif mode == "drop_below_2":
    if seat_name == "codex":
        ok = False
        err = "auth failed"
        body = ""
    else:
        body = "R1 analysis.\nPROPOSAL: Shared v1\nSTATUS: OPEN\n"
elif mode == "uncertain_kill":
    if seat_name == "codex":
        ok = False
        err = "timeout; process could NOT be confirmed killed"
        body = ""
    else:
        body = "R1 analysis.\nPROPOSAL: Shared v1\nSTATUS: OPEN\n"
elif mode == "recovery_context":
    if role_dir_name == "arch" and "Round 1 (Blind)" in brief_text:
        can_continue = False
        body = "R1 arch.\nPROPOSAL: Fix A\nSTATUS: OPEN\n"
    elif role_dir_name == "skep" and "Round 1 (Blind)" in brief_text:
        body = "R1 skep " + ("detail " * 100) + "\nPROPOSAL: Fix A\nSTATUS: OPEN\n"
    else:
        body = "R2 done.\nPROPOSAL: Fix A\nSTATUS: CONVERGED\n"
else:
    body = "Default.\nPROPOSAL: Default\nSTATUS: OPEN\n"

ans = rd / f"r{n}-answer.md"
partial = rd / f"r{n}-partial.md"
if ok:
    ans.write_text(body, encoding="utf-8")
elif body:
    partial.write_text(body, encoding="utf-8")

usage_obj = {"input_tokens": 100, "output_tokens": 20, "cost_usd": locals().get("cost", 0.01)} if ok else None
if mode == "budget_cap" and ok and seat_name != "claude":
    usage_obj = {"input_tokens": 100, "output_tokens": 20}

print(json.dumps({
    "ok": ok,
    "seat": seat_name,
    "round": n,
    "run_dir": str(rd),
    "answer": str(ans) if ok else None,
    "partial_answer": str(partial) if (not ok and body) else None,
    "can_continue": can_continue if ok else False,
    "model": f"fake-{seat_name}",
    "model_source": "fake",
    "seconds": 0.1,
    "usage": usage_obj,
    "user_notes": notes,
    "warning": None,
    "error": err,
}))
'''


class RoundtableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rt-test-"))
        self.fake_ask = self.tmp / "fake_ask.py"
        self.fake_ask.write_text(FAKE_ASK_CODE, encoding="utf-8")
        self.fake_ask.chmod(0o755)
        self.cwd = self.tmp / "proj"
        self.cwd.mkdir()
        (self.cwd / "sample.py").write_text("x = 1\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_cli(
        self,
        mode: str,
        spec: dict,
        *,
        out_dir: Path | None = None,
        use_stdin: bool = False,
        extra_env: dict[str, str] | None = None,
        check_rc: int | None = None,
    ) -> tuple[subprocess.CompletedProcess, dict, list[dict]]:
        call_log = self.tmp / f"calls-{mode}-{len(list(self.tmp.glob('calls-*')))}.jsonl"
        env = dict(os.environ)
        env["RT_FAKE_MODE"] = mode
        env["RT_CALL_LOG"] = str(call_log)
        env["ANTHROPIC_API_KEY"] = "sk-test-must-not-leak-xyz"
        if extra_env:
            env.update(extra_env)

        cmd = [sys.executable, str(SCRIPT_PATH), "--ask-script", str(self.fake_ask)]
        if out_dir is not None:
            cmd += ["--out-dir", str(out_dir)]
        if use_stdin:
            cmd += ["--spec", "-"]
            stdin_data = json.dumps(spec)
        else:
            sp = self.tmp / f"spec-{mode}.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            cmd += ["--spec", str(sp)]
            stdin_data = None

        proc = subprocess.run(cmd, input=stdin_data, capture_output=True, text=True, env=env)
        if check_rc is not None:
            self.assertEqual(proc.returncode, check_rc, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        calls = [json.loads(ln) for ln in call_log.read_text(encoding="utf-8").splitlines() if ln.strip()] if call_log.exists() else []
        self.assertNotIn("sk-test-must-not-leak-xyz", proc.stdout)
        self.assertNotIn("sk-test-must-not-leak-xyz", proc.stderr)
        return proc, payload, calls

    def test_01_strict_trailer_parser(self) -> None:
        # Prefix exploit followed by objection must NOT parse as CONVERGED.
        bad1 = roundtable.parse_trailer("PROPOSAL: Fix\nSTATUS: CONVERGED | OPEN | NEED_USER\nActually I object.")
        self.assertEqual(bad1["status"], "OPEN")
        self.assertIsNotNone(bad1["parse_warning"])

        # Literal template with pipe list on last line must fail.
        bad2 = roundtable.parse_trailer("PROPOSAL: Fix\nSTATUS: CONVERGED | OPEN | NEED_USER")
        self.assertEqual(bad2["status"], "OPEN")
        self.assertIsNotNone(bad2["parse_warning"])

        # Trailing text after STATUS line must fail.
        bad3 = roundtable.parse_trailer("PROPOSAL: Fix\nSTATUS: CONVERGED\nOne last caveat.")
        self.assertEqual(bad3["status"], "OPEN")
        self.assertIsNotNone(bad3["parse_warning"])

        # CONVERGED without non-empty PROPOSAL must demote to OPEN.
        bad4 = roundtable.parse_trailer("Body text only.\nSTATUS: CONVERGED")
        self.assertEqual(bad4["status"], "OPEN")
        self.assertIsNone(bad4["proposal"])
        self.assertIsNotNone(bad4["parse_warning"])

        # Valid wrapped markdown trailer succeeds.
        good = roundtable.parse_trailer("Analysis.\n**PROPOSAL: Use monotonic clock**\n**STATUS: CONVERGED**")
        self.assertEqual(good["status"], "CONVERGED")
        self.assertEqual(good["proposal"], "Use monotonic clock")
        self.assertIsNone(good["parse_warning"])

    def test_02_unconfirmed_resume_demotes_vote(self) -> None:
        spec = {
            "topic": "Resume vote check",
            "problem": "Check resume safety.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        _, res, _ = self._run_cli("unconfirmed_resume", spec, out_dir=self.tmp / "out-resume", check_rc=0)
        self.assertEqual(res["outcome"], "cap_reached")
        for s in res["seats"]:
            self.assertEqual(s["status"], "OPEN")
            self.assertIn("unconfirmed resume: vote demoted to OPEN", s["warning"] or "")

    def test_03_non_empty_out_dir_refused_and_0700_mode(self) -> None:
        non_empty = self.tmp / "stale"
        non_empty.mkdir()
        (non_empty / "meta.json").write_text("{}", encoding="utf-8")
        spec = {
            "topic": "Stale dir",
            "problem": "Should refuse.",
            "cwd": str(self.cwd),
            "seats": [
                {"id": "a", "role": "A", "provider": "gemini"},
                {"id": "b", "role": "B", "provider": "codex"},
            ],
        }
        _, res, _ = self._run_cli("converge", spec, out_dir=non_empty, check_rc=2)
        self.assertFalse(res["ok"])
        self.assertIn("not empty", res["error"])

        fresh = self.tmp / "fresh-0700"
        _, res_ok, _ = self._run_cli("converge", spec, out_dir=fresh, check_rc=0)
        self.assertTrue(res_ok["ok"])
        mode = stat.S_IMODE(fresh.stat().st_mode)
        self.assertEqual(mode, 0o700)

    def test_04_attempt_dir_namespacing_prevents_foo_collision(self) -> None:
        spec = {
            "topic": "Seat ID collision",
            "problem": "Check foo vs foo-r2.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "seats": [
                {"id": "foo", "role": "Foo", "provider": "gemini"},
                {"id": "foo-r2", "role": "Foo R2", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-collision"
        _, res, calls = self._run_cli("foo_collision", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        run_dirs = [c["run_dir"] for c in calls]
        # foo R1 -> a1, foo R2 (fresh fallback) -> a2, foo-r2 R1 -> a1 (no collision!)
        self.assertTrue(any(d.endswith("/foo/a1") for d in run_dirs))
        self.assertTrue(any(d.endswith("/foo/a2") for d in run_dirs))
        self.assertTrue(any(d.endswith("/foo-r2/a1") for d in run_dirs))

    def test_05_session_scoped_room_and_user_notes_pause(self) -> None:
        spec = {
            "topic": "Notes test",
            "problem": "Check room scoping and note pause.",
            "cwd": str(self.cwd),
            "max_rounds": 3,
            "seats": [
                {"id": "architect", "role": "Architect", "provider": "gemini"},
                {"id": "skeptic", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-notes"
        _, res, calls = self._run_cli("user_notes", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "paused_user_notes")
        self.assertEqual(res["rounds_completed"], 1)
        self.assertEqual(res["user_notes"], ["Stop and consider Redis instead."])
        expected_room = roundtable.slugify(out_dir.name)
        self.assertEqual(res["effective_room"], expected_room)
        for c in calls:
            self.assertEqual(c["room"], expected_room)
            self.assertFalse(c["back_and_forth"])

    def test_06_validate_spec_paths_and_containment(self) -> None:
        home = Path.home().resolve()
        base_seats = [
            {"id": "a", "role": "A", "provider": "gemini"},
            {"id": "b", "role": "B", "provider": "codex"},
        ]
        # Reject home directory (both literal "~" and resolved path)
        for bad_cwd in ("~", str(home), "/"):
            with self.assertRaises(roundtable.RoundtableError):
                roundtable.validate_spec({"problem": "x", "cwd": bad_cwd, "seats": base_seats}, None, None)

        # docs/general modes allow omitted cwd cleanly
        docs_spec = roundtable.validate_spec({"problem": "Review RFC", "mode": "docs", "seats": base_seats}, None, None)
        self.assertEqual(docs_spec["mode"], "docs")
        self.assertIsNone(docs_spec["cwd"])

        # Reject broad read_dirs
        with self.assertRaises(roundtable.RoundtableError):
            roundtable.validate_spec(
                {"problem": "x", "cwd": str(self.cwd), "read_dirs": [str(home)], "seats": base_seats},
                None,
                None,
            )

        # Reject out-of-scope context_files
        outside = self.tmp / "outside.py"
        outside.write_text("y = 2\n", encoding="utf-8")
        with self.assertRaises(roundtable.RoundtableError):
            roundtable.validate_spec(
                {"problem": "x", "cwd": str(self.cwd), "context_files": [str(outside)], "seats": base_seats},
                None,
                None,
            )

        # Accept context_files inside cwd
        spec = roundtable.validate_spec(
            {"problem": "x", "cwd": str(self.cwd), "context_files": [str(self.cwd / "sample.py")], "seats": base_seats},
            None,
            None,
        )
        self.assertEqual(spec["context_files"], [str((self.cwd / "sample.py").resolve())])

    def test_07_peer_framing_and_recovery_context(self) -> None:
        spec = {
            "topic": "Recovery context",
            "problem": "Check framing and recovery.",
            "cwd": str(self.cwd),
            "context_files": [str(self.cwd / "sample.py")],
            "extra_context": "EXTRA_MARKER: diff snippet here",
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-recovery"
        _, res, calls = self._run_cli("recovery_context", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        r2_arch = [c for c in calls if c["role_dir"] == "arch" and c["run_dir"].endswith("/a2")][0]
        self.assertTrue(r2_arch["brief_has_peer_frame"])
        self.assertTrue(r2_arch["brief_has_untrusted_rule"])
        self.assertTrue(r2_arch["brief_has_cwd"])
        self.assertTrue(r2_arch["brief_has_key_files"])
        self.assertTrue(r2_arch["brief_has_extra"])

    def test_08_need_user_deferral_and_max_rounds_1(self) -> None:
        base = {
            "topic": "Need user test",
            "problem": "Choose DB.",
            "cwd": str(self.cwd),
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        # max_rounds=1 must surface need_user immediately (not cap_reached)
        _, res1, _ = self._run_cli("need_user_r1", {**base, "max_rounds": 1}, out_dir=self.tmp / "nu-1", check_rc=0)
        self.assertEqual(res1["outcome"], "need_user")
        self.assertFalse(res1["deferred_need_user_r1"])

        # max_rounds=3 defers Round 1 NEED_USER by one round; peers resolve in R2
        _, res2, _ = self._run_cli("need_user_r1", {**base, "max_rounds": 3}, out_dir=self.tmp / "nu-def", check_rc=0)
        self.assertEqual(res2["outcome"], "converged")
        self.assertTrue(res2["deferred_need_user_r1"])
        self.assertEqual(res2["rounds_completed"], 2)

        # Round 2 NEED_USER halts immediately
        _, res3, _ = self._run_cli("need_user_r2", {**base, "max_rounds": 4}, out_dir=self.tmp / "nu-r2", check_rc=0)
        self.assertEqual(res3["outcome"], "need_user")
        self.assertEqual(res3["rounds_completed"], 2)

    def test_09_two_strike_drop_below_2_and_uncertain_kill(self) -> None:
        # 3-seat panel: claude fails twice -> dropped, remaining 2 converge with degraded=True
        spec3 = {
            "topic": "2-strike drop",
            "problem": "Drop dead seat cleanly.",
            "cwd": str(self.cwd),
            "max_rounds": 3,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
                {"id": "ops", "role": "Ops", "provider": "claude"},
            ],
        }
        _, res3, _ = self._run_cli("drop_2strike", spec3, out_dir=self.tmp / "drop3", check_rc=0)
        self.assertEqual(res3["outcome"], "converged")
        self.assertTrue(res3["degraded"])
        self.assertEqual(len(res3["dropped_seats"]), 1)
        self.assertEqual(res3["dropped_seats"][0]["id"], "ops")
        self.assertEqual(res3["rounds_completed"], 2)

        # 2-seat panel: codex fails with permanent 'auth failed' -> drops below 2 -> error
        spec2 = {
            "topic": "Drop below 2",
            "problem": "Error cleanly.",
            "cwd": str(self.cwd),
            "max_rounds": 3,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        _, res2, _ = self._run_cli("drop_below_2", spec2, out_dir=self.tmp / "drop2", check_rc=1)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["outcome"], "error")
        self.assertTrue(res2["degraded"])
        self.assertEqual(res2["dropped_seats"][0]["failure_class"], "permanent")

        # Uncertain kill halts immediately on Round 1
        _, res_kill, _ = self._run_cli("uncertain_kill", spec2, out_dir=self.tmp / "ukill", check_rc=1)
        self.assertFalse(res_kill["ok"])
        self.assertEqual(res_kill["outcome"], "error")
        self.assertEqual(res_kill["rounds_completed"], 1)

    def test_10_stdin_spec_usage_checkpoint_and_claude_env(self) -> None:
        # claude_child_env allowlist
        settings = self.tmp / "settings.json"
        settings.write_text(json.dumps({
            "env": {
                "ANTHROPIC_API_KEY": "sk-allowlisted",
                "ANTHROPIC_AUTH_TOKEN": "tok-allowlisted",
                "ANTHROPIC_MODEL": "claude-opus-4-8",
                "OTHER_SECRET": "must-not-copy",
                "1ANTHROPIC_API_KEY": "must-not-copy",
            }
        }), encoding="utf-8")
        env = roundtable.claude_child_env(base_env={"PATH": "/usr/bin"}, settings_path=settings)
        self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-allowlisted")
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "tok-allowlisted")
        self.assertEqual(env["ANTHROPIC_MODEL"], "claude-opus-4-8")
        self.assertNotIn("OTHER_SECRET", env)
        self.assertNotIn("1ANTHROPIC_API_KEY", env)

        # --spec - stdin + usage surfaced + checkpointed transcript/result + zero secret leaks
        spec = {
            "topic": "Stdin and usage",
            "problem": "Test stdin spec.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-stdin"
        _, res, _ = self._run_cli("converge", spec, out_dir=out_dir, use_stdin=True, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        self.assertEqual(res["seats"][0]["usage"], {"input_tokens": 100, "output_tokens": 20, "cost_usd": 0.01})
        self.assertEqual(res["round_history"][0]["seats"]["arch"]["usage"]["cost_usd"], 0.01)
        for p in out_dir.rglob("*"):
            if p.is_file():
                self.assertNotIn("sk-test-must-not-leak-xyz", p.read_text(encoding="utf-8", errors="replace"))

    def test_11_briefs_anonymize_peer_provider_and_model(self) -> None:
        spec = roundtable.validate_spec(
            {
                "topic": "Anonymized peer debate",
                "problem": "Keep peer identities blind to provider and model.",
                "cwd": str(self.cwd),
                "max_rounds": 3,
                "seats": [
                    {"id": "arch", "role": "Architect", "provider": "gemini", "model": "gemini-neon-high", "mandate": "Design."},
                    {"id": "skep", "role": "Skeptic", "provider": "codex", "model": "gpt-5.4", "mandate": "Challenge."},
                    {"id": "ops", "role": "Ops", "provider": "claude", "model": "claude-opus-4-7", "mandate": "Operate."},
                ],
            },
            None,
            None,
        )
        forbidden = ("gemini", "codex", "claude", "gemini-neon-high", "gpt-5.4", "claude-opus-4-7")

        # Round 1 brief omits all providers and models while showing roles and seat IDs.
        r1 = roundtable.build_round1_brief(spec, spec["seats"][0])
        for token in forbidden:
            self.assertNotIn(token, r1.lower())
        for s in spec["seats"]:
            self.assertIn(s["role"], r1)
            self.assertIn(f"`{s['id']}`", r1)

        prev_results = {
            "arch": {
                "id": "arch",
                "role": "Architect",
                "provider": "gemini",
                "model": "gemini-neon-high",
                "ok": True,
                "status": "OPEN",
                "answer_text": "Use a minimal migration.",
            },
            "skep": {
                "id": "skep",
                "role": "Skeptic",
                "provider": "codex",
                "model": "gpt-5.4",
                "ok": True,
                "status": "OPEN",
                "answer_text": "Check rollback behavior.",
            },
            "ops": {
                "id": "ops",
                "role": "Ops",
                "provider": "claude",
                "model": "claude-opus-4-7",
                "ok": False,
                "status": "OPEN",
                "error": "timed out",
            },
        }
        active_ids = {"arch", "skep", "ops"}

        # Normal resumed Round 2 brief.
        r2_resumed = roundtable.build_followup_brief(spec, spec["seats"][0], 2, prev_results, active_ids, full_history=None)
        for token in forbidden:
            self.assertNotIn(token, r2_resumed.lower())
        self.assertNotIn("provider=", r2_resumed)
        self.assertIn('<<<PEER_RESPONSE role="Skeptic" seat="skep">>>', r2_resumed)
        self.assertIn("### [Ops] (`ops`) — Status: `ERROR`", r2_resumed)

        # Fresh recovery Round 2 brief.
        r2_recovery = roundtable.build_followup_brief(
            spec,
            spec["seats"][0],
            2,
            prev_results,
            active_ids,
            full_history=[{"round": 1, "seats": prev_results}],
        )
        for token in forbidden:
            self.assertNotIn(token, r2_recovery.lower())
        self.assertNotIn("provider=", r2_recovery)
        self.assertIn('<<<PEER_RESPONSE role="Architect" seat="arch">>>', r2_recovery)
        self.assertIn('<<<PEER_RESPONSE role="Skeptic" seat="skep">>>', r2_recovery)
        self.assertIn("(Seat failed [Ops / `ops`]: timed out)", r2_recovery)

        # End-to-end recovery run: briefs stay anonymized while transcript/result keep full attribution.
        e2e_spec = {
            "topic": "Anonymized recovery E2E",
            "problem": "Check generated briefs vs transcript.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-anon"
        _, res, _ = self._run_cli("recovery_context", e2e_spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        brief_files = sorted((out_dir / "briefs").glob("*.md"))
        self.assertTrue(brief_files)
        for bf in brief_files:
            content = bf.read_text(encoding="utf-8").lower()
            for token in ("gemini", "codex", "claude", "fake-gemini", "fake-codex", "provider="):
                self.assertNotIn(token, content, f"leaked {token!r} in {bf.name}")

        transcript = (out_dir / "transcript.md").read_text(encoding="utf-8")
        result_text = (out_dir / "result.json").read_text(encoding="utf-8")
        for expected in ("gemini", "codex", "fake-gemini", "fake-codex"):
            self.assertIn(expected, transcript)
            self.assertIn(expected, result_text)

    def test_12_per_seat_timeouts_and_claude_error_sanitization(self) -> None:
        spec = {
            "topic": "Per-seat timeouts",
            "problem": "Ensure per-seat timeout and r1_timeout are honored.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "timeout": 300,
            "seats": [
                {"id": "fast", "role": "Fast", "provider": "codex"},
                {"id": "slow", "role": "Slow", "provider": "claude", "r1_timeout": 1200, "timeout": 900},
            ],
        }
        out_dir = self.tmp / "out-timeouts"
        _, res, _ = self._run_cli("record_timeouts", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        self.assertEqual((out_dir / "seats" / "fast" / "a1" / "timeout-r1.txt").read_text(), "300")
        self.assertEqual((out_dir / "seats" / "fast" / "a1" / "timeout-r2.txt").read_text(), "300")
        self.assertEqual((out_dir / "seats" / "slow" / "a1" / "timeout-r1.txt").read_text(), "1200")
        self.assertEqual((out_dir / "seats" / "slow" / "a1" / "timeout-r2.txt").read_text(), "900")

        with self.assertRaises(roundtable.RoundtableError):
            roundtable.validate_spec(
                {
                    "problem": "x",
                    "cwd": str(self.cwd),
                    "seats": [
                        {"id": "a", "role": "A", "provider": "codex", "r1_timeout": 5},
                        {"id": "b", "role": "B", "provider": "gemini"},
                    ],
                },
                None,
                None,
            )

        # Benign unrecognized_model stderr is stripped on Claude timeouts, kept on non-timeout errors
        self.assertEqual(
            roundtable.sanitize_seat_error(
                "claude",
                'timed out after 600 s and was killed | stderr: [claude-code:unrecognized_model] {"model":"custom-reasoner","query_source":"sdk"}',
            ),
            "timed out after 600 s and was killed",
        )
        self.assertEqual(
            roundtable.sanitize_seat_error("claude", "auth error | stderr: bad key"),
            "auth error | stderr: bad key",
        )

        # End-to-end degraded run strips noisy Claude warning from dropped_seats error & marks transcript DEGRADED
        spec3 = {
            "topic": "Claude timeout cleanup",
            "problem": "Verify sanitized error and degraded transcript banner.",
            "cwd": str(self.cwd),
            "max_rounds": 3,
            "seats": [
                {"id": "a", "role": "A", "provider": "gemini"},
                {"id": "b", "role": "B", "provider": "codex"},
                {"id": "c", "role": "C", "provider": "claude"},
            ],
        }
        out_deg = self.tmp / "out-claude-to"
        _, res_deg, _ = self._run_cli("claude_timeout_stderr", spec3, out_dir=out_deg, check_rc=0)
        self.assertEqual(res_deg["outcome"], "converged")
        self.assertTrue(res_deg["degraded"])
        self.assertEqual(res_deg["dropped_seats"][0]["error"], "timed out after 600 s and was killed")
        transcript = (out_deg / "transcript.md").read_text(encoding="utf-8")
        self.assertIn("**DEGRADED:** 1 seat(s) dropped", transcript)

    def test_13_default_ask_script_env_and_check_available_providers(self) -> None:
        env_before = os.environ.get("COUNCIL_ASK_SCRIPT")
        try:
            os.environ["COUNCIL_ASK_SCRIPT"] = str(self.fake_ask)
            self.assertEqual(roundtable.default_ask_script(), self.fake_ask.resolve())
        finally:
            if env_before is None:
                os.environ.pop("COUNCIL_ASK_SCRIPT", None)
            else:
                os.environ["COUNCIL_ASK_SCRIPT"] = env_before

        chk = roundtable.run_check(self.fake_ask, 30)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["available_providers"], ["gemini", "codex", "claude"])

    def test_14_presets_doctor_and_claude_effort_default(self) -> None:
        proc = subprocess.run([sys.executable, str(SCRIPT_PATH), "--presets"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        presets = json.loads(proc.stdout)
        self.assertTrue(presets["ok"])
        self.assertGreaterEqual(len(presets["presets"]), 4)

        spec = roundtable.validate_spec(
            {
                "problem": "Check effort default",
                "mode": "general",
                "seats": [
                    {"id": "c1", "role": "Claude Default", "provider": "claude"},
                    {"id": "c2", "role": "Claude Explicit", "provider": "claude", "effort": "high"},
                ],
            },
            None,
            None,
        )
        self.assertEqual(spec["seats"][0]["effort"], "medium")
        self.assertEqual(spec["seats"][0]["effort_source"], "defaulted")
        self.assertEqual(spec["seats"][1]["effort"], "high")
        self.assertEqual(spec["seats"][1]["effort_source"], "user")

        doc = roundtable.run_doctor(self.fake_ask, spec)
        self.assertIn("providers", doc)
        self.assertIn("claude", doc["providers"])

    def test_15_prepare_evidence_pack_and_path_promotion(self) -> None:
        spec_raw = {
            "topic": "Prepare pack test",
            "problem": "Test context_pack and R1 path promotion.",
            "cwd": str(self.cwd),
            "context_files": [str(self.cwd / "sample.py")],
            "extra_context": "X" * 13000 + "TAIL_END_MARKER",
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        prep_dir = self.tmp / "prep-out"
        p = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--ask-script", str(self.fake_ask), "--prepare", "--out-dir", str(prep_dir), "--spec", "-"],
            input=json.dumps(spec_raw),
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        pack_file = prep_dir / "context" / "context_pack.md"
        self.assertTrue(pack_file.is_file())
        self.assertIn("TAIL_END_MARKER", pack_file.read_text(encoding="utf-8"))

        # Full run promotes cited path in R1 partial/answer cleanly
        (self.cwd / "extra.py").write_text("y = 2\n", encoding="utf-8")
        res_prom = roundtable.promote_evidence_paths(
            roundtable.validate_spec(spec_raw, None, None),
            {"skep": {"ok": True, "answer_text": "Found bug in `extra.py:1`."}},
            prep_dir / "context",
            [],
        )
        self.assertEqual(res_prom, [str((self.cwd / "extra.py").resolve())])
        self.assertTrue((prep_dir / "context" / "evidence_paths.md").is_file())

    def test_16_structured_deltas_and_partial_salvage(self) -> None:
        raw_peer = (
            "Detailed intro " * 80
            + "\nOBJECTIONS:\n- Token TTL race condition when clock drifts\nCONCESSIONS:\n- Keep SQLite store\nEVIDENCE:\n- `sample.py:1`\n"
            + "PROPOSAL: Add monotonic clock guard\nSTATUS: OPEN\n"
        )
        delta = roundtable.format_peer_delta("Skeptic", "OPEN", "Add monotonic clock guard", raw_peer, max_chars=900)
        self.assertLessEqual(len(delta), 960)
        self.assertIn("Token TTL race condition", delta)
        self.assertIn("STATUS: OPEN", delta)

        spec = {
            "topic": "Partial salvage",
            "problem": "Ensure partial output is unverified non-voting evidence.",
            "cwd": str(self.cwd),
            "max_rounds": 2,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-partial"
        _, res, _ = self._run_cli("partial_salvage", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        self.assertEqual(len(res["synthesis"]["unverified_partial_answers"]), 1)
        self.assertIn("PARTIAL_INSIGHT", res["synthesis"]["unverified_partial_answers"][0]["preview"])
        # Ensure R2 brief to peer surfaced unverified partial warning
        r2_arch = (out_dir / "briefs" / "r2-arch.md").read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED PARTIAL OUTPUT — DID NOT VOTE", r2_arch)

    def test_17_selective_sleep_ratify_and_proposal_conflict_check(self) -> None:
        spec = {
            "topic": "Selective sleep",
            "problem": "Sleep converged seat and wake/ratify on R3.",
            "cwd": str(self.cwd),
            "max_rounds": 4,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
                {"id": "ops", "role": "Ops", "provider": "claude"},
            ],
        }
        out_dir = self.tmp / "out-sleep"
        _, res, calls = self._run_cli("selective_ratify", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res["outcome"], "converged")
        # arch converged in R2 while others were OPEN -> arch slept in R3 -> woken in R4 to ratify same version
        self.assertTrue(res["round_history"][2]["seats"]["arch"]["skipped_sleep"])
        self.assertFalse(res["round_history"][3]["seats"]["arch"]["skipped_sleep"])
        self.assertEqual(res["synthesis"]["proposal_alignment"], "unanimous_exact")

        # Divergent proposals trigger warning in analyze_proposals
        div = roundtable.analyze_proposals([
            {"id": "a", "dropped": False, "proposal": "Use PostgreSQL primary queue"},
            {"id": "b", "dropped": False, "proposal": "Drop database completely and switch to static JSON files"},
        ])
        self.assertEqual(div["alignment"], "divergent")
        self.assertIsNotNone(div["divergence_warning"])

    def test_18_stalled_early_stop_and_budget_cap(self) -> None:
        spec_stall = {
            "topic": "Stall check",
            "problem": "Stop early if 2 peer rounds show zero movement.",
            "cwd": str(self.cwd),
            "max_rounds": 6,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        _, res_st, _ = self._run_cli("stalled_debate", spec_stall, out_dir=self.tmp / "out-stall", check_rc=0)
        self.assertEqual(res_st["outcome"], "stalled")
        self.assertEqual(res_st["rounds_completed"], 3)

        spec_bud = {
            "topic": "Budget check",
            "problem": "Halt before R2 when metered USD cap is reached.",
            "cwd": str(self.cwd),
            "max_rounds": 4,
            "max_cost_usd": 1.5,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "claude"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        _, res_bud, _ = self._run_cli("budget_cap", spec_bud, out_dir=self.tmp / "out-bud", check_rc=0)
        self.assertEqual(res_bud["outcome"], "cap_reached")
        self.assertEqual(res_bud["rounds_completed"], 1)
        self.assertIn("budget", res_bud["outcome_reason"])
        self.assertEqual(res_bud["synthesis"]["cost_summary"]["metered_seats"], ["arch"])
        self.assertEqual(res_bud["synthesis"]["cost_summary"]["unpriced_seats"], ["skep"])

    def test_19_session_status_and_continue_resume(self) -> None:
        spec = {
            "topic": "Resume lifecycle",
            "problem": "Pause on user_notes then continue cleanly without re-running R1.",
            "cwd": str(self.cwd),
            "max_rounds": 3,
            "seats": [
                {"id": "arch", "role": "Architect", "provider": "gemini"},
                {"id": "skep", "role": "Skeptic", "provider": "codex"},
            ],
        }
        out_dir = self.tmp / "out-cont"
        _, res1, _ = self._run_cli("user_notes", spec, out_dir=out_dir, check_rc=0)
        self.assertEqual(res1["outcome"], "paused_user_notes")
        self.assertEqual(res1["rounds_completed"], 1)

        env = dict(os.environ)
        env["RT_FAKE_MODE"] = "converge"
        st_proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--session", str(out_dir), "--status"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(st_proc.returncode, 0)
        self.assertEqual(json.loads(st_proc.stdout)["outcome"], "paused_user_notes")

        cont_proc = subprocess.run(
            [
                sys.executable, str(SCRIPT_PATH),
                "--ask-script", str(self.fake_ask),
                "--session", str(out_dir),
                "--continue",
                "--note", "Approved Redis approach",
            ],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(cont_proc.returncode, 0, cont_proc.stderr)
        res2 = json.loads(cont_proc.stdout.strip().splitlines()[-1])
        self.assertEqual(res2["outcome"], "converged")
        self.assertEqual(res2["rounds_completed"], 2)
        r2_brief = (out_dir / "briefs" / "r2-arch.md").read_text(encoding="utf-8")
        self.assertIn("Approved Redis approach", r2_brief)


if __name__ == "__main__":
    unittest.main()
