"""Dependency-free Git/Verifier regression checks for the managed profile."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(ROOT / 'src' / 'backend'))
if not __package__:
    sys.path.insert(1, str(ROOT))

from modules.verification.application.verifier import Verifier
from modules.verification.testing.execution import build_process_execution


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), '-c', 'user.name=Test',
                                    '-c', 'user.email=test@example.invalid', *args], text=True).strip()


class ManagedVerifierTests(unittest.TestCase):
    def test_remote_branch_and_secret_filter(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            origin, dev, repo = root / 'origin', root / 'dev', root / 'repo'
            git(root, 'init', '--bare', '-b', 'main', str(origin))
            git(root, 'clone', str(origin), str(dev))
            (dev / 'TASKS.md').write_text('- [ ] Test\n')
            (dev / 'check.py').write_text('import os\nassert "SUPERVISOR_POSTGRES_DSN" not in os.environ\nassert "SUPERVISOR_REVIEWER_TOKEN_TEST" not in os.environ\n')
            git(dev, 'add', '.'); git(dev, 'commit', '-m', 'baseline'); git(dev, 'push', 'origin', 'main')
            sha = git(dev, 'rev-parse', 'HEAD')
            git(root, 'clone', str(origin), str(repo))
            verifier = Verifier(str(repo), '', f'"{sys.executable}" check.py', 20,
                                expected_remote=str(origin), expected_branch='main',
                                execution_factory=build_process_execution)
            with patch.dict(os.environ, {'SUPERVISOR_POSTGRES_DSN': 'sentinel', 'SUPERVISOR_REVIEWER_TOKEN_TEST': 'sentinel'}):
                self.assertEqual(verifier.verify(sha).status, 'pass')
            git(dev, 'checkout', '-b', 'other'); git(dev, 'commit', '--allow-empty', '-m', 'other')
            git(dev, 'push', 'origin', 'other'); other = git(dev, 'rev-parse', 'HEAD')
            with patch.object(verifier, "_cleanup", wraps=verifier._cleanup) as cleanup:
                self.assertEqual(verifier.verify(other).diagnostic_code, 'git_commit_outside_branch')
                cleanup.assert_not_called()
            git(repo, 'remote', 'set-url', 'origin', str(root / 'wrong'))
            with patch.object(verifier, "_cleanup", wraps=verifier._cleanup) as cleanup:
                self.assertEqual(verifier.verify(sha).diagnostic_code, 'git_remote_mismatch')
                cleanup.assert_not_called()
            self.assertEqual(git(repo, "worktree", "list", "--porcelain").count("worktree "), 1)


if __name__ == '__main__':
    unittest.main()
