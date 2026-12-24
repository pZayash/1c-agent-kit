#!/usr/bin/env python3
"""Regression tests for kit-agent session-start.

Run:  python tools/kit-agent/test_kit_agent.py

The namespace check must run outside the git branch: the sandbox image has no
git, but that is exactly where a foreign-ns layout must produce a hint instead
of a silent "everything is fine" (empty output).
"""
import argparse
import contextlib
import importlib.util
import io
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent


def load_agent():
    spec = importlib.util.spec_from_file_location('kit_agent', HERE / 'kit_agent.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ka = load_agent()

FOREIGN_ERROR = (
    'ERROR: kit-layout foreign namespace: 2 kit link(s) point outside /x; '
    'refusing to relink.'
)


class SessionStartNoGitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='kit-agent-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        layout = self.tmp / 'harness' / 'tools' / 'kit-layout'
        layout.mkdir(parents=True)
        (self.tmp / 'harness' / 'tools' / 'kit-agent').mkdir(parents=True)
        # Stand-in engine: exit 2 with a FOREIGN-NS ERROR line, like the real
        # kit_layout.py in a foreign namespace.
        (layout / 'kit_layout.py').write_text(
            'import sys\n'
            f'print({FOREIGN_ERROR!r}, file=sys.stderr)\n'
            'sys.exit(2)\n',
            encoding='utf-8')

    def run_session_start(self, git):
        old = ka.GIT
        ka.GIT = git
        try:
            args = argparse.Namespace(root=str(self.tmp), harness_rel='harness')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ka.cmd_session_start(args)
            return rc, buf.getvalue()
        finally:
            ka.GIT = old

    def test_namespace_hint_without_git(self):
        rc, out = self.run_session_start(git=None)
        self.assertEqual(rc, 0)
        self.assertIn('namespace', out)
        self.assertIn('foreign namespace', out)

    def test_namespace_hint_with_git(self):
        # Same check must survive when git is present too.
        rc, out = self.run_session_start(git='/usr/bin/git')
        self.assertEqual(rc, 0)
        self.assertIn('namespace', out)


class SessionStartHooksTest(unittest.TestCase):
    """Без .pi/extensions/kit-hooks.ts (свежий worktree) — hint про setup."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='kit-agent-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / '.kit.json').write_text('{}', encoding='utf-8')

    def run_session_start(self):
        old_git = ka.GIT
        ka.GIT = None
        try:
            args = argparse.Namespace(root=str(self.tmp), harness_rel='harness')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ka.cmd_session_start(args)
            return rc, buf.getvalue()
        finally:
            ka.GIT = old_git

    def test_missing_hooks_hints_setup(self):
        rc, out = self.run_session_start()
        self.assertEqual(rc, 0)
        self.assertIn('kit-hooks', out)
        self.assertIn('submodule update --init harness', out)
        self.assertIn('bootstrap-kit.sh', out)

    def test_present_hooks_no_hint(self):
        ext = self.tmp / '.pi' / 'extensions'
        ext.mkdir(parents=True)
        (ext / 'kit-hooks.ts').write_text('// stub\n', encoding='utf-8')
        rc, out = self.run_session_start()
        self.assertEqual(rc, 0)
        self.assertNotIn('kit-hooks', out)


class SessionStartDivergedTest(unittest.TestCase):
    HEAD = 'a' * 40
    UPSTREAM = 'b' * 40

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='kit-agent-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / 'harness').mkdir(parents=True)

    def run_with_counts(self, behind, ahead):
        responses = {
            ('rev-parse', 'HEAD'): self.HEAD,
            ('ls-files', '-s', '--', 'harness'): f'160000 {self.HEAD} 0\tharness',
            ('rev-parse', '--verify', '-q', 'origin/master'): self.UPSTREAM,
            ('rev-list', '--count', 'HEAD..origin/master'): behind,
            ('rev-list', '--count', 'origin/master..HEAD'): ahead,
        }

        def fake_git(_root, *args):
            return responses.get(args)

        old_git = ka.git
        old_git_flag = ka.GIT
        ka.git = fake_git
        ka.GIT = ka.GIT or '/usr/bin/git'
        try:
            args = argparse.Namespace(root=str(self.tmp), harness_rel='harness')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ka.cmd_session_start(args)
            return rc, buf.getvalue()
        finally:
            ka.git = old_git
            ka.GIT = old_git_flag

    def test_diverged_warns_instead_of_checkout(self):
        rc, out = self.run_with_counts(behind='2', ahead='1')
        self.assertEqual(rc, 0)
        self.assertIn('разошёлся', out)
        self.assertIn('cherry-pick', out)
        self.assertNotIn('Обнови', out)

    def test_behind_only_still_suggests_checkout(self):
        rc, out = self.run_with_counts(behind='2', ahead='0')
        self.assertEqual(rc, 0)
        self.assertIn('отстал', out)
        self.assertIn('checkout origin/master', out)

    def test_ahead_only_suggests_promote(self):
        rc, out = self.run_with_counts(behind='0', ahead='1')
        self.assertEqual(rc, 0)
        self.assertIn('впереди', out)
        self.assertIn('promote', out)


class CheckIndexTest(unittest.TestCase):
    """check-index — python-порт hooks/pre-commit-harness."""

    SHA = 'a' * 40
    ZERO = '0' * 40

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='kit-agent-test-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / 'harness').mkdir(parents=True)

    def run_check_index(self, responses):
        def fake_git(_root, *args):
            return responses.get(args)

        old_git = ka.git
        ka.git = fake_git
        try:
            args = argparse.Namespace(root=str(self.tmp), harness_rel='harness')
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                rc = ka.cmd_check_index(args)
            return rc, buf.getvalue()
        finally:
            ka.git = old_git

    def test_clean_gitlink_ok(self):
        rc, _ = self.run_check_index({
            ('diff', '--cached', '--raw'):
                f':000000 160000 {self.ZERO} {self.SHA} A\tharness',
            ('ls-files', '-s', '--', 'harness'):
                f'160000 {self.SHA} 0\tharness',
        })
        self.assertEqual(rc, 0)

    def test_staged_blob_blocks(self):
        rc, err = self.run_check_index({
            ('diff', '--cached', '--raw'):
                f':000000 100644 {self.ZERO} {self.SHA} A\tharness/x.md',
            ('ls-files', '-s', '--', 'harness'):
                f'100644 {self.SHA} 0\tharness/x.md',
        })
        self.assertEqual(rc, 1)
        self.assertIn('blob', err)

    def test_gitlink_downgraded_to_blob_blocks(self):
        rc, err = self.run_check_index({
            ('diff', '--cached', '--raw'):
                f':160000 100644 {self.SHA} {self.SHA} M\tharness',
            ('ls-files', '-s', '--', 'harness'):
                f'100644 {self.SHA} 0\tharness',
        })
        self.assertEqual(rc, 1)
        self.assertIn('160000', err)

    def test_rename_into_harness_blocks(self):
        # raw rename line carries two paths; new path must also be checked
        rc, err = self.run_check_index({
            ('diff', '--cached', '--raw'):
                f':100644 100644 {self.SHA} {self.SHA} R100\told.md\tharness/y.md',
            ('ls-files', '-s', '--', 'harness'): '',
        })
        self.assertEqual(rc, 1)
        self.assertIn('harness/y.md', err)

    def test_no_harness_noop(self):
        shutil.rmtree(self.tmp / 'harness')
        rc, _ = self.run_check_index({})
        self.assertEqual(rc, 0)

    def test_git_unavailable_noop(self):
        # fake git returns None for every call → guard stays silent
        rc, _ = self.run_check_index({})
        self.assertEqual(rc, 0)


class CheckCommandCdPrefixTest(unittest.TestCase):
    """cd/git -C ломают allowlist харнесса — guard должен шуметь warn."""

    def run_check(self, cmd):
        args = argparse.Namespace(command=cmd)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ka.cmd_check_command(args)
        return rc, buf.getvalue()

    def test_git_dash_c_warns(self):
        rc, out = self.run_check("git -C harness log -1 --format='%h %s'")
        self.assertEqual(rc, 0)  # warn, not block
        self.assertIn('cd-prefix-allowlist', out)

    def test_cd_prefix_warns(self):
        for cmd in ('cd tools/x && python y.py', 'ls | cd conf',
                    'echo a; cd conf/; ls'):
            rc, out = self.run_check(cmd)
            self.assertEqual(rc, 0, cmd)
            self.assertIn('cd-prefix-allowlist', out, cmd)

    def test_plain_commands_silent(self):
        for cmd in ('git status --short --branch', 'ls conf/Catalogs/',
                    'python -c "print(\'cd x\')"',
                    'git commit -m "docs: cd prefix rule"',
                    'rg -n cd conf/ | head'):
            rc, out = self.run_check(cmd)
            self.assertEqual(rc, 0, cmd)
            self.assertNotIn('cd-prefix-allowlist', out, cmd)


class CheckCommandVerificationPipeRcTest(unittest.TestCase):
    """Exact footgun: pipeline rc laundering через tail/head + echo RC=$?."""

    def run_check(self, cmd):
        args = argparse.Namespace(command=cmd)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ka.cmd_check_command(args)
        return rc, buf.getvalue()

    def test_exact_incident_blocks(self):
        cmd = ('python tools/spec-lint/spec_lint.py check "conf/x.bsl" '
               '2>&1 | tail -6; echo "RC=$?"')
        rc, out = self.run_check(cmd)
        self.assertEqual(rc, 1)
        self.assertIn('verification-pipe-rc-laundering', out)

    def test_head_rc_capture_blocks(self):
        rc, out = self.run_check('python x.py 2>&1 | head -c 4000; echo "RC=$?"')
        self.assertEqual(rc, 1)
        self.assertIn('verification-pipe-rc-laundering', out)

    def test_and_rc_capture_blocks(self):
        rc, out = self.run_check('python x.py 2>&1 | tail -6 && echo "RC=$?"')
        self.assertEqual(rc, 1)
        self.assertIn('verification-pipe-rc-laundering', out)

    def test_exploration_pipe_without_rc_allowed(self):
        rc, out = self.run_check('rg -n foo conf 2>&1 | head -c 4000')
        self.assertEqual(rc, 0)
        self.assertNotIn('verification-pipe-rc-laundering', out)

    def test_pipefail_allowed(self):
        cmd = ('bash -o pipefail -c "python x.py 2>&1 | tail -6"; '
               'echo "RC=$?"')
        rc, out = self.run_check(cmd)
        self.assertEqual(rc, 0)
        self.assertNotIn('verification-pipe-rc-laundering', out)

    def test_pipestatus_allowed(self):
        cmd = ('python x.py 2>&1 | tail -6; status=${PIPESTATUS[0]}; '
               'echo "RC=$status"; test $? -eq 0')
        rc, out = self.run_check(cmd)
        self.assertEqual(rc, 0)
        self.assertNotIn('verification-pipe-rc-laundering', out)

    def test_evidence_runner_allowed(self):
        cmd = ('python tools/evidence-run/run_evidence.py spec-lint -- '
               'python tools/spec-lint/spec_lint.py check --path conf/x')
        rc, out = self.run_check(cmd)
        self.assertEqual(rc, 0)
        self.assertNotIn('verification-pipe-rc-laundering', out)


if __name__ == '__main__':
    unittest.main(verbosity=2)
