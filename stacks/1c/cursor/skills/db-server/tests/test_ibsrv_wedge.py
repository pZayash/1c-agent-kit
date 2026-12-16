#!/usr/bin/env python3
"""Unit-тесты ibsrv-wedge.py без живой ИБ/сервера."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ibsrv-wedge.py"
spec = importlib.util.spec_from_file_location("ibsrv_wedge", SCRIPT)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


class ParseSessionsTest(unittest.TestCase):
    def test_session_uuid_not_overwritten_by_infobase(self):
        text = """
session    : 11111111-1111-1111-1111-111111111111
infobase   : 22222222-2222-2222-2222-222222222222
app-id     : Designer
"""
        blocks = mod.parse_session_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["session"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(blocks[0]["infobase"], "22222222-2222-2222-2222-222222222222")

    def test_multiple_blocks_without_blank_separator(self):
        text = """session : aaa
infobase : ib
app-id : Designer
session : bbb
infobase : ib
app-id : 1CV8C
"""
        blocks = mod.parse_session_blocks(text)
        self.assertEqual([b["session"] for b in blocks], ["aaa", "bbb"])


class ClassificationTest(unittest.TestCase):
    def test_any_client_is_foreign_even_hibernate(self):
        block = {"session": "s", "app-id": "1CV8C", "hibernate": "true"}
        self.assertEqual(mod.classify_session(block, designer_process_present=False), "foreign_client")

    def test_designer_without_process_is_ghost(self):
        block = {"session": "s", "app-id": "Designer"}
        self.assertEqual(mod.classify_session(block, designer_process_present=False), "ghost_designer")

    def test_designer_with_live_process_is_active(self):
        block = {"session": "s", "app-id": "Designer"}
        self.assertEqual(mod.classify_session(block, designer_process_present=True), "active_designer")

    def test_unknown_makes_foreign_unknown(self):
        sessions = [{"session": "s", "app-id": "StrangeThing"}]
        result = mod.classify_sessions(sessions, [])
        self.assertEqual(result["foreign_sessions"], "unknown")

    def test_only_ghost_designer_is_not_foreign_active(self):
        sessions = [{"session": "s", "app-id": "Designer"}]
        result = mod.classify_sessions(sessions, [])
        self.assertEqual(result["foreign_sessions"], "no")
        self.assertEqual(result["ghost_designer_count"], 1)

    def test_redacts_password_forms(self):
        cases = [
            ("1cv8.exe DESIGNER /N user /P secret", "/P <redacted>"),
            ("1cv8.exe DESIGNER /N user /Psecret", "/P<redacted>"),
            ("ibcmd -u user -P secret", "-P <redacted>"),
        ]
        for source, expected in cases:
            got = mod.redact_secret_text(source)
            self.assertIn(expected, got)
            self.assertNotIn("secret", got)


class DeltaTest(unittest.TestCase):
    @staticmethod
    def sample(pid: int, cpu: int, read: int, write: int, db_size: int = 10, mtime: int = 1):
        return {
            "processes": [{
                "ProcessId": pid,
                "Name": "ibsrv.exe",
                "KernelModeTime": cpu,
                "UserModeTime": 0,
                "ReadOperationCount": read,
                "WriteOperationCount": write,
            }],
            "db_file": {"size": db_size, "mtime_ns": mtime},
        }

    def test_no_progress(self):
        first = self.sample(1, 1000, 5, 6)
        second = self.sample(1, 1000, 5, 6)
        self.assertFalse(mod.diff_samples(first, second, 10)["io_progress"])

    def test_io_progress(self):
        first = self.sample(1, 1000, 5, 6)
        second = self.sample(1, 1000, 6, 6)
        self.assertTrue(mod.diff_samples(first, second, 10)["io_progress"])

    def test_db_progress(self):
        first = self.sample(1, 1000, 5, 6, 10, 1)
        second = self.sample(1, 1000, 5, 6, 10, 2)
        self.assertTrue(mod.diff_samples(first, second, 10)["io_progress"])


class ProcessTargetTest(unittest.TestCase):
    def test_matches_target_pid_and_db_path_only(self):
        c = {"db_path": r"C:\Bases\dev.dt", "ib_name": "unf_2020.dev.dt"}
        self.assertTrue(mod.process_matches_target({"ProcessId": 10, "CommandLine": "ibsrv --config x"}, c, 10))
        self.assertTrue(mod.process_matches_target({"ProcessId": 11, "CommandLine": r"ibcmd --pid=10"}, c, 10))
        self.assertTrue(mod.process_matches_target({"ProcessId": 12, "CommandLine": r"1cv8 /F C:/Bases/dev.dt"}, c, 10))
        self.assertFalse(mod.process_matches_target({"ProcessId": 13, "CommandLine": r"1cv8 /F C:/Bases/other.dt"}, c, 10))


class SafetyTextTest(unittest.TestCase):
    def test_helper_has_no_mutating_action_branch(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('choices=("evidence", "health", "restart")', source)
        self.assertNotIn("session terminate", source.lower().replace("не выполняет stop/start/taskkill/session terminate/schtasks", ""))


if __name__ == "__main__":
    unittest.main()
