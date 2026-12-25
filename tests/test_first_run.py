"""tests/first-run.sh in a made-up home: the way of the page works, and it refuses to run
where the tool is or where nobody said that this machine is for tests."""

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import HAS_GIT, ROOT, git, plain_git


@unittest.skipUnless(HAS_GIT, "needs git")
class FirstRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.home = os.path.join(self.tmp, "home")
        self.repo = os.path.join(self.tmp, "checkout")
        os.makedirs(os.path.join(self.home, "Documents"))
        os.makedirs(os.path.join(self.tmp, "root"))
        os.makedirs(self.repo)
        for name in ("bin", "skills", "install.sh", "tests/first-run.sh"):
            src, dst = os.path.join(ROOT, name), os.path.join(self.repo, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            (shutil.copytree if os.path.isdir(src) else shutil.copy)(src, dst)
        plain = plain_git(self)
        git(self.repo, "init")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "x")
        git(self.repo, "checkout", "--detach")  # as CI leaves it: a commit on no branch
        git(self.repo, "branch", "-D", "main")
        fake = os.path.join(self.tmp, "fake")  # for crontab, launchctl, codesign and cc
        with open(fake, "w") as f:
            f.write("#!/bin/sh\necho 'crontab: no crontab for test' >&2\nexit 1\n")
        os.chmod(fake, 0o700)
        self.env = {"HOME": self.home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "CI": "true", **plain, "DISK_TOOL_ROOT": os.path.join(self.tmp, "root"),
                    "DISK_TOOL_DOCKER": "/nonexistent/docker",
                    **{"DISK_TOOL_" + name: fake
                       for name in ("CRONTAB", "LAUNCHCTL", "CODESIGN", "CC")}}

    def first_run(self):
        return subprocess.run(["sh", os.path.join(self.repo, "tests/first-run.sh")],
                              env=self.env, capture_output=True, text=True)

    def test_the_whole_way(self):
        done = self.first_run()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("all steps passed", done.stdout)
        self.assertEqual(sorted(os.listdir(self.home)),
                         [".Trash", ".config", ".local", "Documents", "Library"])
        self.assertEqual(os.listdir(os.path.join(self.home, ".Trash")), ["disk-tool-first-run"])

    def test_a_failure_names_the_step_and_what_the_tool_said(self):
        with open(os.path.join(self.repo, "bin/disk-tool"), "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = --version ] || { echo 'it broke here'; exit 5; }\n")
        git(self.repo, "commit", "-am", "broken")
        done = self.first_run()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAILED: explain (exit code 5)", done.stdout)
        self.assertIn("it broke here", done.stdout)

    def test_refuses_where_the_tool_is_and_where_it_is_no_test_machine(self):
        for path in (".local/share/disk-tool", ".config/disk-tool", ".local/state/disk-tool",
                     ".claude/skills/disk-tool", ".agents/skills/disk-tool"):
            os.makedirs(os.path.join(self.home, path))
            done = self.first_run()
            self.assertEqual(done.returncode, 2, done.stdout)
            self.assertIn(path + " is there already", done.stderr)
            os.rmdir(os.path.join(self.home, path))
        del self.env["CI"]
        done = self.first_run()
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn("CI=true", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library")))


if __name__ == "__main__":
    unittest.main()
