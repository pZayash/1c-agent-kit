#!/usr/bin/env python3
"""Stdlib tests для run_evidence.py.

Запуск: python harness/core/tools/evidence-run/test_run_evidence.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "run_evidence.py"


class RunEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="run-evidence-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_runner(self, *args):
        return subprocess.run(
            [sys.executable, str(RUNNER), *args],
            cwd=self.tmp,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def artifacts(self):
        root = self.tmp / ".tmp" / "evidence"
        if not root.exists():
            return []
        return sorted(p for p in root.iterdir() if p.is_dir())

    def artifact(self):
        found = self.artifacts()
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_success_exact_rc_zero_and_artifact(self):
        proc = self.run_runner(
            "ok", "--", sys.executable, "-c",
            "import sys; print('out'); print('err', file=sys.stderr)",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        out = proc.stdout.decode("utf-8", "replace")
        self.assertIn("[evidence rc=0 artifact=.tmp/evidence/", out)
        self.assertIn("out", out)
        self.assertIn("err", out)

        art = self.artifact()
        self.assertEqual((art / "rc.txt").read_text(encoding="utf-8"), "0\n")
        self.assertEqual((art / "stdout.txt").read_text(encoding="utf-8").strip(), "out")
        self.assertEqual((art / "stderr.txt").read_text(encoding="utf-8").strip(), "err")
        meta = json.loads((art / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["schema_version"], 1)
        self.assertEqual(meta["label"], "ok")
        self.assertEqual(meta["rc"], 0)
        self.assertEqual(meta["argv"][:2], [sys.executable, "-c"])
        self.assertEqual(meta["cwd"], str(self.tmp))

    def test_child_nonzero_rc_preserved(self):
        proc = self.run_runner(
            "fail", "--", sys.executable, "-c", "import sys; sys.exit(3)",
        )
        self.assertEqual(proc.returncode, 3)
        self.assertIn("[evidence rc=3", proc.stdout.decode("utf-8", "replace"))
        self.assertEqual((self.artifact() / "rc.txt").read_text(encoding="utf-8"), "3\n")

    def test_unicode_and_spaces_in_argv_are_exact(self):
        arg = "файл с пробелом.bsl"
        proc = self.run_runner(
            "unicode", "--", sys.executable, "-c",
            "import sys; print(sys.argv[1])", arg,
        )
        self.assertEqual(proc.returncode, 0)
        meta = json.loads((self.artifact() / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["argv"][-1], arg)
        self.assertIn(arg, (self.artifact() / "stdout.txt").read_text(encoding="utf-8"))

    def test_bash_dash_c_rejected_before_execution(self):
        marker = self.tmp / "must-not-exist"
        proc = self.run_runner(
            "bad", "--", "bash", "-c", f"echo x > {marker}",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("opaque shell invocation is forbidden", proc.stderr.decode("utf-8", "replace"))
        self.assertFalse(marker.exists())
        self.assertEqual(self.artifacts(), [])

    def test_bash_lc_rejected(self):
        proc = self.run_runner("bad", "--", "bash", "-lc", "exit 3")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("opaque shell invocation is forbidden", proc.stderr.decode("utf-8", "replace"))

    def test_sh_c_and_full_path_shells_rejected(self):
        cases = (
            ["sh", "-c", "exit 3"],
            ["/usr/bin/bash", "-lc", "exit 3"],
            [r"C:\Program Files\Git\bin\bash.exe", "-c", "exit 3"],
        )
        for argv in cases:
            with self.subTest(argv=argv):
                proc = self.run_runner("bad", "--", *argv)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(
                    "opaque shell invocation is forbidden",
                    proc.stderr.decode("utf-8", "replace"),
                )

    def test_pipe_is_literal_argument_not_shell_pipeline(self):
        proc = self.run_runner(
            "literal", "--", sys.executable, "-c",
            "import sys; print(sys.argv[1]); sys.exit(4)", "a|b",
        )
        self.assertEqual(proc.returncode, 4)
        stdout = (self.artifact() / "stdout.txt").read_text(encoding="utf-8")
        self.assertEqual(stdout.strip(), "a|b")

    def test_large_output_tail_is_bounded_artifact_is_full(self):
        proc = self.run_runner(
            "large", "--", sys.executable, "-c",
            "print('x' * 10000)",
        )
        self.assertEqual(proc.returncode, 0)
        art = self.artifact()
        self.assertGreater((art / "stdout.txt").stat().st_size, 9000)
        summary = proc.stdout.decode("utf-8", "replace")
        self.assertLess(len(summary), 10000)
        self.assertIn("[evidence stdout-tail]", summary)

    def test_explicit_bash_script_allowed(self):
        if shutil.which("bash") is None:
            self.skipTest("bash not available")
        script = self.tmp / "script.sh"
        script.write_text("#!/usr/bin/env bash\nexit 5\n", encoding="utf-8")
        proc = self.run_runner("script", "--", "bash", "script.sh")
        self.assertEqual(proc.returncode, 5, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual((self.artifact() / "rc.txt").read_text(encoding="utf-8"), "5\n")

    def test_missing_command_is_runner_error_rc2(self):
        proc = self.run_runner(
            "missing", "--", "definitely-not-a-real-command-run-evidence",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("[evidence rc=2", proc.stdout.decode("utf-8", "replace"))
        meta = json.loads((self.artifact() / "meta.json").read_text(encoding="utf-8"))
        self.assertIn("runner_error", meta)

    def test_usage_error_without_separator(self):
        proc = self.run_runner("label", sys.executable, "-c", "print(1)")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage:", proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(self.artifacts(), [])

    def test_bad_label_rejected(self):
        proc = self.run_runner("bad label", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("label must match", proc.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
