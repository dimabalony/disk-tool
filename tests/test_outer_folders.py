"""Git work inside a folder that goes to the Trash as one thing. Every such folder is asked the
same questions: an app's data the user has a rule for, a cache, one part of a container, and the
scratch folder of a chat."""

import json
import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, git

APP = "Library/Containers/com.example.app"
CACHE = "Library/Caches/com.example"
PART = "Library/Developer/Xcode/DerivedData/App-abc"
CHAT = "Library/Application Support/orca/chat-scratch/" + "a" * 32
OUTER = (APP, CACHE, PART, CHAT)


def said(repo, *argv):
    return subprocess.run(["git", *argv], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()


@unittest.skipUnless(HAS_GIT, "needs git")
class OuterFolderTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(70)
        self.remotes = 0
        self.ok("policy", "init")
        for item in ("app-container", "orca-chat-scratch"):
            self.ok("policy", "set", item, "clean", "--older-than-days", "7")
        self.trash = os.path.join(self.home, ".Trash")

    def ok(self, *args):
        rc, out = self.run_tool(*args)
        self.assertEqual(rc, 0, out)
        return out

    def text(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def clone(self, rel, ignore=".env\nnode_modules/\nvendor/\n"):
        """A repository with one commit, pushed to a remote outside the home folder."""
        repo = os.path.join(self.home, rel)
        made = os.path.join(self.tmp.name, "made", str(len(ignore)))
        if not os.path.exists(made):  # once, then copied: that is much faster
            self.text(made + "/clone/.gitignore", ignore)
            self.text(made + "/clone/package.json", "{}")
            git(made, "init", "-q", "--bare", "remote.git")
            for argv in (["init"], ["add", "."], ["commit", "-m", "first"],
                         ["remote", "add", "origin", made + "/remote.git"],
                         ["push", "origin", "main"]):
                git(made + "/clone", *argv)
        os.makedirs(repo, exist_ok=True)
        shutil.copytree(made + "/clone", repo, dirs_exist_ok=True)
        self.remotes += 1
        remote = os.path.join(self.outside, f"remote-{self.remotes}.git")
        shutil.copytree(made + "/remote.git", remote)
        git(repo, "remote", "set-url", "origin", remote)
        return repo

    def commit(self, repo, title="only here"):
        git(repo, "commit", "-q", "--allow-empty", "-m", title)
        return said(repo, "rev-parse", "--short", "HEAD")

    def plan(self):
        self.ok("scan")
        data = json.loads(self.ok("clean", "--json"))
        left = {r["rel"]: r["reason"] for r in data["left_alone"]}
        return {r["rel"] for r in data["remove"]}, left

    def goes(self, *rels):
        remove, left = self.plan()
        self.assertEqual({r: left.get(r) for r in rels if r not in remove}, {})

    def stays(self, rel, *words):
        remove, left = self.plan()
        self.assertNotIn(rel, remove)
        for word in words:
            self.assertIn(word, left[rel])

    # the two cases, for every way that removes a folder

    def test_nothing_unsaved_goes(self):
        for outer in OUTER:
            self.clone(outer + "/clone")
        self.goes(*OUTER)
        self.ok("clean")
        self.assertIn("Removed 4 items", self.ok("clean", "--apply"))

    def test_a_file_git_ignores_keeps_every_outer_folder(self):
        for outer in OUTER:
            self.text(self.clone(outer + "/clone") + "/.env", "x")
        remove, left = self.plan()
        self.assertEqual(remove, set())
        for outer in OUTER:
            self.assertEqual(left[outer], f"git project ~/{outer}/clone: it holds files git "
                                          "ignores that would be lost, such as .env")

    def test_a_commit_on_no_branch_keeps_every_outer_folder(self):
        commits = {}
        for outer in OUTER:
            repo = self.clone(outer + "/clone")
            git(repo, "checkout", "-q", "--detach")
            commits[outer] = self.commit(repo)
        remove, left = self.plan()
        self.assertEqual(remove, set())
        for outer in OUTER:
            self.assertEqual(left[outer], f"git project ~/{outer}/clone has commits on no branch "
                                          f"(detached HEAD), not pushed, such as {commits[outer]}")

    def test_the_same_in_a_worktree_of_a_repository_elsewhere(self):
        repo = self.clone("elsewhere/clone")
        for outer in OUTER:
            self.mkdir(outer)
            git(repo, "worktree", "add", "-q", "--detach", f"{self.home}/{outer}/work")
        self.goes(*OUTER)
        for n, outer in enumerate(OUTER):
            work = f"{self.home}/{outer}/work"
            if n % 2:
                self.text(work + "/.env", "x")
            else:
                self.commit(work)
        remove, left = self.plan()
        self.assertEqual(remove, set())
        for n, outer in enumerate(OUTER):
            self.assertIn("such as .env" if n % 2 else "on no branch", left[outer])

    def apply_with(self, change):
        """--apply, with `change` run after all checks and before the first thing moves."""
        self.ok("scan")
        self.ok("clean")
        delete = self.tool.delete_from_trash

        def late(*args):
            change()
            return delete(*args)
        with patch.object(self.tool, "delete_from_trash", late):
            return self.ok("clean", "--apply")

    def test_asked_again_directly_before_the_move(self):
        # written in a worktree, whose commits land outside the outer folder
        repo = self.clone("elsewhere/clone")
        for outer in OUTER:
            self.mkdir(outer)
            git(repo, "worktree", "add", "-q", "--detach", f"{self.home}/{outer}/work")
        out = self.apply_with(lambda: [self.commit(f"{self.home}/{o}/work") for o in OUTER])
        self.assertEqual(out.count("/work has commits on no branch"), 4, out)
        for outer in OUTER:
            git(f"{self.home}/{outer}/work", "checkout", "-q", "main~0")
            git(f"{self.home}/{outer}/work", "reflog", "expire", "--expire=all", "HEAD")
        out = self.apply_with(lambda: [self.text(f"{self.home}/{o}/work/.env", "x")
                                       for o in OUTER])
        self.assertEqual(out.count("ignores that would be lost, such as .env"), 4, out)
        for outer in OUTER:
            self.assertTrue(os.path.exists(f"{self.home}/{outer}/work/.env"))

    def test_a_folder_picked_by_its_path(self):
        self.text(self.clone(".cache/tool/clone") + "/.env", "x")
        self.ok("scan")
        data = json.loads(self.ok("clean", "--path", ".cache/tool", "--json"))
        self.assertIn("such as .env", data["left_alone"][0]["reason"])

    # which ignored files count

    def test_build_output_comes_back_by_itself(self):
        repo = self.clone(APP + "/clone", ignore="node_modules/\n__pycache__/\n.DS_Store\n")
        self.text(repo + "/node_modules/dep/index.js", "x")
        self.text(repo + "/__pycache__/a.pyc", "x")
        self.text(repo + "/.DS_Store", "x")
        self.goes(APP)
        self.text(repo + "/node_modules/dep/.env", "x")
        self.stays(APP, "/clone: it holds node_modules/dep/.env, which git ignores")

    def test_a_folder_that_is_only_named_like_build_output(self):
        repo = self.clone(APP + "/clone", ignore="target/\n")
        self.text(repo + "/target/notes", "x")  # no Cargo.toml next to it
        self.stays(APP, "such as target/", "not build output")

    def test_a_repository_in_an_ignored_folder_is_checked_itself(self):
        repo = self.clone(APP + "/clone", ignore="node_modules/\nnested/\n")
        for rel in ("node_modules/dep", "nested"):
            self.clone(f"{APP}/clone/{rel}")
        self.goes(APP)
        inner = os.path.join(repo, "node_modules/dep")
        self.text(inner + "/.env", "x")
        self.stays(APP, "/clone/node_modules/dep: it holds files git ignores", "such as .env")
        os.unlink(inner + "/.env")
        self.text(repo + "/nested/new", "x")
        self.stays(APP, "/clone/nested has uncommitted changes")

    def test_a_repository_next_to_other_ignored_files(self):
        self.clone(APP + "/clone")
        self.clone(APP + "/clone/vendor/lib")
        self.text(os.path.join(self.home, APP, "clone/vendor/notes"), "x")
        self.stays(APP, "/clone: it holds files git ignores", "such as vendor/")

    def test_an_ignored_folder_with_a_git_folder_that_is_none(self):
        repo = self.clone(APP + "/clone")
        self.text(repo + "/vendor/.git/leftover", "x")
        self.text(repo + "/vendor/notes", "x")
        self.stays(APP, "/clone: it holds files git ignores", "such as vendor/")

    # commits that nothing but the reflog names

    def test_a_commit_that_was_left_behind(self):
        for n, how in enumerate(("checkout", "branch deleted", "reset", "tag")):
            outer = f"{APP}.{n}"
            repo = self.clone(outer + "/clone")
            if how == "branch deleted":
                git(repo, "checkout", "-q", "-b", "idea")
            elif how != "reset":
                git(repo, "checkout", "-q", "--detach")
            commit = self.commit(repo)
            if how == "tag":
                git(repo, "tag", "mine")
            if how == "reset":
                git(repo, "reset", "-q", "--hard", "HEAD~1")
            git(repo, "checkout", "-q", "main")
            if how == "branch deleted":
                git(repo, "branch", "-q", "-D", "idea")
            with self.subTest(how):
                self.stays(outer, f"git project ~/{outer}/clone made commit {commit}, which is "
                                  "on no branch now and not pushed (`git reflog` shows it)")

    def test_a_commit_that_another_one_replaced(self):
        repo = self.clone(APP + "/clone")
        self.commit(repo, "a")
        git(repo, "commit", "-q", "--allow-empty", "--amend", "-m", "b")
        git(repo, "push", "-q", "origin", "main")
        git(repo, "checkout", "-q", "-b", "side", "HEAD~1")
        self.text(repo + "/new", "x")
        git(repo, "add", "new")
        self.commit(repo, "c")
        git(repo, "checkout", "-q", "main")  # left once, before it was replaced
        git(repo, "checkout", "-q", "side")
        git(repo, "rebase", "-q", "main")
        git(repo, "push", "-q", "origin", "side")
        self.goes(APP)

    def test_a_commit_that_came_back_after_it_was_replaced(self):
        repo = self.clone(APP + "/clone")
        git(repo, "checkout", "-q", "-b", "side")
        for branch in ("main", "side"):  # the same file, so the rebase stops
            git(repo, "checkout", "-q", branch)
            self.text(repo + "/both", branch)
            git(repo, "add", "both")
            commit = self.commit(repo, branch)
        git(repo, "push", "-q", "origin", "main")
        with self.assertRaises(subprocess.CalledProcessError):
            git(repo, "rebase", "-q", "main")
        git(repo, "rebase", "--abort")
        git(repo, "reset", "-q", "--hard", "main")
        self.stays(APP, f"/clone made commit {commit}")

    def test_a_head_on_something_that_is_no_branch(self):
        repo = self.clone(APP + "/clone")
        git(repo, "symbolic-ref", "HEAD", "refs/own/line")
        commit = self.commit(repo)
        self.stays(APP, "has commits on no branch", commit)

    def test_a_commit_that_was_only_looked_at(self):
        source = self.clone("elsewhere/clone")
        git(source, "checkout", "-q", "--detach")
        self.commit(source, "a release")
        git(source, "push", "-q", "origin", "HEAD:refs/tags/v1")
        repo = self.clone(APP + "/clone")
        git(repo, "fetch", "-q", said(source, "remote", "get-url", "origin"), "tag", "v1")
        git(repo, "checkout", "-q", "v1")
        git(repo, "reset", "-q", "--hard", "main")
        git(repo, "checkout", "-q", "main")
        self.goes(APP)

    def test_a_new_line_of_history_without_a_commit(self):
        repo = self.clone(APP + "/clone")
        git(repo, "checkout", "-q", "--orphan", "new")
        git(repo, "rm", "-q", "-r", "--cached", ".")
        for name in (".gitignore", "package.json"):
            os.unlink(os.path.join(repo, name))
        self.stays(APP, "/clone could not be checked")
        shutil.rmtree(repo)
        git(self.mkdir(APP + "/empty"), "init", "-q")
        self.goes(APP)

    # what a program downloaded

    def packages(self, outer):
        """Swift packages as Xcode keeps them: a bare mirror, and a checkout at a tag that is
        on no branch."""
        source = self.clone("elsewhere/" + os.path.basename(outer))
        git(source, "checkout", "-q", "--detach")
        self.commit(source, "a release")
        git(source, "push", "-q", "origin", "HEAD:refs/tags/v1")
        mirror = self.mkdir(outer + "/SourcePackages") + "/repositories/dep"
        git(self.home, "clone", "-q", "--mirror", said(source, "remote", "get-url", "origin"),
            mirror)
        checkout = os.path.join(self.home, outer, "SourcePackages/checkouts/dep")
        git(self.home, "clone", "-q", "--shared", mirror, checkout)
        git(checkout, "checkout", "-q", "v1")
        return checkout, mirror

    def test_a_download_is_no_work_in_a_cache_only(self):
        for outer in (PART, APP):
            checkout, mirror = self.packages(outer)
        self.goes(PART)
        self.stays(APP, "/checkouts/dep has commits on no branch")
        shutil.rmtree(checkout)
        self.stays(APP, "it holds a bare git repository", "/repositories/dep")

    def test_a_tag_on_an_own_commit_in_a_cache(self):
        checkout, _mirror = self.packages(PART)
        commit = self.commit(checkout)
        git(checkout, "tag", "mine")
        self.stays(PART, f"/checkouts/dep made commit {commit}")

    def test_a_bare_repository_in_a_cache_without_a_remote(self):
        repo = self.clone("elsewhere/clone")
        bare = self.mkdir(CACHE) + "/work.git"
        git(self.home, "init", "-q", "--bare", bare)
        self.goes(CACHE)
        git(repo, "push", "-q", bare, "main:refs/remotes/origin/main")  # as cargo fetches
        self.goes(CACHE)
        self.commit(repo)
        git(repo, "push", "-q", bare, "main")
        self.stays(CACHE, f"it holds a bare git repository, ~/{CACHE}/work.git")

    # repositories that are not all in one place

    def test_a_worktree_elsewhere_needs_its_repository(self):
        repo = self.clone(APP + "/clone")
        git(repo, "worktree", "add", "-q", "--detach", self.outside + "/tree")
        self.stays(APP, "/clone has a worktree outside this folder")
        _checkout, mirror = self.packages(PART)
        git(mirror, "worktree", "add", "-q", "--detach", self.outside + "/other")
        self.stays(PART, "/repositories/dep has a worktree outside this folder")

    def test_a_git_folder_whose_files_are_elsewhere(self):
        source = self.clone("elsewhere/clone")
        for outer in (APP, CACHE):
            git(self.home, "clone", "-q", "--separate-git-dir", self.mkdir(outer) + "/work.git",
                said(source, "remote", "get-url", "origin"),
                os.path.join(self.outside, os.path.basename(outer)))
            self.stays(outer, "it holds the git folder of a project elsewhere, "
                              f"~/{outer}/work.git")

    def test_a_git_folder_elsewhere(self):
        source = self.clone("elsewhere/clone")
        repo = self.mkdir(APP) + "/clone"
        git(self.home, "clone", "-q", "--separate-git-dir", self.outside + "/work.git",
            said(source, "remote", "get-url", "origin"), repo)
        self.goes(APP)
        self.text(repo + "/.env", "x")
        self.stays(APP, "/clone: it holds files git ignores", "such as .env")

    def test_a_repository_that_keeps_its_files_elsewhere(self):
        repo, other = self.clone(APP + "/clone"), self.clone("elsewhere/clone")
        git(repo, "config", "core.worktree", other)
        self.stays(APP, "/clone keeps its files in another folder")

    def test_submodules(self):
        source, top = self.clone("elsewhere/clone"), self.clone(APP + "/clone")
        git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
            said(source, "remote", "get-url", "origin"), "sub")
        git(top, "commit", "-q", "-m", "with a submodule")
        git(top, "push", "-q", "origin", "main")
        self.goes(APP)
        self.text(top + "/sub/.env", "x")
        self.stays(APP, "/clone/sub: it holds files git ignores", "such as .env")
        os.unlink(top + "/sub/.env")
        git(top, "submodule", "deinit", "-q", "sub")
        self.goes(APP)
        git(top, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")
        commit = self.commit(top + "/sub")
        git(top, "submodule", "deinit", "-q", "-f", "sub")
        self.stays(APP, "/clone/.git/modules/sub", "on no branch", commit)

    def test_asking_git_is_no_use_of_anything(self):
        """Also of a cache that only holds the repository of a worktree in the outer folder."""
        checkout, mirror = self.packages(CACHE)
        repo = self.clone("Library/Caches/com.other/clone")
        self.text(repo + "/node_modules/dep/.gitignore", "x")
        self.mkdir(APP)
        git(repo, "worktree", "add", "-q", "--detach", f"{self.home}/{APP}/work")
        for work in (repo, mirror, checkout):
            git(work, "gc", "-q")  # packs: git maps them into memory, which moves the time
        for root, _, files in os.walk(self.home):
            for name in files:
                os.utime(os.path.join(root, name), (5, 5))
        self.goes(APP, CACHE)
        self.assertTrue(self.tool._own_reads(self.home))  # git did move some
        items = self.scan()[1]
        for rel in (CACHE, "Library/Caches/com.other"):
            self.assertEqual(items[rel]["last_used_epoch"], 5, rel)

    def test_a_folder_name_with_an_accent_of_its_own(self):
        outer = APP + ".cafe\u0301"  # two characters, which git may write as one
        self.clone(outer + "/clone")
        self.goes(outer)

    # git cannot say

    def test_a_repository_git_refuses_to_read(self):
        self.clone(APP + "/clone")
        self.clone("elsewhere/clone")
        git(self.home, "clone", "-q", "--bare", "elsewhere/clone", self.mkdir(CACHE) + "/work.git")
        with patch.dict(os.environ, {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}):
            remove, left = self.plan()
        self.assertEqual(remove, set())
        self.assertIn("/clone could not be checked", left[APP])
        self.assertIn("/work.git could not be checked", left[CACHE])

    def test_no_answer_to_one_question_is_no_yes(self):
        repo, ask = self.clone(APP + "/clone"), self.tool._git_proc
        git(repo, "checkout", "-q", "--detach")
        self.text(repo + "/node_modules/dep/index.js", "x")
        self.goes(APP)
        for silent in ("rev-parse", "status", "worktree", "log", "for-each-ref", "ls-files", "rev-list"):
            with patch.object(self.tool, "_git_proc", lambda repo, *argv, **more:
                              None if argv[0] == silent else ask(repo, *argv, **more)):
                self.stays(APP, "/clone could not be checked")
        for silent in (("log", "-g"), ("ls-files", "-z", "--others")):
            with patch.object(self.tool, "_git_proc", lambda repo, *argv, **more:
                              None if argv[:len(silent)] == silent else ask(repo, *argv, **more)):
                self.stays(APP, "git project", "could not")


if __name__ == "__main__":
    unittest.main()
