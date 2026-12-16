import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mediate.modules.git_providers.infrastructure.local_repository import LocalRepository


class LocalGitTests(unittest.TestCase):
    def test_only_exact_commits_on_current_lineage(self):
        with TemporaryDirectory() as directory:
            git = shutil.which("git")
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            def run(*args, data=b""):
                return subprocess.check_output([git, *args], input=data, cwd=directory, env=env,
                                               stderr=subprocess.DEVNULL).decode().strip()
            run("init", "--bare", "--object-format=sha1")
            tree = run("mktree")
            def commit(*parents):
                return run("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                           "commit-tree", tree, *parents, data=b"fixture")
            base = commit()
            head = commit("-p", base)
            local = LocalRepository(Path(directory), Path(git))
            self.assertEqual(local.snapshot(base, head).tree_sha, tree)
            for first, last in ((head, base), (tree, head), ("HEAD", head), ("-p", head)):
                with self.assertRaises(ValueError):
                    local.snapshot(first, last)
