"""The opt-in rule for the scratch folders of idle Orca chats: each chat's folder is judged
on its own, and one a program uses, or with unsaved git work, stays."""

import json
import os
import shutil
import subprocess
import unittest
import uuid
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
        with patch.object(self.tool, "_rename_new", side_effect=PermissionError):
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
            self.assertIn("a running program uses it", left[FRESH])
        self.lsof(busy + "0", os.path.dirname(busy))  # another folder, and the one above
        self.assertEqual(self.plan()[0], {IDLE, FRESH})

    def test_a_program_that_started_after_the_dry_run(self):
        busy = self.chat()
        self.ok("scan")
        self.ok("clean")
        self.lsof(busy)
        self.assertIn("a running program uses it", self.ok("clean", "--apply"))
        self.assertTrue(os.path.exists(busy))

    def test_an_error_in_place_of_a_name_is_a_failed_look(self):
        self.chat(IDLE)
        self.ok("scan")
        for name in ("FD info error: Operation not permitted", "no more information",
                     "cwd|rtd info error: Cannot allocate memory", "vnode: Invalid argument"):
            with self.subTest(name=name):
                self.lsof("/", name)
                self.assertIn("could not see which files", self.plan()[1].get(IDLE, "it goes"))
        self.lsof("(revoked)", "vnode: FD unavailable", "vnode: process unavailable",
                  "FD info error: Invalid argument", "/tmp/FD info error: x", "->0x1234")
        self.assertEqual(self.plan()[0], {IDLE})

    def test_nothing_goes_when_the_look_fails(self):
        self.chat(IDLE)
        self.chat(FRESH)
        self.write("Library/Caches/com.example.old/blob", 100 * 1024)
        self.ok("policy", "set", "library-caches", "clean", "--older-than-days", "1")
        self.lsof(own=False)  # an answer that misses even this process
        nameless = os.path.join(self.tmp.name, "nameless")  # one with no file of it
        with open(nameless, "w") as f:
            f.write("#!/bin/sh\necho \"p$PPID\"; echo fcwd; echo p1; echo fcwd; echo n/\n")
        os.chmod(nameless, 0o755)
        for broken in (self.tool.LSOF, nameless, "/nonexistent/lsof", "/usr/bin/false"):
            self.tool.LSOF = broken
            remove, left = self.plan()
            self.assertEqual(remove, {"com.example.old"})  # the rest goes on
            self.assertEqual(set(left), {IDLE, FRESH})
            self.assertIn("could not see which files running programs use", left[IDLE])
        self.lsof(code=1)
        self.tool.LOOK_MAX_AGE = 0
        self.assertEqual(self.plan()[0], {"com.example.old"})
        with open(self.tool.LSOF + ".calls") as f:
            self.assertEqual(len(f.readlines()), 1 + 3)  # a failed look is tried again twice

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
        used, idle = uuid.uuid4().hex, uuid.uuid4().hex  # tests may run side by side
        busy = self.chat(used)
        self.chat(idle)
        proc = subprocess.Popen(["/bin/sleep", "60"], cwd=busy + "/notes")
        try:
            remove, left = self.plan()
        finally:
            proc.kill()
            proc.wait()
        self.assertEqual(remove, {idle})
        self.assertIn("a running program", left[used])

    def test_a_file_of_the_chat_open_in_a_program_elsewhere(self):
        self.tool.LSOF = "/usr/sbin/lsof"
        name = uuid.uuid4().hex
        file = self.chat(name) + "/notes/report.txt"
        with open(file) as f:
            proc = subprocess.Popen(["/bin/sleep", "60"], stdin=f, cwd="/")
        try:
            self.assertIn("a running program uses it", self.plan()[1][name])
        finally:
            proc.kill()
            proc.wait()
        self.assertEqual(self.plan()[0], {name})

    def apply_with(self, change):
        """--apply, with `change` run after all checks and before the first chat moves."""
        self.ok("scan")
        self.ok("clean")
        delete = self.tool.delete_from_trash

        def late(*args):
            change()
            return delete(*args)
        with patch.object(self.tool, "delete_from_trash", late):
            return self.ok("clean", "--apply")

    def test_checked_again_directly_before_the_move(self):
        changes = {"written": lambda chat: self.write(f"{chat}/notes/report.txt", 100 * 1024),
                   "added": lambda chat: self.write(f"{chat}/deep/er/still", 1),
                   "removed": lambda chat: os.unlink(f"{chat}/notes/report.txt")}
        for n, (what, change) in enumerate(changes.items()):
            chat = self.chat(str(n) * 32)
            self.chat(IDLE)
            out = self.apply_with(lambda: change(chat))
            self.assertIn(f"{str(n) * 32}: it changed while the clean ran", out, what)
            self.assertTrue(os.path.exists(chat))
            self.assertFalse(os.path.exists(os.path.join(self.home, SCRATCH, IDLE)))

    def test_written_between_the_last_look_and_the_move(self):
        self.ok("policy", "set", "moved-to-trash", "clean")
        chat, remove = self.chat(), self.tool.remove_item
        self.ok("scan")
        self.ok("clean")

        def late(home, path, *args, **more):  # git and lsof were asked for the last time
            self.write(f"{SCRATCH}/{IDLE}/notes/saved")
            return remove(home, path, *args, **more)
        with patch.object(self.tool, "remove_item", late):
            self.assertIn("moved to the Trash", self.ok("clean", "--apply"))
        self.assertFalse(os.path.exists(chat))
        self.shift_clock(8)
        self.assertIn("something in it was written since the clean that moved it started",
                      self.ok("clean"))
        self.ok("clean", "--apply")
        self.assertTrue(os.path.exists(os.path.join(self.home, ".Trash", IDLE, "notes/saved")))

    def test_a_private_folder_that_appears_after_the_check_is_not_looked_into(self):
        chat = self.chat()
        self.ok("private", "add", f"{SCRATCH}/{IDLE}/secret")
        out = self.apply_with(lambda: self.write(f"{SCRATCH}/{IDLE}/secret/file"))
        self.assertIn("it is or holds a private folder", out)
        self.assertTrue(os.path.exists(chat))

    def test_closed_after_the_check(self):
        chat = self.chat()
        out = self.apply_with(lambda: os.chmod(chat + "/notes", 0))
        self.assertIn("could not look inside all of it", out)
        self.assertTrue(os.path.exists(chat))

    def test_an_old_look_at_running_programs_is_not_trusted(self):
        chat = self.chat()
        self.tool.LOOK_MAX_AGE = 600
        self.apply_with(lambda: self.lsof(chat))  # the look is young: it still counts
        self.assertFalse(os.path.exists(chat))
        chat = self.chat()
        self.lsof()
        self.tool.LOOK_MAX_AGE = 0
        self.assertIn("a running program uses it", self.apply_with(lambda: self.lsof(chat)))
        self.assertTrue(os.path.exists(chat))

    def test_a_slow_look_is_not_old_when_it_arrives(self):
        self.tool.LOOK_MAX_AGE, looks, now = 5, [], [0]
        with patch.object(self.tool, "files_in_use", lambda: (looks.append(None), now.append(
                now[-1] + 20), ([], True))[2]), patch.object(self.tool.time, "monotonic", lambda: now[-1]):
            in_use = self.tool.in_use_check()
            for _ in range(3):
                self.assertIsNone(in_use("", ("a",)))
        self.assertEqual(len(looks), 1)

    def test_a_look_that_says_in_use_is_not_asked_again(self):
        looks = iter([(["/somewhere" + self.chat()[len(self.home):] + "/notes"], True)])
        self.tool.LOOK_MAX_AGE = -1
        with patch.object(self.tool, "files_in_use", lambda: next(looks, ([], True))):
            self.assertIn("a running program uses it", self.plan()[1].get(IDLE, "goes"))

    def test_other_capitals_name_the_same_chat(self):
        if not os.path.isdir(self.chat().upper()):
            self.skipTest("the disk tells capitals apart")
        self.chat(FRESH)
        self.ok("scan")
        self.ok("policy", "set", f"~/{SCRATCH}/{IDLE}".lower().replace("a", "A"), "keep")
        remove, left = self.plan()
        self.assertEqual(remove, {FRESH})
        self.assertIn("your policy says keep", left[IDLE])
        self.write("Library/Caches/com.example.old/blob", 100 * 1024)
        self.ok("scan")
        data = json.loads(self.ok("clean", "--json", "--path", "~/library/CACHES/com.Example.old"))
        self.assertEqual([r["rel"] for r in data["remove"]], ["Library/Caches/com.example.old"])

    def test_the_folder_around_the_chats_never_goes_as_a_whole(self):
        chat = self.chat()
        self.write("Library/Developer/Xcode/DerivedData/App/blob", 100 * 1024)
        self.write("Library/Application Support/other/blob", 100 * 1024)
        self.ok("scan")
        self.ok("policy", "set", f"~/{SCRATCH}/{IDLE}", "keep")
        for item in ("app-support", "library-other", "xcode-derived-data"):
            self.ok("policy", "set", item, "clean", "--older-than-days", "1")
        for named in ((), ("--path", os.path.dirname(SCRATCH), "--path", "Library/Developer")):
            remove, left = self.plan(*named)
            self.assertEqual(remove, set() if named else {"other", "App"})
            self.assertIn("chat-scratch, which is only cleaned part by part", left["orca"])
            self.assertIn("DerivedData, which is only cleaned part by part", left["Developer"])
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertTrue(os.path.exists(chat + "/notes/report.txt"))

    def test_an_entry_that_cannot_be_looked_at_keeps_the_folder(self):
        chat = self.chat()
        os.chmod(chat + "/notes", 0o400)  # names can be listed, nothing more
        remove, left = self.plan()
        self.assertEqual(remove, set())
        self.assertIn("could not look inside all of it", left[IDLE])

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
    def test_linked_worktrees_and_submodules(self):
        repo = self.clone("../elsewhere/clone")
        folders = {}
        for n, state in enumerate(("clean", "unsaved", "lost", "submodule")):
            chat = self.chat(str(n) * 32)
            folders[state] = str(n) * 32
            if state == "submodule":
                top = self.clone(f"{str(n) * 32}/clone")
                git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", repo, "sub")
                git(top, "commit", "-q", "-m", "with a submodule")
                git(top, "push", "-q", "origin", "main")
                self.write(f"{SCRATCH}/{str(n) * 32}/clone/sub/unsaved", 1)
                continue
            git(repo, "worktree", "add", "-q", "--detach", chat + "/deep/work")
            if state == "unsaved":
                self.write(f"{SCRATCH}/{str(n) * 32}/deep/work/unsaved", 1)
            if state == "lost":
                with open(chat + "/deep/work/.git", "w") as f:
                    f.write("gitdir: /nonexistent/.git/worktrees/work\n")
        remove, left = self.plan()
        self.assertEqual(remove, {folders["clean"]})
        for state, reason in (("unsaved", "/work has uncommitted changes"),
                              ("submodule", "/sub has uncommitted changes"),
                              ("lost", "/work could not be checked")):
            self.assertIn(reason, left[folders[state]], state)
        self.ok("clean")
        self.assertIn("Removed 1 item", self.ok("clean", "--apply"))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_repository_folder_in_other_capitals(self):
        if not os.path.isdir(self.home.upper()):
            self.skipTest("the disk tells capitals apart")
        elsewhere, folders = self.clone("../elsewhere/clone"), {}
        for n, state in enumerate(("pushed", "unpushed", "loose", "worktree")):
            name = folders[state] = str(n) * 32
            if state == "worktree":  # its .git is a file, deep in the folder
                repo = self.chat(name) + "/deep/er/work"
                git(elsewhere, "worktree", "add", "-q", "--detach", repo)
            else:
                repo = self.clone(f"{name}/clone", pushed=state != "unpushed")
            if state == "loose":
                git(repo, "checkout", "-q", "--detach")
            if state in ("loose", "worktree"):
                git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            os.rename(repo + "/.git", repo + "/.GIT")
            if state != "worktree":
                os.rename(repo + "/.git/HEAD", repo + "/.git/head")
                os.rename(repo + "/.git/objects", repo + "/.git/Objects")
        bare = os.path.join(self.chat("9" * 32), "work.git")
        git(self.home, "clone", "-q", "--bare", elsewhere, bare)
        os.rename(bare + "/objects", bare + "/OBJECTS")
        os.rename(bare + "/refs", bare + "/Refs")
        remove, left = self.plan()
        self.assertIn("it holds a bare git repository", left.get("9" * 32, "it goes"))
        self.assertEqual(remove, {folders["pushed"]})
        self.assertIn("not pushed", left[folders["unpushed"]])
        for state in ("loose", "worktree"):
            self.assertIn("has commits on no branch", left[folders[state]], state)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_worktree_elsewhere_keeps_its_repository(self):
        folders = {}
        for n, where in enumerate(("elsewhere", "same chat", "gone", "of a submodule", "closed",
                                   "locked", "line\nbreak", "line\rbreak",
                                   "disk away", "a disk away")):
            name = folders[where] = str(n) * 32
            repo = self.clone(f"{name}/clone")
            tree = (os.path.join(self.home, SCRATCH, name, "tree") if where == "same chat"
                    else os.path.join(self.outside, f"tree {n}"))
            tree += where[4:] if where.startswith("line") else ""
            if where == "of a submodule":
                source = self.clone("../elsewhere/clone")
                git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", source,
                    "sub")
                git(repo, "commit", "-q", "-m", "with a submodule")
                git(repo, "push", "-q", "origin", "main")
                repo += "/sub"
            git(repo, "worktree", "add", "-q", "--detach", tree)
            if where == "closed":  # what is in it can still be there, only not seen
                os.renames(tree, os.path.join(self.outside, "closed", "tree"))
                git(repo, "worktree", "repair", os.path.join(self.outside, "closed", "tree"))
                os.chmod(os.path.join(self.outside, "closed"), 0)
            if where.endswith("disk away"):  # as git notes a worktree on a disk not
                with open(f"{repo}/.git/worktrees/tree-{n}/gitdir", "w") as f:  # connected now
                    f.write(f"/Volumes/{uuid.uuid4().hex}{'' if where[0] == 'a' else '/tree'}"
                            "/.git\n")
            if where == "locked":  # for a disk that is not always there
                git(repo, "worktree", "lock", "--reason", "on a disk", tree)
            if where in ("gone", "locked"):
                shutil.rmtree(tree)
        remove, left = self.plan()
        self.assertEqual(remove, {folders["same chat"], folders["gone"]})
        self.assertIn(f"git project ~/{SCRATCH}/{'0' * 32}/clone has a worktree outside this "
                      "folder", left[folders["elsewhere"]])
        self.assertIn("/sub has a worktree outside", left[folders["of a submodule"]])
        for where in ("closed", "locked", "line\nbreak", "line\rbreak", "disk away",
                      "a disk away"):
            self.assertIn("has a worktree outside", left[folders[where]])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_chat_folder_that_is_itself_a_repository(self):
        folders = {}
        for n, state in enumerate(("pushed", "worktree inside", "unpushed", "loose",
                                   "worktree elsewhere", "worktree next to it")):
            name = folders[state] = str(n) * 32
            repo = self.clone(name, pushed=state != "unpushed")
            if state == "loose":
                git(repo, "checkout", "-q", "--detach")
                git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            if state == "worktree inside":  # below .git, where it is no unsaved file
                git(repo, "worktree", "add", "-q", "--detach", repo + "/.git/tree")
            if state == "worktree elsewhere":
                git(repo, "worktree", "add", "-q", "--detach", self.outside + "/tree")
            if state == "worktree next to it":  # its name starts with the one of the chat
                git(repo, "worktree", "add", "-q", "--detach", repo + "0")
        remove, left = self.plan()
        self.assertLessEqual({folders["pushed"], folders["worktree inside"]}, remove)
        for state, reason in (("unpushed", "has commits that are not pushed"),
                              ("loose", "has commits on no branch"),
                              ("worktree elsewhere", "has a worktree outside this folder"),
                              ("worktree next to it", "has a worktree outside this folder")):
            self.assertIn(reason, left[folders[state]], state)
        self.ok("clean")
        self.ok("clean", "--apply")
        there = set(os.listdir(os.path.join(self.home, SCRATCH)))
        self.assertFalse(there & {folders["pushed"], folders["worktree inside"]})

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_commit_only_a_worktree_names_keeps_its_repository(self):
        folders = {}
        for n, state in enumerate(("gone", "gone, pushed", "gone, in the chat", "main", "unborn",
                                   "unknown", "unreadable")):
            name = folders[state] = str(n) * 32
            repo = self.clone(f"{name}/clone")
            tree = os.path.join(self.home, SCRATCH, name, "tree") if state.endswith(
                "chat") else os.path.join(self.outside, f"tree {n}")
            git(repo, "worktree", "add", "-q", "--detach", tree)
            if state == "unborn":
                git(tree, "symbolic-ref", "HEAD", "refs/heads/new")
            elif state == "main":
                git(repo, "checkout", "-q", "--detach")
                git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            else:
                git(tree, "commit", "-q", "--allow-empty", "-m", "only here")
            if state.endswith("pushed"):
                git(tree, "push", "-q", "origin", "HEAD:refs/heads/kept")
            if state.startswith("un") and state != "unborn":
                with open(f"{repo}/.git/worktrees/tree-{n}/HEAD", "w") as f:
                    f.write("1" * 40 + "\n" if state == "unknown" else "no commit\n")
            shutil.rmtree(tree)  # git still lists it, until a prune
        remove, left = self.plan()
        self.assertEqual(remove, {folders[s] for s in ("gone, pushed", "unborn")})
        for state in ("gone", "gone, in the chat", "main"):
            self.assertIn("/clone has commits on no branch", left[folders[state]], state)
        for state in ("unknown", "unreadable"):
            self.assertIn("/clone could not be checked", left[folders[state]], state)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_commit_title_that_is_not_utf_8_does_not_stop_the_clean(self):
        for name in ("1" * 32, "2" * 32):
            repo = self.clone(f"{name}/clone")
            git(repo, "checkout", "-q", "--detach")
            if name[0] == "1":  # as other tools write one: git itself would convert it
                raw = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=repo,
                                     check=True, capture_output=True).stdout + b"caf\xe9\n"
                raw = raw.replace(b"first\n", b"")
                new = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"],
                                     cwd=repo, check=True, capture_output=True, input=raw).stdout
                git(repo, "update-ref", "--no-deref", "HEAD", new.decode().strip())
        remove, left = self.plan()
        self.assertEqual(remove, {"2" * 32})
        self.assertIn("has commits on no branch", left["1" * 32])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_other_worktrees_of_a_repository_elsewhere_do_not_count(self):
        repo, loose = self.clone("../elsewhere/clone"), os.path.join(self.outside, "loose")
        git(repo, "worktree", "add", "-q", "--detach", self.chat() + "/work")
        git(repo, "worktree", "add", "-q", "--detach", loose)
        git(loose, "commit", "-q", "--allow-empty", "-m", "stays with the repository")
        self.assertEqual(self.plan(), ({IDLE}, {}))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_git_is_asked_again_directly_before_the_move(self):
        repo, chat = self.clone("../elsewhere/clone"), self.chat()
        git(repo, "worktree", "add", "-q", "--detach", chat + "/work")
        out = self.apply_with(lambda: git(chat + "/work", "commit", "-q", "--allow-empty",
                                          "-m", "written outside the chat folder"))
        self.assertIn("/work has commits on no branch", out)
        self.assertTrue(os.path.exists(chat))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_no_answer_from_git_is_not_called_unsaved_work(self):
        self.clone(f"{IDLE}/clone")
        ask = self.tool._git
        for silent in ("log", "for-each-ref", "worktree"):
            with patch.object(self.tool, "_git", lambda repo, *argv: None if argv[0] == silent
                              else ask(repo, *argv)):
                self.assertIn("could not be checked", self.plan()[1][IDLE], silent)

    def test_one_closed_entry_keeps_only_itself(self):
        self.close(self.chat())
        self.chat(FRESH)
        remove, left = self.plan()
        self.assertEqual(remove, {FRESH})
        self.assertIn("did not let the tool look at it", left[IDLE])

    def test_what_is_no_repository_does_not_count(self):
        self.write(f"{SCRATCH}/{'1' * 32}/some/copy/.git", 10)
        self.write(f"{SCRATCH}/{'2' * 32}/some/copy/.git/leftover", 10)
        self.write(f"{SCRATCH}/{'3' * 32}/some/copy/.git/objects/x", 10)  # maybe one, broken
        closed = self.write(f"{SCRATCH}/{'4' * 32}/some/copy/.git", 10)
        os.chmod(closed, 0)
        os.symlink(self.outside, os.path.join(self.chat("5" * 32), ".git"))
        remove, left = self.plan()
        self.assertEqual(remove, {"1" * 32, "2" * 32})
        for n in "345":
            self.assertIn("could not be checked", left[n * 32])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_repository_further_up_does_not_answer(self):
        git(self.home, "init", "-q")
        with open(os.path.join(self.home, ".git/info/exclude"), "w") as f:
            f.write("*\n")
        self.write(f"{SCRATCH}/{IDLE}/copy/.git/objects/x", 10)
        self.assertIn("could not be checked", self.plan()[1][IDLE])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_bare_repository_with_a_commit_keeps_the_folder(self):
        source = self.clone("../elsewhere/clone")
        for name, rel in (("1", "store/work.git"), ("2", "pytest-of-someone/work.git")):
            git(self.home, "clone", "-q", "--bare", source,
                os.path.join(self.chat(name * 32), rel))
        bare = os.path.join(self.home, SCRATCH, "1" * 32, "store/work.git")
        git(bare, "fetch", "-q", "origin", "main:refs/remotes/origin/main")
        git(bare, "worktree", "add", "-q", "--detach", "../work")  # git lists no HEAD for bare
        git(self.home, "init", "-q", "--bare", os.path.join(self.chat("3" * 32), "empty.git"))
        self.clone(f"{'4' * 32}/clone")  # its own .git is not a bare one
        self.write(f"{SCRATCH}/{'5' * 32}/some/objects/x", 1)
        self.write(f"{SCRATCH}/{'5' * 32}/some/refs/x", 1)  # only the names of its folders
        os.unlink(os.path.join(self.chat("6" * 32), "notes/report.txt"))
        git(self.home, "clone", "-q", "--bare", source,
            os.path.join(self.home, SCRATCH, "6" * 32, "broken.git"))
        with open(os.path.join(self.home, SCRATCH, "6" * 32, "broken.git/HEAD"), "w") as f:
            f.write("nothing git knows")
        self.ok("policy", "set", "xcode-derived-data", "clean", "--older-than-days", "1")
        git(self.home, "clone", "-q", "--bare", source,
            os.path.join(self.mkdir("Library/Developer/Xcode/DerivedData/App"), "work.git"))
        remove, left = self.plan()
        self.assertEqual(remove, {"2" * 32, "3" * 32, "4" * 32, "5" * 32, "App"})
        self.assertIn("it holds a bare git repository, ~/", left["1" * 32])
        self.assertIn("could not be checked", left["6" * 32])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_bare_repository_of_links_or_in_a_git_folder_that_is_none(self):
        source, folders = self.clone("../elsewhere/clone"), {}
        for n, (what, rel) in enumerate((
                ("links", "some/where/work.git"), ("one link", "some/where/work.git"),
                ("no repository around", "backup/.git/archive.git"),
                ("two around, none a repository", "a/.git/b/.git/archive.git"),
                ("in a clone", "clone/.git/archive.git"))):
            folders[what] = str(n) * 32
            repo = os.path.join(self.chat(folders[what]), rel)
            if what == "in a clone":  # part of a repository that is checked itself
                self.clone(f"{folders[what]}/clone")
            git(self.home, "clone", "-q", "--bare", source, repo)
            for name in {"links": ("objects", "refs"), "one link": ("refs",)}.get(what, ()):
                there = os.path.join(self.home, SCRATCH, folders[what], "elsewhere-" + name)
                os.rename(os.path.join(repo, name), there)
                os.symlink(there, os.path.join(repo, name))
        folders["submodule"] = "8" * 32
        repo = self.clone(f"{folders['submodule']}/clone")
        git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", source, "sub")
        git(repo, "commit", "-q", "-m", "with a submodule")
        git(repo, "push", "-q", "origin", "main")
        self.assertTrue(os.path.isdir(repo + "/.git/modules/sub/refs"))
        remove, left = self.plan()
        self.assertEqual(remove, {folders["in a clone"], folders["submodule"]})
        for what in set(folders) - {"in a clone", "submodule"}:
            self.assertIn("it holds a bare git repository", left[folders[what]], what)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_git_answers_for_the_repository_asked_about(self):
        clean = self.clone("../elsewhere/clone")
        self.clone(f"{IDLE}/clone")
        self.write(f"{SCRATCH}/{IDLE}/clone/unsaved", 1)
        for env in ({"GIT_DIR": clean + "/.git", "GIT_WORK_TREE": clean},
                    {"GIT_WORK_TREE": clean}):
            with patch.dict(os.environ, env):
                self.assertIn("uncommitted changes", self.plan()[1][IDLE], env)
        seen = {name: "x" for name in self.tool.GIT_LOCAL_ENV}
        with patch.dict(os.environ, seen), \
                patch.object(self.tool.subprocess, "run") as run:
            run.return_value.stdout = run.return_value.stderr = b""
            self.tool._git_proc(clean, "status")
        env = run.call_args.kwargs["env"]
        self.assertFalse(set(seen) & set(env))
        self.assertEqual((env["GIT_ALLOW_PROTOCOL"], env["GIT_NO_LAZY_FETCH"]), ("", "1"))
        with patch.dict(os.environ, {"GIT_ALLOW_PROTOCOL": "file"}):
            self.assertIsNone(self.tool._git(clean, "ls-remote", "file://" + clean))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_new_file_shows_whatever_the_user_set(self):
        git(self.home, "config", "--global", "status.showUntrackedFiles", "no")
        self.clone(f"{IDLE}/clone")
        self.write(f"{SCRATCH}/{IDLE}/clone/unsaved", 1)
        self.assertIn("uncommitted changes", self.plan()[1][IDLE])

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
            return None if argv[:2] == ("log", "-n") else ask(repo, *argv)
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
    def test_only_chats_leave_out_what_pytest_made(self):
        # one row cleaned as a whole, and one cleaned part by part like the chats
        for item, folder in (("library-caches", "Caches/com.example"),
                             ("xcode-derived-data", "Developer/Xcode/DerivedData/App")):
            self.ok("policy", "set", item, "clean", "--older-than-days", "1")
            repo = self.clone(f"../../../{folder}.detached/clone")
            git(repo, "checkout", "-q", "--detach")
            git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
            self.clone(f"../../../{folder}.tests/pytest-of-someone/repo", pushed=False)
        remove, left = self.plan()
        self.assertEqual(remove, set())
        for name in ("com.example.tests", "App.tests"):
            self.assertIn("has commits that are not pushed", left[name])
        for name in ("com.example.detached", "App.detached"):
            self.assertIn("on no branch", left[name])


if __name__ == "__main__":
    unittest.main()
