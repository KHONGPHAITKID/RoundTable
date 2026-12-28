#!/usr/bin/env python3
"""Offline tests for roundtable's standalone Council & Roundtable Trace UI."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import ui  # noqa: E402


class RoundtableUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rt-ui-test-"))
        self.home = self.tmp / ".council"
        (self.home / "roundtables").mkdir(parents=True)
        (self.home / "rooms").mkdir(parents=True)

        # Build a realistic roundtable fixture with codex + claude (2 rounds)
        self.rt_id = "20261224-150000-ui-smoke-ab12"
        rt_dir = self.home / "roundtables" / self.rt_id
        rt_dir.mkdir()
        (rt_dir / "spec.json").write_text(json.dumps({
            "topic": "UI Smoke Debate",
            "problem": "Verify token math, Claude delta cost, and HTTP API.",
            "cwd": "/tmp/fake-repo",
            "host": "codex",
            "max_rounds": 4,
            "effective_room": "ui-smoke-room",
            "seats": [
                {"id": "auditor", "role": "Auditor", "provider": "codex", "mandate": "Audit"},
                {"id": "skeptic", "role": "Skeptic", "provider": "claude", "mandate": "Challenge"},
            ],
        }), encoding="utf-8")
        (rt_dir / "result.json").write_text(json.dumps({
            "outcome": "converged",
            "degraded": False,
            "rounds_completed": 2,
            "seats": [
                {"id": "auditor", "status": "CONVERGED", "model": "gpt-6.3-astra", "proposal": "Use Plan A"},
                {"id": "skeptic", "status": "CONVERGED", "model": "claude-opus-4-7", "proposal": "Use Plan A"},
            ],
        }), encoding="utf-8")
        (rt_dir / "transcript.md").write_text("# Transcript\n\nAll agreed on Plan A.\n", encoding="utf-8")

        # Codex seat: cached_input_tokens must NOT be double-counted into total
        cx_dir = rt_dir / "seats" / "auditor" / "a1"
        cx_dir.mkdir(parents=True)
        (cx_dir / "meta.json").write_text(json.dumps({
            "seat": "codex",
            "model": "gpt-6.3-astra",
            "rounds": [
                {"round": 1, "ok": True, "seconds": 12.0, "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}},
                {"round": 2, "ok": True, "seconds": 8.0, "usage": {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 50}},
            ],
        }), encoding="utf-8")
        (cx_dir / "r1-brief.md").write_text("# R1 Brief\n", encoding="utf-8")
        (cx_dir / "r1-answer.md").write_text("PROPOSAL: Use Plan A\nSTATUS: OPEN\n", encoding="utf-8")
        (cx_dir / "r1-events.jsonl").write_text(
            json.dumps({"type": "item.completed", "item": {"id": "1", "type": "command_execution", "command": "/bin/bash -lc 'git status'", "exit_code": 0}}) + "\n",
            encoding="utf-8",
        )
        (cx_dir / "r2-brief.md").write_text("# R2 Brief\n", encoding="utf-8")
        (cx_dir / "r2-answer.md").write_text("PROPOSAL: Use Plan A\nSTATUS: CONVERGED\n", encoding="utf-8")

        # Claude seat: cumulative total_cost_usd (1.00 then 1.40 -> delta 1.00 + 0.40 = 1.40)
        cl_dir = rt_dir / "seats" / "skeptic" / "a1"
        cl_dir.mkdir(parents=True)
        (cl_dir / "meta.json").write_text(json.dumps({
            "seat": "claude",
            "model": "claude-opus-4-7",
            "rounds": [
                {"round": 1, "ok": True, "seconds": 20.0, "usage": {"input_tokens": 500, "cache_read_input_tokens": 200, "output_tokens": 100, "cost_usd": 1.00}},
                {"round": 2, "ok": True, "seconds": 15.0, "usage": {"input_tokens": 600, "cache_read_input_tokens": 300, "output_tokens": 100, "cost_usd": 1.40}},
            ],
        }), encoding="utf-8")
        (cl_dir / "r1-brief.md").write_text("# R1 Claude\n", encoding="utf-8")
        (cl_dir / "r1-answer.md").write_text("PROPOSAL: Use Plan A\nSTATUS: OPEN\n", encoding="utf-8")
        (cl_dir / "r2-brief.md").write_text("# R2 Claude\n", encoding="utf-8")
        (cl_dir / "r2-answer.md").write_text("PROPOSAL: Use Plan A\nSTATUS: CONVERGED\n", encoding="utf-8")

        # Owned room must be deduplicated when listing
        owned_room = self.home / "rooms" / "ui-smoke-room"
        owned_room.mkdir()
        (owned_room / "room.json").write_text(json.dumps({"name": "ui-smoke-room"}), encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_list_detail_tokens_and_claude_cost_delta(self) -> None:
        lst = ui.list_council_sessions(self.home)
        self.assertEqual(len(lst["sessions"]), 1)
        s = lst["sessions"][0]
        self.assertEqual(s["id"], f"rt:{self.rt_id}")
        # Codex total = (1000+100)+(1200+50) = 2350; Claude total = (500+200+100)+(600+300+100) = 1800 -> 4150
        self.assertEqual(s["tokens"]["total"], 4150)
        self.assertAlmostEqual(s["cost_usd"], 1.40, places=4)

        detail = ui.get_council_session(self.home, f"rt:{self.rt_id}")
        self.assertEqual(len(detail["participants"]), 2)
        cx_p = detail["participants"][0]
        self.assertEqual(cx_p["tokens"]["total"], 2350)
        self.assertEqual(cx_p["rounds"][0]["steps"][0]["text"], "git status")
        cl_p = detail["participants"][1]
        self.assertAlmostEqual(cl_p["rounds"][0]["cost_usd"], 1.00, places=4)
        self.assertAlmostEqual(cl_p["rounds"][1]["cost_usd"], 0.40, places=4)

        with self.assertRaises(ValueError):
            ui.get_council_session(self.home, "rt:../escape")

    def test_02_http_server_assets_api_and_csrf_guard(self) -> None:
        port_holder = [0]
        server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.home, port_holder))
        port = server.server_address[1]
        port_holder[0] = port
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            for path, needle in [
                ("/", b"Roundtable Trace"),
                ("/", b"roundtableHelpModal"),
                ("/ui/theme.css", b"rt-mode-bar"),
                ("/ui/hub_shim.js", b"window.Hub"),
                ("/ui/council.js", b"/api/council/sessions"),
            ]:
                with urlopen(base + path) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(needle, resp.read())

            with urlopen(base + "/api/council/sessions") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["kpis"]["total_sessions"], 1)

            with urlopen(f"{base}/api/council/session?id=rt:{self.rt_id}") as resp:
                det = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(det["title"], "UI Smoke Debate")
                self.assertIn("All agreed on Plan A", det["transcript"])

            # Valid same-origin POST note
            req = Request(
                base + "/api/council/note",
                data=json.dumps({"id": f"rt:{self.rt_id}", "text": "Check cache TTL"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with urlopen(req) as resp:
                out = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(out["ok"])
                self.assertTrue((self.home / "rooms" / "ui-smoke-room" / "inbox" / out["name"]).is_file())

            # Cross-origin POST rejected with 403
            bad_req = Request(
                base + "/api/council/note",
                data=json.dumps({"id": f"rt:{self.rt_id}", "text": "evil"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(HTTPError) as ctx:
                urlopen(bad_req)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_03_slept_round_alignment_artifacts_and_cancel_flag(self) -> None:
        rt_dir = self.home / "roundtables" / self.rt_id
        # Add Track 1-3 artifacts and R3 sleeping + R4 awake history for auditor
        res_data = json.loads((rt_dir / "result.json").read_text(encoding="utf-8"))
        res_data["outcome"] = "cap_reached"
        res_data["outcome_reason"] = "unratified sleeping seat(s) at max_rounds"
        res_data["rounds_completed"] = 4
        res_data["synthesis"] = {"open_objections": [{"id": "OBJ-1", "seat_id": "skeptic", "role": "Skeptic", "text": "Need lock"}]}
        res_data["round_history"] = [
            {"round": 1, "seats": {"auditor": {"ok": True}, "skeptic": {"ok": True}}},
            {"round": 2, "seats": {"auditor": {"ok": True}, "skeptic": {"ok": True}}},
            {"round": 3, "seats": {"auditor": {"ok": True, "skipped_sleep": True, "proposal": "Use Plan A"}, "skeptic": {"ok": True}}},
            {"round": 4, "seats": {"auditor": {"ok": True}, "skeptic": {"ok": True}}},
        ]
        (rt_dir / "result.json").write_text(json.dumps(res_data), encoding="utf-8")
        (rt_dir / "report.md").write_text("# Executive Report\nAgreed summary.\n", encoding="utf-8")
        (rt_dir / "events.jsonl").write_text(json.dumps({"event": "session_finished", "outcome": "cap_reached"}) + "\n", encoding="utf-8")
        ctx_dir = rt_dir / "context"
        ctx_dir.mkdir(exist_ok=True)
        (ctx_dir / "evidence_ledger.json").write_text(json.dumps([{"id": "EV-1", "type": "context_file"}]), encoding="utf-8")
        (ctx_dir / "evidence_rejections.json").write_text(json.dumps([{"line": 99}]), encoding="utf-8")

        # Add r3 answer on disk for auditor (which corresponds to logical round 4 since logical R3 slept!)
        cx_dir = rt_dir / "seats" / "auditor" / "a1"
        meta = json.loads((cx_dir / "meta.json").read_text(encoding="utf-8"))
        meta["rounds"].append({"round": 3, "ok": True, "seconds": 5.0, "usage": {"input_tokens": 100, "output_tokens": 20}})
        (cx_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (cx_dir / "r3-brief.md").write_text("# R4 Wake\n", encoding="utf-8")
        (cx_dir / "r3-answer.md").write_text("PROPOSAL: Use Plan A\nSTATUS: CONVERGED\n", encoding="utf-8")

        detail = ui.get_council_session(self.home, f"rt:{self.rt_id}")
        self.assertEqual(detail["session_dir"], str(rt_dir))
        self.assertFalse(detail["lease_active"])
        self.assertEqual(detail["outcome_reason"], "unratified sleeping seat(s) at max_rounds")
        self.assertIn("Executive Report", detail["report"])
        self.assertEqual(len(detail["events"]), 1)
        self.assertEqual(len(detail["evidence_ledger"]), 1)
        self.assertEqual(len(detail["evidence_rejections"]), 1)
        self.assertEqual(len(detail["open_objections"]), 1)

        aud_rounds = detail["participants"][0]["rounds"]
        self.assertEqual([r["round"] for r in aud_rounds], [1, 2, 3, 4])
        self.assertEqual(aud_rounds[2]["status"], "SLEEPING")
        self.assertTrue(aud_rounds[2]["skipped_sleep"])
        self.assertEqual(aud_rounds[3]["status"], "CONVERGED")

        # Live lease keeps session running and stop_council_session returns ok=True
        (rt_dir / "session.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        res_stop = ui.stop_council_session(self.home, f"rt:{self.rt_id}")
        self.assertTrue(res_stop["ok"])
        self.assertTrue((rt_dir / "cancel.flag").is_file())
        (rt_dir / "session.lock").unlink(missing_ok=True)

    @unittest.skipUnless(os.name == "nt", "Windows Trace UI stop")
    def test_windows_stop_reports_tree_termination_result(self) -> None:
        rt_dir = self.home / "roundtables" / self.rt_id
        lock = rt_dir / "seats" / "auditor" / "a1" / "round.lock"
        lock.write_text("123", encoding="utf-8")
        with (
            mock.patch.object(ui, "is_pid_running", return_value=True),
            mock.patch.object(ui.os, "kill") as kill_parent,
            mock.patch.object(ui, "terminate_windows_process_tree", side_effect=[True, False]) as kill_tree,
        ):
            stopped = ui.stop_council_session(self.home, f"rt:{self.rt_id}")
            failed = ui.stop_council_session(self.home, f"rt:{self.rt_id}")
        self.assertTrue(stopped["ok"])
        self.assertEqual(stopped["stopped"], 1)
        self.assertFalse(failed["ok"])
        self.assertIn("Could not confirm process tree termination", failed["detail"])
        self.assertEqual(kill_tree.call_args_list, [mock.call(123), mock.call(123)])
        kill_parent.assert_not_called()

    def test_04_cumulative_gemini_and_codex_usage_delta(self) -> None:
        rt2 = "20261228-090000-ui-cum-cd99"
        rt_dir = self.home / "roundtables" / rt2
        rt_dir.mkdir()
        (rt_dir / "spec.json").write_text(json.dumps({
            "topic": "Cumulative UI Dedup",
            "problem": "Ensure cumulative Gemini and Codex rounds show deltas.",
            "cwd": "/tmp/fake-repo",
            "host": "gemini",
            "max_rounds": 4,
            "seats": [
                {"id": "gem", "role": "Arch", "provider": "gemini"},
                {"id": "cdx", "role": "Skeptic", "provider": "codex"},
            ],
        }), encoding="utf-8")
        (rt_dir / "result.json").write_text(json.dumps({"outcome": "converged", "rounds_completed": 2, "seats": []}), encoding="utf-8")

        g_dir = rt_dir / "seats" / "gem" / "a1"
        g_dir.mkdir(parents=True)
        (g_dir / "meta.json").write_text(json.dumps({
            "seat": "gemini",
            "rounds": [
                {"round": 1, "ok": True, "seconds": 10.0, "usage": {"input_tokens": 1000, "cache_read_tokens": 2000, "output_tokens": 100}},
                {"round": 2, "ok": True, "seconds": 8.0, "usage": {"input_tokens": 1300, "cache_read_tokens": 3500, "output_tokens": 160}},
                {"round": 3, "ok": False, "seconds": 2.0, "usage": {"input_tokens": 1300, "cache_read_tokens": 3500, "output_tokens": 160}},
            ],
        }), encoding="utf-8")
        c_dir = rt_dir / "seats" / "cdx" / "a1"
        c_dir.mkdir(parents=True)
        (c_dir / "meta.json").write_text(json.dumps({
            "seat": "codex",
            "rounds": [
                {"round": 1, "ok": True, "seconds": 5.0, "usage": {"input_tokens": 500, "cached_input_tokens": 400, "output_tokens": 50}},
                {"round": 2, "ok": True, "seconds": 4.0, "usage": {"input_tokens": 800, "cached_input_tokens": 650, "output_tokens": 90}},
            ],
        }), encoding="utf-8")

        det = ui.get_council_session(self.home, f"rt:{rt2}")
        gem_p = det["participants"][0]
        cdx_p = det["participants"][1]
        # Gemini final cumulative: in=1300, cache=3500, out=160 -> total=4960 (R2 delta: 300/1500/60; R3 fail: 0)
        self.assertEqual(gem_p["tokens"]["input"], 1300)
        self.assertEqual(gem_p["tokens"]["cache_read"], 3500)
        self.assertEqual(gem_p["tokens"]["output"], 160)
        self.assertEqual(gem_p["rounds"][1]["tokens"]["input"], 300)
        self.assertEqual(gem_p["rounds"][2]["tokens"]["input"], 0)
        # Codex final cumulative: in=800, uncached_input=150, cache=650, out=90 -> total=890 (R2 delta: in=300, uncached=50, cache=250, out=40)
        self.assertEqual(cdx_p["tokens"]["input"], 800)
        self.assertEqual(cdx_p["tokens"]["uncached_input"], 150)
        self.assertEqual(cdx_p["tokens"]["output"], 90)
        self.assertEqual(cdx_p["rounds"][1]["tokens"]["input"], 300)
        self.assertEqual(cdx_p["rounds"][1]["tokens"]["uncached_input"], 50)
        self.assertEqual(det["tokens"]["uncached_input"], 1300 + 150)
        self.assertGreater(det["estimated_usd"], 0.0)
        self.assertGreater(gem_p["estimated_usd"], 0.0)
        self.assertGreater(cdx_p["estimated_usd"], 0.0)


if __name__ == "__main__":
    unittest.main()
