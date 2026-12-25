"""Git work inside a folder that goes to the Trash as one thing. Every such folder is asked the
same questions: an app's data the user has a rule for, a cache, one part of a container, and the
scratch folder of a chat."""

import base64
import contextlib
import hashlib
import json
import math
import os
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from helpers import HAS_GIT, HomeTestCase, ends_within, git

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
        self.assertEqual(out.count("on no branch"), 4, out)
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

    def test_a_folder_marked_as_a_cache_comes_back_too(self):
        repo = self.clone(APP + "/clone", ignore="own/\n")
        for name in (".pytest_cache", ".ruff_cache"):  # as the programs leave them
            self.text(f"{repo}/{name}/.gitignore", "*\n")
            self.text(f"{repo}/{name}/CACHEDIR.TAG",
                      "Signature: 8a477f597d28d172789f06886806bc55\n")
            self.text(f"{repo}/{name}/v/lastfailed", "{}")
        self.goes(APP)
        self.text(repo + "/.ruff_cache/deploy.key", "x")
        self.stays(APP, "/clone: it holds .ruff_cache/deploy.key, which git ignores")
        os.unlink(repo + "/.ruff_cache/deploy.key")
        self.text(repo + "/own/CACHEDIR.TAG", "mine")
        self.stays(APP, "such as own/")

    # the lists of public certificates that packages ship

    PACKAGES = ".venv/lib/python3.12/site-packages"

    def venv(self, outer=APP):
        """A clone with a virtual environment that git ignores. Returns its site-packages."""
        repo = self.clone(outer + "/clone", ignore="node_modules/\n.venv/\n__pycache__/\n")
        self.text(repo + "/.venv/pyvenv.cfg", "")
        self.text(f"{repo}/{self.PACKAGES}/six.py", "")
        return f"{repo}/{self.PACKAGES}"

    def install(self, site, package, *files):
        """As pip leaves a package: its files, and the list of them. Returns that."""
        rows = [f"{package}-1.0.dist-info/RECORD,,\n"]
        for rel in files:
            self.text(f"{site}/{rel}", "certificates of " + rel)
            name = f'"{rel}"' if "," in rel else rel
            rows.append(f"{name},{self.hashed(site, rel)},{os.path.getsize(f'{site}/{rel}')}\n")
        self.text(f"{site}/{package}-1.0.dist-info/RECORD", "".join(rows))
        return f"{site}/{package}-1.0.dist-info/RECORD"

    def hashed(self, site, rel, how="sha256"):
        with open(f"{site}/{rel}", "rb") as f:
            digest = hashlib.new(how, f.read()).digest()
        return f"{how}={base64.urlsafe_b64encode(digest).decode().rstrip('=')}"

    def kept(self, rel):
        self.stays(APP, f"/clone: it holds {rel}, which git ignores")

    def test_certificates_as_a_package_brought_them(self):
        site = self.venv()
        self.install(site, "certifi", "certifi/cacert.pem", "certifi/a, \u00e9.py")
        self.install(site, "grpcio", "grpc/_cython/_credentials/roots.pem")
        self.install(site, "pip", "pip/_vendor/certifi/cacert.pem")
        self.goes(APP)
        # what another version left behind says nothing against it
        self.text(site + "/certifi-0.9.dist-info/RECORD", "certifi/cacert.pem,sha256=old,1\n")
        self.goes(APP)

    def test_certificates_somebody_put_there(self):
        site = self.venv()
        self.install(site, "certifi", "certifi/cacert.pem", "certifi/my.key")
        self.kept(self.PACKAGES + "/certifi/my.key")  # a key stays a key, on a list or not
        os.unlink(site + "/certifi/my.key")
        self.goes(APP)
        root = site[:-len(self.PACKAGES)]
        for rel in (self.PACKAGES + "/certifi/roots.pem", self.PACKAGES + "/cacert.pem",
                    self.PACKAGES + "/own/roots.pem", ".venv/share/cacert.pem",
                    "__pycache__/cacert.pem", "node_modules/dep/cacert.pem"):
            self.text(root + "node_modules/dep/package.json", "{}")
            self.text(root + rel, "x")
            with self.subTest(rel):
                self.kept(rel)
            os.unlink(root + rel)
        self.goes(APP)
        self.text(site + "/certifi/cacert.pem", "one more")  # was shipped, and changed
        self.kept(self.PACKAGES + "/certifi/cacert.pem")

    def test_certificates_that_no_list_proves(self):
        site, rel = self.venv(), "certifi/cacert.pem"
        record, full = self.install(site, "certifi", rel), f"{self.PACKAGES}/certifi/cacert.pem"
        with open(record) as f:
            good = f.read()
        self.goes(APP)
        proof = self.hashed(site, rel)
        for why, text in (
                ("another path", good.replace(rel, "other/cacert.pem")),
                ("the same path below another one", good.replace(rel, "x/" + rel)),
                ("no hash", f"{rel},,\n"), ("no more than a path", rel + "\n"),
                ("another kind of hash", f"{rel},{self.hashed(site, rel, 'sha384')},\n"),
                ("no kind of hash", good.replace("sha256=", "")),
                ("the end of the hash cut off", good.replace(proof, proof[:-1])),
                ("a quote without an end", good + '"'),
                ("letters that are none", good + "\udcff,,\n")):
            with open(record, "w", errors="surrogateescape") as f:
                f.write(text)
            with self.subTest(why):
                self.kept(full)
        os.unlink(record)
        self.kept(full)  # no list at all
        self.text(site + "/list", good)
        os.symlink(site + "/list", record)
        self.kept(full)
        os.unlink(record)
        os.rename(site + "/certifi-1.0.dist-info", site + "/real")
        self.text(site + "/real/RECORD", good)
        self.kept(full)  # in a folder with another name
        os.symlink("real", site + "/certifi-1.0.dist-info")
        self.kept(full)
        os.unlink(site + "/certifi-1.0.dist-info")
        self.text(site + "/vendor/certifi-1.0.dist-info/RECORD", good)
        self.kept(full)  # not directly in site-packages
        os.rename(site + "/vendor/certifi-1.0.dist-info", site + "/certifi-1.0.dist-info")
        self.goes(APP)
        os.rename(f"{site}/{rel}", site + "/certifi/real")
        os.symlink("real", f"{site}/{rel}")
        self.kept(full)

    def test_a_list_that_is_too_long(self):
        site = self.venv()
        size = os.path.getsize(self.install(site, "certifi", "certifi/cacert.pem"))
        self.assertEqual(self.tool.RECORD_MAX, 20 * 1000 * 1000)
        for most, answer in ((size, self.goes), (size - 1, self.stays)):
            with patch.object(self.tool, "RECORD_MAX", most):
                answer(APP)

    def test_a_look_at_a_list_is_no_use(self):
        site = self.venv(CACHE)
        record = self.install(site, "certifi", "certifi/cacert.pem")
        for root, _, files in os.walk(self.home):
            for name in files:  # macOS moves a read time only when the last change is later
                os.utime(os.path.join(root, name), (5, 6))
        before = self.scan()[1][CACHE]["last_used_epoch"]
        with patch.object(self.tool, "_shipped", wraps=self.tool._shipped) as asked:
            self.goes(CACHE)
        self.assertTrue(asked.called)
        for path in (record, site + "/certifi/cacert.pem"):
            self.assertEqual(os.lstat(path).st_atime, 5, path)
        self.assertEqual(self.scan()[1][CACHE]["last_used_epoch"], before)

    def test_a_list_counts_only_in_site_packages(self):
        self.venv(CACHE)
        self.install(os.path.join(self.home, CACHE, "clone/.venv/share"), "certifi", "cacert.pem")
        self.stays(CACHE, "/clone: it holds .venv/share/cacert.pem, which git ignores")

    def test_a_certificate_no_list_names_is_not_opened(self):
        site = self.venv(CACHE)
        self.install(site, "certifi", "certifi/other.pem")
        self.text(site + "/certifi/cacert.pem", "x")
        with patch.object(self.tool, "_open_plain", wraps=self.tool._open_plain) as opened:
            self.assertFalse(self.tool._shipped(site, "certifi/cacert.pem"))
            self.assertFalse(self.tool._shipped(
                os.path.dirname(site), "site-packages/certifi/cacert.pem"))
        self.assertNotIn(site + "/certifi/cacert.pem", [c.args[0] for c in opened.call_args_list])
        self.assertEqual(list(self.tool._named_hashes(site + "/none", "x")), [])

    def test_no_proof_for_a_certificate_after_the_end(self):
        site = self.venv()
        rel = "certifi/cacert.pem"
        self.install(site, "certifi", rel)
        self.install(site, "other", "other/x.py")
        path, name = os.path.dirname(site), "site-packages/" + rel
        with open(f"{site}/{rel}", "ab") as f:
            f.write(b"x" * (3 << 20))  # more than one block
        self.text(f"{site}/certifi-1.0.dist-info/RECORD", f"{rel},{self.hashed(site, rel)},\n")
        self.assertTrue(self.tool._shipped(path, name))
        real, opened, blocks = self.tool._open_plain, [], []

        def ends(at_list, at_block, end=math.inf):
            """The time ends while a list is read, or while a block of the file is, or at `end`."""
            opened.clear()
            blocks.clear()

            def opening(where):
                f = real(where)
                opened.append(os.path.basename(where))
                if where.endswith("RECORD"):
                    if len(opened) == at_list:
                        self.tool._git_end = 0
                    return f
                read = f.read

                def reading(size):
                    blocks.append(size)
                    if len(blocks) == at_block:
                        self.tool._git_end = 0
                    return read(size)
                f = MagicMock(wraps=f, read=reading)
                f.__enter__.return_value = f
                return f
            with self.tool._git_until(end), patch.object(self.tool, "_open_plain", opening):
                return self.tool._shipped(path, name)
        self.assertTrue(ends(0, 0))
        self.assertGreater(len(blocks), 3)
        for lists in (1, 2):  # 2: the last one, so the hash is known
            self.assertFalse(ends(lists, 0))
            self.assertEqual(opened, ["RECORD"] * lists)
        with patch.object(os, "scandir", wraps=os.scandir) as listed:
            self.assertFalse(ends(0, 0, end=0))
        self.assertEqual((listed.call_count, opened), (0, []))
        self.assertFalse(ends(0, 2))
        self.assertEqual(len(blocks), 2)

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
        git(repo, "checkout", "-q", "main")
        git(repo, "reset", "-q", "--hard", "v1")
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "tag", "-d", "v1")
        self.goes(APP)

    def test_a_title_that_ends_like_a_look(self):
        repo = self.clone(APP + "/clone")
        commit = self.commit(repo, "docs: Fast-forward")
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        self.stays(APP, f"/clone made commit {commit}")

    def test_a_merge_that_only_moved_forward(self):
        repo = self.clone(APP + "/clone")
        self.fetched(repo)
        git(repo, "merge", "-q", "--ff-only", "FETCH_HEAD")
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        self.goes(APP)

    def fetched(self, repo):
        """A commit of somebody else that is on no branch of the remote, fetched by its id."""
        remote = said(repo, "remote", "get-url", "origin")
        git(remote, "config", "uploadpack.allowAnySHA1InWant", "true")
        made = said(remote, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                    "commit-tree", "-m", "theirs", "-p", "main", "main^{tree}")
        git(remote, "update-ref", "refs/pull/1/head", made)
        git(repo, "fetch", "-q", "--depth=1" if repo.endswith("shallow") else "--no-tags",
            "origin", made)
        return made

    def test_a_commit_left_in_a_worktree_that_is_gone(self):
        for outer, tree in ((APP, self.outside + "/tree"), (CACHE, self.outside + "/other"),
                            (CHAT, f"{self.home}/{CHAT}/tree")):
            repo = self.clone(outer + "/clone")
            git(repo, "worktree", "add", "-q", "--detach", tree)
            commit = self.commit(tree)
            git(tree, "reset", "-q", "--hard", "main")
            shutil.rmtree(tree)
            where = os.path.basename(tree)
            self.stays(outer, f"git project ~/{outer}/clone made commit {commit}, which is on no "
                              f"branch now and not pushed (`git reflog worktrees/{where}/HEAD` "
                              "shows it)")

    def test_a_commit_that_only_the_log_of_its_branch_names(self):
        for n, outer in enumerate(OUTER):
            repo, tree = self.clone(outer + "/clone"), f"{self.outside}/tree-{n}"
            git(repo, "worktree", "add", "-q", "-b", "side", tree)
            commit = self.commit(tree)
            git(tree, "reset", "-q", "--hard", "HEAD~1")
            git(repo, "worktree", "remove", tree)
            with self.subTest(outer):
                self.stays(outer, f"git project ~/{outer}/clone made commit {commit}, which is on "
                                  "no branch now and not pushed (`git reflog show side` shows it)")

    def test_what_the_log_of_a_branch_names_and_is_no_loss(self):
        repo, tree = self.clone(APP + "/clone"), self.outside + "/tree"
        made = self.fetched(repo)
        git(repo, "branch", "looked", made)  # and moved in each way that commits nothing
        git(repo, "branch", "-m", "looked", "side")
        git(repo, "branch", "-f", "side", "main")
        git(repo, "fetch", "-q", "origin", "refs/pull/1/head:side")
        git(repo, "branch", "-f", "side", "main")
        git(repo, "worktree", "add", "-q", tree, "side")
        self.commit(tree, "a")
        git(tree, "commit", "-q", "--allow-empty", "--amend", "-m", "b")
        git(repo, "commit", "-q", "--allow-empty", "-m", "c")
        git(tree, "rebase", "-q", "main")
        git(repo, "push", "-q", "origin", "main", "side")
        git(repo, "worktree", "remove", tree)
        self.goes(APP)

    def test_a_commit_left_in_a_worktree_on_a_branch_without_one(self):
        repo, tree = self.clone(APP + "/clone"), self.outside + "/tree"
        git(repo, "worktree", "add", "-q", "--detach", tree)
        git(tree, "symbolic-ref", "HEAD", "refs/heads/unborn")
        shutil.rmtree(tree)
        self.goes(APP)
        git(repo, "worktree", "prune")
        git(repo, "worktree", "add", "-q", "--detach", tree)
        self.commit(tree)
        git(tree, "symbolic-ref", "HEAD", "refs/heads/unborn")
        shutil.rmtree(tree)
        self.stays(APP, "/clone could not be checked")

    def test_a_worktree_that_was_only_made(self):
        repo = self.clone(APP + "/clone")
        made = self.fetched(repo)
        for tree in ("tree", "empty"):
            git(repo, "worktree", "add", "-q", "--detach", f"{self.outside}/{tree}", made)
            git(f"{self.outside}/{tree}", "checkout", "-q", "--detach", "main")
        git(self.outside + "/empty", "symbolic-ref", "HEAD", "refs/heads/unborn")
        os.unlink(repo + "/.git/worktrees/empty/logs/HEAD")
        for tree in ("tree", "empty"):
            shutil.rmtree(f"{self.outside}/{tree}")
        self.goes(APP)
        ask = lambda: self.tool.git_check(self.home, f"{self.home}/{APP}", [repo])
        self.assertIsNone(ask())
        os.chmod(repo + "/.git/worktrees", 0)  # the walk before git is asked would stop here too
        self.addCleanup(os.chmod, repo + "/.git/worktrees", 0o700)
        self.assertEqual(ask(), "could not look at the worktrees of a git project in it")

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
        self.stays(PART, "/checkouts/dep has commits on no branch", commit)

    def test_a_commit_fetched_by_its_id_into_a_cache(self):
        for outer in (CACHE, APP):  # as pre-commit does
            source = self.clone(f"elsewhere/{os.path.basename(outer)}")
            repo = self.mkdir(outer + "/shallow")
            git(repo, "init", "-q")
            git(repo, "remote", "add", "origin", said(source, "remote", "get-url", "origin"))
            self.fetched(repo)
            git(repo, "checkout", "-q", "FETCH_HEAD")
        self.goes(CACHE)
        self.stays(APP, "/shallow has commits on no branch")
        commit = self.commit(os.path.join(self.home, CACHE, "shallow"))
        self.stays(CACHE, "/shallow has commits on no branch", commit)

    def test_a_branch_that_was_only_put_on_a_fetched_commit(self):
        for outer in (CACHE, APP):  # as uv does: a store, and a clone of that without a branch
            source = self.clone(f"elsewhere/{os.path.basename(outer)}")
            store, repo = self.mkdir(outer + "/db"), f"{self.home}/{outer}/checkout"
            git(store, "init", "-q")
            git(store, "remote", "add", "origin", said(source, "remote", "get-url", "origin"))
            made = self.fetched(store)
            git(store, "remote", "remove", "origin")
            git(store, "update-ref", "refs/commit/" + made, made)
            git(self.home, "clone", "-q", "--local", store, repo)
            git(repo, "reset", "-q", "--hard", made)
        self.goes(CACHE)
        self.stays(APP, "/checkout has commits that are not pushed")
        repo = f"{self.home}/{CACHE}/checkout"
        self.commit(repo)
        self.stays(CACHE, "/checkout has commits that are not pushed")
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        self.stays(CACHE, "/checkout has commits that are not pushed")
        git(repo, "reflog", "expire", "--expire=all", "--all")  # now nothing shows a look
        self.stays(CACHE, "/checkout has commits that are not pushed")

    def test_a_branch_made_in_a_worktree_of_a_cache(self):
        repo, tree = self.clone(CACHE + "/clone"), self.outside + "/tree"
        git(repo, "worktree", "add", "-q", "-b", "side", tree)
        self.commit(tree)
        shutil.rmtree(tree)
        self.stays(CACHE, "/clone has commits that are not pushed")
        git(repo, "worktree", "prune")
        git(repo, "checkout", "-q", "side")  # now HEAD of the repository was on it, too
        git(repo, "checkout", "-q", "main")
        self.stays(CACHE, "/clone has commits that are not pushed")

    def downloaded(self, outer):
        """A clone made by git itself, so that its reflogs begin with that."""
        source = self.clone("elsewhere/" + os.path.basename(outer))
        repo = self.mkdir(outer) + "/clone"
        git(self.home, "clone", "-q", said(source, "remote", "get-url", "origin"), repo)
        return repo

    def test_own_work_in_a_cache_whose_reflog_is_cut(self):
        """git drops what is older than 90 days, or than 30 when it is on no branch now."""
        for branch in (True, False):
            for cut in ("all", "off", "middle", "end", "moved on"):
                outer = f"{CACHE}.{branch}.{cut.replace(' ', '-')}"
                repo = self.downloaded(outer)
                git(repo, "checkout", "-q", *(["-b", "own"] if branch else ["--detach"]))
                commit = self.commit(repo)
                log = repo + "/.git/logs/HEAD"
                if cut in ("all", "moved on"):  # the second: main got its entry later
                    git(repo, "reflog", "expire", "--expire=now",
                        "--all" if cut == "all" else "HEAD")
                elif cut == "off":
                    shutil.rmtree(repo + "/.git/logs")
                if cut in ("moved on", "middle"):
                    git(repo, "checkout", "-q", "main")
                    git(repo, "checkout", "-q", "own" if branch else commit)
                if cut in ("middle", "end"):
                    with open(log) as f:
                        lines = f.readlines()
                    with open(log, "w") as f:
                        f.writelines(line for line in lines if "\tcommit: " not in line)
                    if branch:  # as if that one were whole
                        shutil.copy(log, repo + "/.git/logs/refs/heads/own")
                with self.subTest(cut, branch=branch):
                    self.stays(outer, *(["has commits that are not pushed"] if branch else
                                        ["has commits on no branch", commit]))

    def test_a_pipe_in_place_of_a_reflog(self):
        repo = self.downloaded(CACHE)
        self.assertTrue(self.tool._is_download(repo, repo + "/.git"))
        for log in ("refs/heads/main", "HEAD"):
            os.unlink(f"{repo}/.git/logs/{log}")
            os.mkfifo(f"{repo}/.git/logs/{log}")
            with ends_within(20):
                self.assertFalse(self.tool._is_download(repo, repo + "/.git"))

    def test_a_branch_of_a_download_that_nothing_vouches_for(self):
        """HEAD was only put on it, and where it came from its own reflog does not say."""
        repo = self.downloaded(CACHE)
        made = self.fetched(repo)
        git(repo, "checkout", "-q", made)
        self.goes(CACHE)
        git(repo, "branch", "side")
        self.stays(CACHE, "/clone has commits that are not pushed")
        git(repo, "branch", "-q", "-D", "side")
        self.goes(CACHE)
        git(repo, "update-ref", "refs/heads/side", made)
        os.unlink(repo + "/.git/logs/refs/heads/side")
        self.stays(CACHE, "/clone has commits that are not pushed")

    def test_the_only_copy_of_a_commit_that_an_amend_replaced(self):
        repo = self.downloaded(CACHE)
        self.commit(repo)
        git(repo, "checkout", "-q", "-b", "save")
        git(repo, "checkout", "-q", "main")
        git(repo, "commit", "-q", "--allow-empty", "--amend", "-m", "better")
        git(repo, "push", "-q", "origin", "main")
        self.stays(CACHE, "/clone has commits that are not pushed")

    def test_a_stash_in_a_download(self):
        repo = self.downloaded(CACHE)
        git(repo, "checkout", "-q", self.fetched(repo))
        self.goes(CACHE)
        self.text(repo + "/package.json", "changed")
        git(repo, "stash", "-q")
        self.stays(CACHE, "/clone has stashed changes")

    def test_a_stash_in_a_bare_repository(self):
        source = self.clone("elsewhere/clone")
        for n, how in enumerate(("--bare", "--mirror")):
            outer, tree = f"{CACHE}.{n}", f"{self.outside}/tree-{n}"
            bare = self.mkdir(outer) + "/work.git"
            git(self.home, "clone", "-q", how, said(source, "remote", "get-url", "origin"), bare)
            git(bare, "worktree", "add", "-q", tree)
            self.text(tree + "/package.json", "changed")
            git(tree, "stash", "-q")
            git(bare, "worktree", "remove", "--force", tree)
            self.stays(outer, "/work.git has stashed changes")
            git(bare, "update-ref", "-d", "refs/stash")
            self.goes(outer)
            self.commit(source)  # on a branch only there: git cannot show it, as the pages say
            git(source, "push", "-q", bare, "HEAD:refs/heads/mine")
            self.goes(outer)

    def test_an_own_branch_in_a_bare_repository_that_follows_its_remote(self):
        source = self.clone("elsewhere/clone")
        bare = self.mkdir(CACHE) + "/work.git"
        git(self.home, "clone", "-q", "--bare", said(source, "remote", "get-url", "origin"), bare)
        git(bare, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
        self.goes(CACHE)
        self.commit(source)
        git(source, "push", "-q", bare, "HEAD:refs/heads/mine")
        self.stays(CACHE, "/work.git has commits that are not pushed")

    def test_a_setting_that_starts_no_program(self):
        """SwiftPM writes the first of these into every checkout."""
        repo = self.clone(APP + "/clone")
        for value in ("false", "", "no", "Off", "0"):
            git(repo, "config", "core.fsmonitor", value)
            self.goes(APP)
        for value in ("true", "/bin/hook", "false.sh"):
            git(repo, "config", "core.fsmonitor", value)
            self.stays(APP, "sets programs for git to run in its own config")
        git(repo, "config", "--unset", "core.fsmonitor")
        with open(repo + "/.git/config", "a") as f:
            f.write("[core]\n\tfsmonitor\n")  # without a value it means yes
        self.stays(APP, "sets programs for git to run in its own config")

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

    def test_a_worktree_with_a_line_end_in_its_name(self):
        for n, end in enumerate("\r\n"):
            outer, tree = f"{APP}.{n}", f"{self.outside}/line{end}end"
            repo = self.clone(outer + "/clone")
            git(repo, "worktree", "add", "-q", "--detach", tree)
            self.stays(outer, "/clone has a worktree outside this folder")
            shutil.rmtree(tree)
            self.goes(outer)

    def test_a_worktree_elsewhere_needs_a_download(self):
        repo = self.downloaded(CACHE)
        self.goes(CACHE)
        git(repo, "worktree", "add", "-q", "--detach", self.outside + "/tree")
        self.stays(CACHE, "/clone has a worktree outside this folder")

    def test_a_git_folder_whose_files_are_elsewhere(self):
        source = self.clone("elsewhere/clone")
        for outer in (APP, CACHE):
            git(self.home, "clone", "-q", "--separate-git-dir", self.mkdir(outer) + "/work.git",
                said(source, "remote", "get-url", "origin"),
                os.path.join(self.outside, os.path.basename(outer)))
            self.stays(outer, "it holds the git folder of a project elsewhere, "
                              f"~/{outer}/work.git")

    def test_a_git_folder_of_a_project_elsewhere_without_a_commit(self):
        for outer in (APP, CACHE):  # what is staged there is nowhere else
            project = os.path.join(self.outside, os.path.basename(outer))
            git(self.home, "init", "-q", "--separate-git-dir", self.mkdir(outer) + "/work.git",
                project)
            self.text(project + "/note", "x")
            git(project, "add", "note")
            self.stays(outer, "it holds the git folder of a project elsewhere, "
                              f"~/{outer}/work.git")

    def test_a_git_folder_and_its_files_in_one_outer_folder(self):
        source = self.clone("elsewhere/clone")
        for outer in (APP, CACHE):
            git(self.home, "clone", "-q", "--separate-git-dir", self.mkdir(outer) + "/work.git",
                said(source, "remote", "get-url", "origin"), f"{self.home}/{outer}/project")
        self.goes(APP, CACHE)
        for outer in (APP, CACHE):
            self.commit(f"{self.home}/{outer}/project")
            self.stays(outer, f"git project ~/{outer}/project has commits that are not pushed")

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

    def test_files_in_the_folder_of_a_submodule_without_a_checkout(self):
        source, top = self.clone("elsewhere/clone"), self.clone(APP + "/clone")
        git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
            said(source, "remote", "get-url", "origin"), "sub")
        git(top, "commit", "-q", "-m", "with a submodule")
        git(top, "push", "-q", "origin", "main")
        git(top, "submodule", "deinit", "-q", "sub")
        self.text(top + "/sub/.DS_Store", "x")
        self.goes(APP)
        self.text(top + "/sub/notes", "x")
        self.stays(APP, "/clone: it holds files in sub, the folder of a submodule that is not "
                        "checked out")
        shutil.rmtree(top + "/sub")
        self.goes(APP)
        self.text(top + "/sub", "x")
        self.stays(APP, "it holds files in sub")

    def test_a_submodule_with_a_line_end_in_its_name(self):
        source = self.clone("elsewhere/clone")
        for n, end in enumerate("\r\n"):
            outer, name = f"{APP}.{n}", f"lib{end}data"
            top = self.clone(outer + "/clone")
            git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "--name", "lib",
                said(source, "remote", "get-url", "origin"), name)
            git(top, "commit", "-q", "-m", "with a submodule")
            git(top, "push", "-q", "origin", "main")
            git(top, "submodule", "deinit", "-q", "-f", "--all")
            self.goes(outer)
            self.text(f"{top}/{name}/notes", "x")
            self.stays(outer, f"/clone: it holds files in {name}, the folder of a submodule")

    def test_a_commit_left_in_a_submodule_that_a_worktree_shares(self):
        source = self.clone("elsewhere/clone")
        for outer in (CACHE, APP):
            top = self.clone(outer + "/clone")
            git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
                said(source, "remote", "get-url", "origin"), "lib")
            git(top, "commit", "-q", "-m", "with a submodule")
            git(top, "push", "-q", "origin", "main")
            git(top + "/lib", "checkout", "-q", "--detach")
            git(top + "/lib", "worktree", "add", "-q", "--detach", f"{self.home}/{outer}/tree")
            git(top, "submodule", "deinit", "-q", "-f", "lib")
            self.goes(outer)
            git(top, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")
            commit = self.commit(top + "/lib")
            git(top + "/lib", "reset", "-q", "--hard", "HEAD~1")
            git(top, "submodule", "deinit", "-q", "-f", "lib")
            self.stays(outer, f"/clone/.git/modules/lib made commit {commit}")

    def test_a_worktree_in_a_cache_of_a_project_elsewhere_that_keeps_its_git_folder_there(self):
        source = self.clone("elsewhere/clone")
        git(self.home, "clone", "-q", "--separate-git-dir", self.mkdir(CACHE) + "/work.git",
            said(source, "remote", "get-url", "origin"), self.outside + "/project")
        git(self.outside + "/project", "worktree", "add", "-q", "--detach",
            f"{self.home}/{CACHE}/tree")
        self.stays(CACHE, f"it holds the git folder of a project elsewhere, ~/{CACHE}/work.git")

    def test_a_checkout_that_is_none_when_its_turn_comes(self):
        self.clone(APP + "/clone", ignore="nested/\n")
        nested, real, asked = self.clone(APP + "/clone/nested"), self.tool._is_repository, []

        def changing(folder):
            asked.append(folder)
            return real(folder) and (folder != nested or asked.count(nested) < 2)
        rel = os.path.relpath(nested, self.home)
        with patch.object(self.tool, "_is_repository", changing):
            self.assertEqual(self.tool.git_check(
                self.home, f"{self.home}/{APP}", [os.path.dirname(nested), nested]),
                f"git project ~/{rel} could not be checked")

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

    def test_asking_git_is_no_use_of_a_file_it_spells_another_way(self):
        repo = self.clone(CACHE + "/clone")
        names = {"Data.bin": "data.bin", "caf\u00e9.bin": "cafe\u0301.bin"}  # in the index: on disk
        for name in ("Data.bin", "cafe\u0301.bin"):
            self.text(f"{repo}/{name}", name * 9000)
        self.text(repo + "/.gitattributes", "* text=auto\n")  # git maps large files with such a rule
        git(repo, "add", ".")
        os.rename(repo + "/Data.bin", repo + "/data.bin")
        git(repo, "commit", "-q", "-m", "two large files")
        git(repo, "push", "-q", "origin", "main")
        listed = said(repo, "ls-files", "-z").split("\0")
        if not (set(names) <= set(listed) and set(names.values()) <= set(os.listdir(repo))):
            self.skipTest("this disk or git keeps one spelling")
        for root, _, files in os.walk(self.home):
            for name in files:
                os.utime(os.path.join(root, name), (5, 5))
        self.goes(CACHE)
        for name in names.values():  # git did move both
            self.assertNotEqual(os.stat(f"{repo}/{name}").st_atime, 5, name)
        self.assertEqual(self.scan()[1][CACHE]["last_used_epoch"], 5)

    def test_asking_git_is_no_use_of_what_a_repository_borrows(self):
        source, other = self.clone("elsewhere/clone"), "Library/Caches/com.\u00fc \"other\"\t\\"
        store = self.mkdir(other) + "/store.git"
        git(self.home, "clone", "-q", "--bare", said(source, "remote", "get-url", "origin"), store)
        git(store, "gc", "-q")
        git(self.home, "clone", "-q", "--shared", store, self.mkdir(APP) + "/clone")
        for root, _, files in os.walk(self.home):
            for name in files:
                os.utime(os.path.join(root, name), (5, 5))
        self.tool.git_check(self.home, f"{self.home}/{APP}", [f"{self.home}/{APP}/clone"])
        self.assertEqual(self.scan()[1][other]["last_used_epoch"], 5)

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

    def test_git_that_answers_no_more_keeps_every_outer_folder(self):
        """However many questions it answered before."""
        ask, check, asked, of = self.tool._git_proc, self.tool.git_check, [], []

        def why(count):
            def proc(*argv, **more):
                asked.append(argv)
                return ask(*argv, **more) if len(asked) <= count else None
            asked.clear()
            with patch.object(self.tool, "_git_proc", proc):
                return check(*of[-1])

        def seen(*args):
            of.append(args)
            return check(*args)

        lib = said(self.clone("made/lib"), "remote", "get-url", "origin")
        for outer in OUTER:
            with self.subTest(outer=outer):
                repo = self.clone(outer + "/clone")
                git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", lib, "lib")
                git(repo, "commit", "-q", "-m", "with a submodule")
                git(repo, "push", "-q", "origin", "main")
                tree = os.path.join(self.home, outer, "tree")
                git(repo, "worktree", "add", "-q", "--detach", tree)
                with patch.object(self.tool, "git_check", seen):
                    self.goes(outer)
                self.assertIsNone(why(math.inf))
                self.assertGreater(len(asked), 20)
                for count in range(len(asked)):
                    self.assertIsNotNone(why(count), count)

    def test_a_slow_git_gets_no_more_than_the_time_limit(self):
        for outer in OUTER:
            with self.subTest(outer=outer):
                for n in range(6):  # more than git is asked about at the same time
                    self.clone(f"{outer}/{n}")
                self.ok("scan")
                self.ok("clean")
                with self.slow_git(), ends_within(10):
                    left = json.loads(self.ok("clean", "--json", "--time-limit", "1"))["left_alone"]
                    self.ok("clean", "--apply", "--time-limit", "1")
                self.assertEqual({r["rel"]: r["reason"] for r in left},
                                 {outer: self.tool.OUT_OF_TIME})
                self.assertTrue(os.path.isdir(os.path.join(self.home, outer)))
                shutil.rmtree(os.path.join(self.home, outer))

    def without_files(self, count=6):
        """Repositories without files: of submodules that are switched off, and bare ones."""
        source, top = self.clone("elsewhere/clone"), self.clone(CACHE + "/clone")
        remote, bare = said(source, "remote", "get-url", "origin"), []
        for n in range(count):
            git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", remote, f"s{n}")
            bare.append(f"{self.mkdir(CACHE)}/bare{n}")
            git(self.home, "clone", "-q", "--mirror", remote, bare[-1])
        git(top, "commit", "-q", "-m", "with submodules")
        git(top, "push", "-q", "origin", "main")
        git(top, "submodule", "deinit", "-q", "-f", "--all")
        return {"modules": [f"{top}/.git/modules/s{n}" for n in range(count)], "bare": bare}

    def ask(self, **repositories):
        """What git_check says of the cache, asked as a plan asks."""
        with self.tool._git_until(math.inf):
            return self.tool.git_check(self.home, f"{self.home}/{CACHE}", [], item="library-caches",
                                       **repositories)

    @contextlib.contextmanager
    def time_is_over_in_walk(self, number):
        """The time for git ends in the middle of the walk `number` (from 0) over the read times.
        Gives two lists: (folder of git, folder in it) for each step, and the calls of git."""
        walk, run, steps, calls = os.walk, subprocess.run, [], []

        def walking(top, *args, **kwargs):
            for step in walk(top, *args, **kwargs):
                steps.append((top, step[0]))
                if len({top for top, _ in steps}) > number:
                    self.tool._git_end = 0
                yield step

        def running(argv, **more):
            calls.append(argv)
            return run(argv, **more)
        with patch.object(os, "walk", walking), patch.object(subprocess, "run", running):
            yield steps, calls

    def test_no_walk_and_no_git_after_the_end(self):
        """git may not follow a walk that was cut off: its reads would count as a use."""
        for kind, repos in self.without_files().items():
            with self.subTest(kind=kind):
                self.assertIsNone(self.ask(**{kind: repos}))
                with self.time_is_over_in_walk(0) as (steps, calls):
                    self.assertIsNotNone(self.ask(**{kind: repos}))
                self.assertEqual((len(steps), calls), (1, []), steps)

    def test_no_check_that_waited_begins_after_the_end(self):
        none, *others = [f"{self.mkdir(CACHE)}/{n}" for n in range(4)]
        there, asked = os.path.lexists, []

        def looking(path):
            if os.path.basename(path) == "HEAD":
                asked.append(os.path.dirname(path))
                self.tool._git_end = 0
            return there(path)
        with patch.object(self.tool, "GIT_AT_ONCE", 1), patch.object(os.path, "lexists", looking):
            self.assertEqual(self.ask(bare=[none, *others]), self.tool.OUT_OF_TIME)
        self.assertEqual(asked, [none])

    def test_what_git_read_before_the_end_is_no_use(self):
        bare = self.without_files(2)["bare"]
        for repo in bare:
            git(repo, "gc", "-q")  # packs: git maps them into memory, which moves the time
        for root, _, files in os.walk(self.home):
            for name in files:
                os.utime(os.path.join(root, name), (5, 5))
        with patch.object(self.tool, "GIT_AT_ONCE", 1), self.time_is_over_in_walk(1) as (_, calls):
            self.assertIsNotNone(self.ask(bare=bare))
        self.assertTrue(calls)
        self.assertTrue(self.tool._own_reads(self.home))  # git did move some
        self.assertEqual(self.scan()[1][CACHE]["last_used_epoch"], 5)

    def test_a_slow_walk_gets_no_more_than_the_time_limit(self):
        self.without_files()
        self.ok("scan")
        with self.slow_walk(), ends_within(10):
            left = json.loads(self.ok("clean", "--json", "--time-limit", "2"))["left_alone"]
        self.assertEqual({r["rel"]: r["reason"] for r in left}, {CACHE: self.tool.OUT_OF_TIME})

    def test_only_a_plan_shortens_the_time_of_git(self):
        repo, run, limits = self.clone(APP + "/clone"), subprocess.run, []

        def spy(argv, **more):
            if argv[0] == "git":
                limits.append(more["timeout"])
            return run(argv, **more)

        def outside():
            limits.clear()
            self.tool._git(repo, "status")
            self.assertEqual(limits, [60])
            limits.clear()

        self.ok("scan")
        with patch.object(self.tool.subprocess, "run", spy):
            outside()
            self.ok("clean", "--time-limit", "30")
            self.assertLessEqual(max(limits), 30)
            outside()
            self.ok("clean", "--time-limit", "1000")
            self.assertEqual(set(limits), {60})
            with patch.object(self.tool, "git_check", side_effect=RuntimeError), \
                    self.assertRaises(RuntimeError):
                self.run_tool("clean", "--time-limit", "30")
            outside()


if __name__ == "__main__":
    unittest.main()
