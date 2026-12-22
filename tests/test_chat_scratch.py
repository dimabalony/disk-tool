"""The opt-in rule for the scratch folders of idle Orca chats: each chat's folder is judged
on its own, and one a program works in, or with unsaved git work, stays."""

import json
import os
import subprocess
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, git

SCRATCH = "Library/Application Support/orca/chat-scratch"
IDLE, FRESH = "a" * 32, "b" * 32


class ChatScratchTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(8)
        self.lsof()
        self.ok("policy", "init")
        self.ok("policy", "set", "orca-chat-scratch", "clean")

    def ok(self, *args):
        rc, out = self.run_tool(*args)
        self.assertEqual(rc, 0, out)
        return out

    def lsof(self, *folders, own=True, code=0):
        """A fake lsof: this process and one more program per folder."""
        path = os.path.join(self.tmp.name, "lsof")
        lines = [f"p{n}\nfcwd\nn{folder}" for n, folder in enumerate(folders, 1)]
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho x >> \"$0.calls\"\n")
            f.write("echo \"p$PPID\"; echo fcwd; echo n/\n" if own else "")
            f.write("cat <<'EOF'\n" + "\n".join(lines) + f"\nEOF\nexit {code}\n")
        os.chmod(path, 0o755)
        self.tool.LSOF = path

    def chat(self, name=IDLE, file="notes/report.txt"):
        self.write(f"{SCRATCH}/{name}/{file}", 100 * 1024)
        return os.path.join(self.home, SCRATCH, name)

    def plan(self, *args):
        self.ok("scan")
        data = json.loads(self.ok("clean", "--json", *args))
        return ({os.path.basename(r["rel"]) for r in data["remove"]},
                {os.path.basename(r["rel"]): r["reason"] for r in data["left_alone"]})

    def test_only_the_idle_chat_goes(self):
        self.chat(IDLE)
        self.chat(FRESH, "deep/er/still/file")
        self.touch_future(f"{SCRATCH}/{FRESH}/deep/er/still", 7)  # one change deep inside
        self.write(f"{SCRATCH}/index.json")
        self.assertEqual(self.plan(), ({IDLE}, {}))
        self.ok("clean")
        self.assertIn("moved to the Trash", self.ok("clean", "--apply"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, SCRATCH))),
                         [FRESH, "index.json"])
        self.assertTrue(os.path.exists(os.path.join(self.home, ".Trash", IDLE, "notes")))

    def test_never_deleted_directly_when_the_trash_refuses(self):
        chat = self.chat()
        self.ok("scan")
        self.ok("clean")
        with patch.object(self.tool.os, "rename", side_effect=PermissionError):
            self.assertIn("could not move it to the Trash", self.ok("clean", "--apply"))
        self.assertTrue(os.path.exists(chat + "/notes/report.txt"))

    def test_off_until_the_policy_names_it(self):
        self.chat()
        self.ok("policy", "init", "--force")
        for kind in ("temp", "apps", "dev", "cache"):
            self.ok("policy", "set", kind, "clean", "--older-than-days", "1")
        self.assertNotIn(IDLE, self.plan()[0])
        self.ok("policy", "init", "--force")
        self.assertIn("7 days", self.ok("policy", "set", "orca-chat-scratch", "clean"))
        self.assertEqual(self.plan()[0], {IDLE})

    def test_only_the_default_data_folder(self):
        for app in ("orca-dev", "orca/profiles", "other"):
            self.write(f"Library/Application Support/{app}/chat-scratch/{IDLE}/file")
        self.write(f"Library/Application Support/orca/other/{IDLE}/file")
        self.assertEqual(self.plan(), (set(), {}))

    def test_a_program_working_in_it(self):
        busy = self.chat(FRESH)
        self.chat(IDLE)
        for folder in (busy, busy + "/notes", "/System/Volumes/Data" + busy):
            self.lsof(folder, "/", self.home)
            remove, left = self.plan()
            self.assertEqual(remove, {IDLE})
            self.assertIn("a running program works in it", left[FRESH])
        self.lsof(busy + "0", os.path.dirname(busy))  # another folder, and the one above
        self.assertEqual(self.plan()[0], {IDLE, FRESH})

    def test_a_program_that_started_after_the_dry_run(self):
        busy = self.chat()
        self.ok("scan")
        self.ok("clean")
        self.lsof(busy)
        self.assertIn("a running program works in it", self.ok("clean", "--apply"))
        self.assertTrue(os.path.exists(busy))

    def test_nothing_goes_when_the_look_fails(self):
        self.chat(IDLE)
        self.chat(FRESH)
        self.write("Library/Caches/com.example.old/blob", 100 * 1024)
        self.ok("policy", "set", "library-caches", "clean", "--older-than-days", "1")
        self.lsof(own=False)  # an answer that misses even this process
        for broken in (self.tool.LSOF, "/nonexistent/lsof", "/usr/bin/false"):
            self.tool.LSOF = broken
            remove, left = self.plan()
            self.assertEqual(remove, {"com.example.old"})  # the rest goes on
            self.assertEqual(set(left), {IDLE, FRESH})
            self.assertIn("could not see which folders running programs work in", left[IDLE])
        self.lsof(code=1)
        self.assertEqual(self.plan()[0], {"com.example.old"})

    def test_one_look_per_run_and_none_without_the_rule(self):
        for n in range(5):
            self.chat(str(n) * 32)
        self.assertEqual(len(self.plan()[0]), 5)
        calls = self.tool.LSOF + ".calls"
        with open(calls) as f:
            self.assertEqual(len(f.readlines()), 1)
        os.unlink(calls)
        self.ok("policy", "set", "orca-chat-scratch", "ask")
        self.plan()
        self.assertFalse(os.path.exists(calls))

    def test_the_real_look_sees_a_real_program(self):
        self.tool.LSOF = "/usr/sbin/lsof"
        busy = self.chat(FRESH)
        self.chat(IDLE)
        proc = subprocess.Popen(["/bin/sleep", "60"], cwd=busy + "/notes")
        try:
            remove, left = self.plan()
        finally:
            proc.kill()
            proc.wait()
        self.assertEqual(remove, {IDLE})
        self.assertIn("a running program", left[FRESH])

    def test_private_closed_linked_and_kept_folders_stay(self):
        self.chat("1" * 32)
        self.ok("private", "add", f"~/{SCRATCH}/{'1' * 32}/notes")
        closed = os.path.join(self.chat("2" * 32), "notes")
        os.symlink(self.outside, os.path.join(self.home, SCRATCH, "3" * 32))
        self.chat("4" * 32)
        self.chat(IDLE)
        self.ok("scan")
        self.ok("policy", "set", f"~/{SCRATCH}/{'4' * 32}", "keep")
        os.chmod(closed, 0)
        remove, left = self.plan()
        self.assertEqual(remove, {IDLE})
        self.assertIn("private folder", left["1" * 32])
        self.assertIn("could not", left["2" * 32])
        self.assertNotIn("3" * 32, left)
        self.assertIn("your policy says keep", left["4" * 32])
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertTrue(os.path.islink(os.path.join(self.home, SCRATCH, "3" * 32)))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_git_work_keeps_the_folder(self):
        remote = os.path.join(self.outside, "remote.git")
        git(self.outside, "init", "-q", "--bare", remote)
        folders = {}
        for n, state in enumerate(("pushed", "unsaved", "unpushed", "stashed", "no remote",
                                   "empty")):
            name = str(n) * 32
            folders[state] = name
            repo = os.path.join(self.chat(name), "clone")
            os.mkdir(repo)
            git(repo, "init", "-q")
            if state == "empty":
                continue
            self.write(f"{SCRATCH}/{name}/clone/README", 10)
            git(repo, "add", ".")
            git(repo, "commit", "-q", "-m", "first")
            if state == "no remote":
                continue
            git(repo, "remote", "add", "origin", remote)
            git(repo, "push", "-q", "origin", f"main:{state}")
            if state != "pushed":
                self.write(f"{SCRATCH}/{name}/clone/README", 20)
            if state == "unpushed":
                git(repo, "commit", "-q", "-am", "second")
            if state == "stashed":
                git(repo, "stash", "-q")
        remove, left = self.plan()
        self.assertEqual(remove, {folders["pushed"], folders["empty"]})
        for state, reason in (("unsaved", "uncommitted changes"), ("unpushed", "not pushed"),
                              ("stashed", "stashed changes"), ("no remote", "not pushed")):
            self.assertIn(reason, left[folders[state]], state)

    def clone(self, rel, pushed=True):
        """A repository with one commit, pushed to a remote outside the chat folder."""
        repo = os.path.dirname(self.write(f"{SCRATCH}/{rel}/README", 10))
        git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        if pushed:
            remote = os.path.join(self.outside, rel.replace("/", "-") + ".git")
            git(self.outside, "init", "-q", "--bare", remote)
            git(repo, "remote", "add", "origin", remote)
            git(repo, "push", "-q", "origin", "main")
        return repo

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_commits_on_no_branch_keep_the_folder(self):
        for n in range(4):
            repo = self.clone(f"{str(n) * 32}/clone")
            if n:
                git(repo, "checkout", "-q", "--detach")
            if n > 1:
                git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            if n == 3:  # the same, but the remote has it
                git(repo, "push", "-q", "origin", "HEAD:refs/heads/other")
        remove, left = self.plan()
        self.assertEqual(remove, {"0" * 32, "1" * 32, "3" * 32})
        self.assertIn(f"git project ~/{SCRATCH}/{'2' * 32}/clone has commits on no branch",
                      left["2" * 32])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_commits_made_on_no_branch_after_the_dry_run(self):
        repo = self.clone(f"{IDLE}/clone")
        git(repo, "checkout", "-q", "--detach")
        self.ok("scan")
        self.ok("clean")
        git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
        self.assertIn("commits on no branch", self.ok("clean", "--apply"))
        self.assertTrue(os.path.exists(repo))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_head_git_cannot_follow_keeps_the_folder(self):
        self.clone(f"{IDLE}/clone")
        ask = self.tool._git

        def broken(repo, *argv):
            return None if argv[0] == "log" and "HEAD" in argv else ask(repo, *argv)
        git(os.path.join(self.home, SCRATCH, IDLE, "clone"), "checkout", "-q", "--detach")
        with patch.object(self.tool, "_git", broken):
            self.assertIn("could not be checked", self.plan()[1][IDLE])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_repositories_made_by_pytest_do_not_count(self):
        tests = f"{IDLE}/tmp/pytest-of-someone/pytest-0/test_x0/repo"
        self.clone(tests, pushed=False)
        self.write(f"{SCRATCH}/{tests}/unsaved", 10)
        self.clone(f"{FRESH}/pytest-of-someone/pytest-1/repo", pushed=False)
        self.clone(f"{FRESH}/work", pushed=False)  # real work next to them still counts
        names = {"1" * 32: "pytest-of-someone", "2" * 32: "my-pytest-of-x/repo",
                 "3" * 32: "pytest/repo"}  # not below a pytest-of- folder
        for name, rel in names.items():
            self.clone(f"{name}/{rel}", pushed=False)
        asked, ask = [], self.tool._git_proc

        def spy(repo, *argv, **more):
            asked.append(repo)
            return ask(repo, *argv, **more)
        with patch.object(self.tool, "_git_proc", spy):
            remove, left = self.plan()
        self.assertEqual(remove, {IDLE})
        self.assertIn("/work has commits that are not pushed", left[FRESH])
        self.assertEqual(set(left), {FRESH} | set(names))
        self.assertTrue(asked)
        self.assertFalse([r for r in asked if "/pytest-of-someone/" in r])  # never asked

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_other_rows_keep_the_check_they_had(self):
        # one row cleaned as a whole, and one cleaned part by part like the chats
        for item, folder in (("library-caches", "Caches/com.example"),
                             ("xcode-derived-data", "Developer/Xcode/DerivedData/App")):
            self.ok("policy", "set", item, "clean", "--older-than-days", "1")
            repo = self.clone(f"../../../{folder}.detached/clone")
            git(repo, "checkout", "-q", "--detach")
            git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            self.clone(f"../../../{folder}.tests/pytest-of-someone/repo", pushed=False)
        remove, left = self.plan()
        self.assertEqual(remove, {"com.example.detached", "App.detached"})
        for name in ("com.example.tests", "App.tests"):
            self.assertIn("not pushed", left[name])


if __name__ == "__main__":
    unittest.main()
