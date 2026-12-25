"""Caches and developer files that something still reads stay, even when nothing in them
changed; and what the tool itself reads is no use of them."""

import json
import os
import struct
import time
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, ROOT, HomeTestCase, git, load_tool

CACHE = "Library/Caches/example"
TAG = b"Signature: 8a477f597d28d172789f06886806bc55\n"
DAY = 86400


class LastUse(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool._leave_read_times = lambda: None  # one process runs all tests
        self.run_tool("policy", "init")

    def plan(self, *argv):
        rc, out = self.run_tool("clean", "--json", *argv)
        self.assertEqual(rc, 0, out)
        return json.loads(out)

    def removed(self):
        return [r["rel"] for r in self.plan()["remove"]]

    def there(self, rel):
        return os.path.lexists(os.path.join(self.home, rel))

    def test_read_and_not_changed_stays(self):
        self.write(CACHE + "/deep/er/blob")
        self.write("Library/Caches/other/blob")
        self.write(".npm/_cacache/blob")
        self.shift_clock(40)
        self.read_on(CACHE + "/deep/er/blob", 38)
        self.read_on(".npm/_cacache/blob", 30)
        self.run_tool("scan")
        plan = self.plan()
        self.assertEqual([r["rel"] for r in plan["remove"]], ["Library/Caches/other"])
        kept, = [r for r in plan["used_recently"]["only_used"] if r["rel"] != ".npm/_cacache"]
        self.assertEqual(len(plan["used_recently"]["only_used"]), 2)
        self.assertEqual((kept["rel"], kept["reason"]),
                         (CACHE, "used 2 days ago (a file in it was read)"))
        self.assertIn(f"~/{CACHE}: used 2 days ago (a file in it was read)",
                      self.run_tool("clean")[1])

    def test_changed_later_than_read_says_changed(self):
        path = self.write(CACHE + "/blob")
        self.shift_clock(40)
        self.run_tool("scan")
        os.utime(path, (time.time() + 35 * DAY, time.time() + 37 * DAY))
        left, = self.plan()["left_alone"]
        self.assertEqual(left["reason"], "changed 3 days ago")

    def test_read_after_the_scan_stays_in_the_dry_run(self):
        self.write(CACHE + "/blob")
        self.shift_clock(40)
        self.run_tool("scan")
        self.read_on(CACHE + "/blob", 38)
        plan = self.plan()
        self.assertEqual(plan["remove"], [])
        self.assertEqual(plan["left_alone"][0]["reason"], "used 2 days ago (a file in it was read)")

    def test_read_between_the_dry_run_and_apply_stays(self):
        self.write(CACHE + "/blob")
        self.shift_clock(40)
        self.run_tool("scan")
        self.assertEqual(self.removed(), [CACHE])
        self.read_on(CACHE + "/blob", 40)
        _, out = self.run_tool("clean", "--apply")
        self.assertIn("used 0 days ago (a file in it was read)", out)
        self.assertTrue(self.there(CACHE))

    def test_a_project_folder_that_was_read_stays(self):
        self.write("app/package.json")
        self.write("app/node_modules/m/index.js")
        self.run_tool("policy", "set", "node-modules", "clean")
        self.shift_clock(40)
        self.run_tool("scan")
        self.assertEqual(self.removed(), ["app/node_modules"])
        self.read_on("app/node_modules/m/index.js", 39)
        self.assertEqual(self.removed(), [])

    def test_a_listed_folder_is_not_used(self):
        self.write(CACHE + "/sub/blob")
        for rel in (CACHE, CACHE + "/sub"):
            path = os.path.join(self.home, rel)
            os.utime(path, (time.time() + 39 * DAY, os.lstat(path).st_mtime))
        os.symlink("nowhere", os.path.join(self.home, CACHE, "link"))
        os.utime(os.path.join(self.home, CACHE, "link"), (time.time() + 39 * DAY, time.time()),
                 follow_symlinks=False)
        self.shift_clock(40)
        self.run_tool("scan")
        self.assertEqual(self.removed(), [CACHE])

    def test_one_part_of_a_container(self):
        for name in ("Used-abc", "Idle-abc"):
            self.write(f"Library/Developer/Xcode/DerivedData/{name}/Build/x.o")
        self.shift_clock(40)
        self.read_on("Library/Developer/Xcode/DerivedData/Used-abc/Build/x.o", 38)
        self.run_tool("scan")
        plan = self.plan()
        self.assertEqual([r["rel"].rsplit("/", 1)[1] for r in plan["remove"]], ["Idle-abc"])
        self.assertEqual([r["rel"].rsplit("/", 1)[1] for r in plan["used_recently"]["only_used"]],
                         ["Used-abc"])

    def test_a_time_in_the_future_counts_as_now(self):
        self.write(CACHE + "/blob")
        self.shift_clock(40)
        self.read_on(CACHE + "/blob", 4000)
        scan, items = self.scan()
        self.assertEqual(items[CACHE]["last_used_epoch"], scan["scanned_at_epoch"])
        self.run_tool("scan")
        self.assertEqual(self.removed(), [])

    def test_a_disk_that_does_not_note_reads(self):
        self.write(CACHE + "/blob")
        self.read_on(CACHE + "/blob", 38)
        self.shift_clock(40)
        attribute = self.tool._attribute

        def noatime(path, common, volume, size):
            if volume == 0x80004000:  # the mount flags
                return struct.pack("=I", 0x10000000)
            return attribute(path, common, volume, size)

        self.assertTrue(self.tool._notes_reads(self.home))
        with patch.object(self.tool, "_attribute", noatime):
            self.assertIsNone(self.scan()[1][CACHE]["last_used"])
            self.run_tool("scan")
            row, = self.plan()["remove"]
        self.assertEqual((row["rel"], row["last_used"]), (CACHE, None))

    def test_scan_and_clean_name_both_dates(self):
        self.write(CACHE + "/blob", 2000000)
        self.read_on(CACHE + "/blob", 3)
        self.shift_clock(40)
        row, = json.loads(self.run_tool("scan", "--json")[1])["kinds"]["cache"]["items"]
        planned, = self.plan()["remove"]
        for r in (row, planned):
            self.assertLess(r["last_changed"], r["last_used"])
            self.assertEqual(r["days_unchanged"], 40)
        self.assertRegex(self.run_tool("clean")[1], "unchanged 40 days, last read 3[67] days ago")

    def test_leftovers_and_chat_folders_go_by_change_only(self):
        chat = "Library/Application Support/orca/chat-scratch/one"
        self.write("Library/Logs/app/x.log")
        self.write(chat + "/notes.md")
        self.run_tool("policy", "set", "logs", "clean")
        self.run_tool("policy", "set", "orca-chat-scratch", "clean")
        self.lsof()
        self.shift_clock(40)
        self.read_on("Library/Logs/app/x.log", 39)
        self.read_on(chat + "/notes.md", 39)
        self.run_tool("scan")
        self.assertEqual(sorted(self.removed()), [chat, "Library/Logs/app"])

    def test_only_caches_and_developer_files_go_by_use(self):
        t = self.tool
        by_use = {e.id for e in t.ENTRIES.values() if t._quiet_since(e, 1, 2) == 2}
        self.assertEqual(by_use, {e.id for e in t.ENTRIES.values() if e.kind in ("cache", "dev")}
                         - {"git-worktree"})

    def test_a_real_read_shows(self):
        path = self.write(CACHE + "/blob")
        self.tool._libc.setiopolicy_np(2, 0, 0)  # as for any other program
        now = time.time()
        os.utime(path, (now - 9 * DAY, now - 5 * DAY))
        with open(path, "rb") as f:
            f.read(1)
        self.assertAlmostEqual(self.scan()[1][CACHE]["last_used_epoch"], time.time(), delta=60)

    def test_the_texts_name_the_use_that_stays_unseen(self):
        pages = ""
        for name in ("cleaning.md", "privacy.md"):
            with open(os.path.join(ROOT, "docs", name)) as f:
                pages += f.read()
        for text in (pages, self.run_tool("explain")[1]):
            text = " ".join(text.split())
            self.assertNotIn("always when a program", text)
            self.assertRegex(text, r"script (started by another program|that another program runs)")
            self.assertIn("waiting days are there for that", text)
            self.assertNotIn("None of this changes when", text)
            self.assertIn("the tool asks macOS not to move the read dates", text)

    def test_what_others_read_counts_whatever_its_name(self):
        self.shift_clock(40)
        for day, rel in enumerate(("repo/.git/objects/ab/cdef", "sub/.git", "kept/CACHEDIR.TAG",
                                   "app/gradle/libs.versions.toml", "deep/er/.GIT/index"), 1):
            self.write(f".hidden/{rel}")
            self.read_on(f".hidden/{rel}", day)
            self.assertAlmostEqual(self.scan()[1][".hidden"]["last_used_epoch"],
                                   time.time() + day * DAY, delta=60, msg=rel)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_two_daily_runs_of_the_tool_move_no_read_time(self):
        self.tool = load_tool()
        self.lsof()
        self.tool._libc.setiopolicy_np(2, 0, 0)  # as in a new process
        repo = os.path.join(self.home, CACHE, "checkout")
        with open(self.write(CACHE + "/checkout/.gitattributes"), "w") as f:
            f.write("*.txt text\n")  # such a file git always maps into memory
        self.write(CACHE + "/checkout/tracked.txt")
        git(repo, "init")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "x")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        with open(self.write("app/gradle/libs.versions.toml"), "w") as f:
            f.write('[versions]\nkotlin = "2.0.0"\n')
        with open(self.write(".tool/cache/CACHEDIR.TAG"), "wb") as f:
            f.write(TAG)
        self.write(".tool/cache/blob")
        self.run_tool("policy", "set", "marked-cache", "clean")
        before = []
        for root, _, files in os.walk(self.home):
            for name in files:
                path = os.path.join(root, name)
                if not path[len(self.home):].startswith(("/.local", "/.config")):
                    # older than the last change: any read would move it
                    os.utime(path, (1, os.lstat(path).st_mtime))
                    before.append(path)
        self.shift_clock(40)
        for _day in range(2):
            self.run_tool("scan")
            self.assertEqual(sorted(self.removed()), [".tool/cache", CACHE])
            self.assertEqual(self.scan()[1][CACHE]["last_used_epoch"], 1)
            self.shift_clock(1)
        moved = {path[len(self.home):] for path in before if os.lstat(path).st_atime != 1}
        # git maps this one into memory, which moves the time whatever is asked for
        self.assertLessEqual({path for path in moved if "/.git/" not in path},
                             {f"/{CACHE}/checkout/tracked.txt"})

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_only_what_our_own_git_read_is_no_use(self):
        """A file that git maps into memory, once read by our git and once by something else."""
        repo = os.path.join(self.home, CACHE, "checkout")
        with open(self.write(CACHE + "/checkout/.gitattributes"), "w") as f:
            f.write("*.txt text\n")
        tracked = self.write(CACHE + "/checkout/tracked.txt")
        ignored = self.write(CACHE + "/checkout/__pycache__/ignored.o")
        with open(self.write(CACHE + "/checkout/.gitignore"), "w") as f:
            f.write("__pycache__/\n")
        elsewhere = self.write("Library/Caches/other/a")
        git(repo, "init")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "x")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

        def used(rel=CACHE):
            return self.scan()[1][rel]["last_used_epoch"]

        for root, _, files in os.walk(self.home):
            for name in files:
                os.utime(os.path.join(root, name), (5, 5))
        self.run_tool("scan")
        self.assertIsNone(self.tool.git_check(self.home, repo, [repo]))
        now = os.lstat(tracked).st_atime_ns
        self.assertGreater(now, 10 ** 18)  # git moved it
        self.assertEqual(used(), 5)
        self.run_tool("explain")  # any command keeps it for the next one
        self.tool.git_check(self.home, repo, [repo])  # and again: still the one before
        self.assertEqual(used(), 5)
        # the same time on a file that git does not read, or that is somewhere else
        for path in (ignored, elsewhere):
            os.utime(path, ns=(now, 5 * 10 ** 9))
        self.assertAlmostEqual(used("Library/Caches/other"), now / 1e9, delta=1)
        self.assertAlmostEqual(used(), now / 1e9, delta=1)
        os.utime(ignored, (5, 5))
        self.assertEqual(used(), 5)
        with open(self.tool.git_reads_path(self.home)) as f:
            self.assertNotIn("checkout", f.read())
        os.utime(tracked, (now / 1e9 - 100, 5))  # another time than ours
        self.assertAlmostEqual(used(), now / 1e9 - 100, delta=1)


if __name__ == "__main__":
    unittest.main()
