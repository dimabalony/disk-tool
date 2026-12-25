"""`disk-tool report`: the text a person pastes when something went wrong. Every word of it is
one we chose or a number: no name from the disk, whatever is on it."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, git, load_tool, plain_git
from test_schedule import ScheduleCase

MB = 1000 * 1000
SECRET = "Zanzibar"  # part of every name this test makes up
WORDS = set("""
disk-tool macOS Python processor arm64 x86_64
Disk GB free
Last scan took s complete stopped early none damaged not known
cache temp dev apps user private unknown item items B KB MB TB
Not measured folder folders nothing left out
privacy no-answer skipped-after-stalls skipped-stall-budget permission other-disk error other
Schedule on off cron launchd
Last scheduled runs exit scan watch clean --apply
Last crash in day days ago line
""".split())


class NamesCase(HomeTestCase):
    def assert_only_known_words(self, text, *more):
        for word in re.split(r"[\s,;:()]+", text):
            if word and word not in WORDS | set(more):
                self.assertRegex(word, r"\A\d+(\.\d+)*\Z|\A[0-9a-f]{7}\Z", text)
        self.assertNotIn(SECRET.lower(), text.lower())
        self.assertNotIn(os.path.basename(self.home), text.split())


class FaultReportTest(NamesCase, ScheduleCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp.name, SECRET + "User")
        os.makedirs(self.home)

    def report(self):
        rc, out = self.run_tool("report")
        self.assertEqual(rc, 0, out)
        text, hint = out.split("\n\n")
        self.assertRegex(hint, r"\ANothing was sent\..* https://github\.com/\S+/issues/new\S*\n\Z")
        return text + "\n"

    def test_before_the_first_scan(self):
        out = self.report()
        self.assertIn("Last scan: none", out)
        self.assertIn("Schedule: off", out)
        self.assertRegex(out, r"\Adisk-tool \d+\.\d+\.\d+")
        self.assertRegex(out, r"macOS \d+(\.\d+)*, Python 3\.\d+\.\d+, (arm64|x86_64) processor")
        self.assertRegex(out, r"Disk: \d+ GB, \d+ GB free")
        self.assert_only_known_words(out)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_no_name_of_a_home_full_of_telling_names(self):
        self.write(f"Library/Caches/com.{SECRET}.app/{SECRET}.bin", 3 * MB)
        self.write(f"Documents/{SECRET} contract.pdf", 2 * MB)
        self.write(f"{SECRET}-divorce/papers", 2 * MB)
        self.write(f"Developer/{SECRET}Client/plan", 2 * MB)
        self.write(f"Library/Caches/{SECRET}Locked/x")
        self.write(f"work/{SECRET}/node_modules/a/index.js", 2 * MB)
        self.write(f"work/{SECRET}/package.json", 10)
        repo = os.path.join(self.home, "work", SECRET)
        git(repo, "init")
        git(repo, "checkout", "-b", f"{SECRET}-branch")
        git(repo, "commit", "--allow-empty", "-m", SECRET)
        locked = os.path.join(self.home, f"Library/Caches/{SECRET}Locked")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        self.crontab([f"0 1 * * * /{SECRET}/backup"])
        rc, out = self.run_tool("private", "add", f"~/Developer/{SECRET}Client")
        self.assertEqual(rc, 0, out)
        for command in (["scan"], ["policy", "init"], ["clean"], ["watch", "--no-notify"],
                        ["schedule", "on", "--yes"]):
            rc, out = self.run_tool(*command)
            self.assertIn(rc, (0, 3), out)

        def broken(*_):
            raise FileNotFoundError(2, f"no {SECRET}", os.path.join(self.home, SECRET))
        self.tool.undecided_items = broken
        with self.assertRaises(FileNotFoundError):
            self.run_tool("undecided")
        out = self.report()
        self.assertRegex(out, r"  cache: 1 item, \d\.\d MB\n")
        self.assertRegex(out, r"  private: 1 item, \d\.\d MB\n")
        self.assertRegex(out, r"  user: 1 item, \d\.\d MB\n")
        self.assertRegex(out, r"Last scan: took \d+(\.\d)? s, complete\n")
        self.assertIn("Not measured: 1 folder (permission 1)", out)
        self.assertIn("Schedule: on, cron", out)
        self.assertRegex(out, r"Last crash: FileNotFoundError ENOENT in undecided, 0 days ago, "
                              r"disk-tool \d")
        self.assertRegex(out, r"  line \d+ in cmd_undecided\n")
        self.assert_only_known_words(out, "FileNotFoundError", "ENOENT", "undecided", "main",
                                     "_command", "cmd_undecided")
        with open(os.path.join(self.tool.state_dir(self.home), "last-error.json")) as f:
            self.assertNotIn(SECRET, f.read())

    def test_words_that_somebody_put_into_the_saved_files_stay_out(self):
        self.write(f"Library/Caches/{SECRET}/x", 2 * MB)
        self.assertEqual(self.run_tool("scan")[0], 0)
        state = self.tool.state_dir(self.home)
        with open(os.path.join(state, "latest.json")) as f:
            scan = json.load(f)
        scan["seconds"] = SECRET
        scan["items"].append(dict(scan["items"][0], kind=SECRET))
        scan["not_measured"] = [{"rel": SECRET, "reason": SECRET, "count": 2},
                                {"rel": SECRET, "reason": "privacy"}]
        rows = {"latest.json": scan,
                "last-error.json": {"type": SECRET, "errno": SECRET, "command": SECRET,
                                    "at_epoch": SECRET, "version": SECRET, "commit": SECRET,
                                    "lines": [[SECRET, "main"], [7, SECRET], [9, "main"], 5]},
                "last-exit-watch.json": {"exit": SECRET, "by": SECRET},
                "last-exit-clean.json": {"exit": 1, "by": "cron"}}
        for name, data in rows.items():
            with open(os.path.join(state, name), "w") as f:
                json.dump(data, f)
        out = self.report()
        self.assert_only_known_words(out, "main")
        self.assertIn("privacy 1, other 2", out)
        self.assertIn("Last crash: other in other", out)
        self.assertIn("  line 9 in main", out)
        scan["seconds"], rows["last-error.json"]["at_epoch"] = 10 ** 400, 10 ** 400
        for name in ("latest.json", "last-error.json"):
            with open(os.path.join(state, name), "w") as f:
                json.dump(rows[name], f)
        self.assertIn("Last scan: took not known", self.report())
        self.assertIn("clean exit 1", out)
        for name in rows:  # and files that are no JSON at all
            with open(os.path.join(state, name), "w") as f:
                f.write(SECRET)
        out = self.report()
        self.assertIn("Last scan: damaged", out)
        self.assert_only_known_words(out)

    def test_an_unreadable_crontab_is_not_known(self):
        with open(os.environ["DISK_TOOL_CRONTAB"], "w") as f:
            f.write(f"#!/bin/sh\necho {SECRET} >&2\nexit 1\n")
        out = self.report()
        self.assertIn("Schedule: not known", out)
        self.assert_only_known_words(out)

    def test_a_crontab_in_another_encoding(self):
        with open(self.file, "wb") as f:
            f.write(b"0 1 * * * /backup/caf\xe9\n0 10 * * * /x/bin/disk-tool watch # disk-tool schedule\n")
        out = self.report()
        self.assertIn("Schedule: on, cron", out)
        self.assert_only_known_words(out)

    def failed_report(self, *argv):
        """A report that could not be made: one line, and nothing else is touched."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = self.tool.main(["report", *argv])
        self.assertEqual(rc, 1)
        self.assertRegex(out.getvalue(), r"\Adisk-tool \d+\.\d+\.\d+: the report failed \(\w+ in line "
                                         r"\d+ of the tool\)\. Nothing was sent\. .*\n\Z")
        self.assertNotIn(SECRET, out.getvalue())
        return out.getvalue()

    def test_a_report_that_fails_says_so_without_a_name(self):
        with patch.object(self.tool, "latest_scan", side_effect=KeyError(SECRET)), \
                self.assertRaises(KeyError):
            self.run_tool("undecided")
        path = os.path.join(self.tool.state_dir(self.home), "last-error.json")
        with open(path) as f:
            before = f.read()
        for name, error in (("_report_exits", KeyError(SECRET)),
                            ("_report_scan", self.tool.PolicyError(SECRET)),
                            ("_report_crash", FileNotFoundError(2, "gone", "/" + SECRET)),
                            ("tool_commit", UnicodeDecodeError("utf-8", b"\xe9", 0, 1, SECRET))):
            with self.subTest(name=name), patch.object(self.tool, name, side_effect=error) as asked:
                if name == "tool_commit":  # the first call is for --version
                    asked.side_effect = [None, error]
                said = self.failed_report("--home", self.home)
                self.assertIn(f"({type(error).__name__} in line ", said)
        line = int(re.search(r"line (\d+)", said)[1])
        with open(self.tool.__file__) as f:
            self.assertIn("tool_commit()", f.read().splitlines()[line - 1])
        self.failed_report("--home", os.path.join(self.home, SECRET, "nowhere"))
        with open(path) as f:  # the crash it is there to tell about
            self.assertEqual(f.read(), before)
        self.assertIn("Last crash: KeyError in undecided", self.report())

    def test_another_home_does_not_ask_the_real_schedule(self):
        del os.environ["DISK_TOOL_CRONTAB"]
        self.tool.read_crontab = lambda: self.fail("asked the real crontab")
        self.assertIn("Schedule: not known", self.report())

    def test_the_exit_codes_of_scheduled_runs(self):
        self.assertEqual(self.run_tool("scan")[0], 0)  # from a terminal: not a scheduled run
        self.assertIn("Last scheduled runs: none", self.report())
        os.environ["DISK_TOOL_RUN_BY"] = "launchd"
        self.assertEqual(self.run_tool("watch", "--no-notify", "--min-free-gb", "9e9")[0], 3)
        self.assertEqual(self.run_tool("clean")[0], 2)  # no policy yet
        self.assertEqual(self.run_tool("clean", "--log")[0], 0)  # reads only
        out = self.report()
        self.assertIn("Last scheduled runs: watch exit 3, clean exit 2", out)
        self.assert_only_known_words(out)

        def stopped(*_a, **_k):
            raise KeyboardInterrupt
        self.tool.scan_home = stopped
        with self.assertRaises(KeyboardInterrupt):
            self.run_tool("scan")
        self.assertIn("scan exit 130", self.report())

    def test_the_exit_code_of_a_scheduled_run_with_a_time_limit_of_its_own(self):
        self.assertEqual(self.run_tool("policy", "init")[0], 0)
        os.environ["DISK_TOOL_RUN_BY"] = "cron"
        limit = ("--time-limit", "300")
        with patch.object(self.tool, "scan_home", wraps=self.tool.scan_home) as asked:
            self.assertEqual(self.run_tool("scan", *limit)[0], 0)
        self.assertEqual(asked.call_args.args[1], 300)
        self.assertEqual(self.run_tool("watch", "--no-notify", "--min-free-gb", "9e9", *limit)[0], 3)
        self.assertEqual(self.run_tool("clean", *limit)[0], 0)
        self.assertEqual(self.run_tool("clean", "--apply", *limit)[0], 0)
        self.assertEqual(self.run_tool("suggest")[0], 0)  # no step of a schedule
        self.assertIn("Last scheduled runs: scan exit 0, watch exit 3, clean exit 0, "
                      "clean --apply exit 0", self.report())
        state = self.tool.state_dir(self.home)
        self.assertEqual({n for n in os.listdir(state) if n.startswith("last-exit-")},
                         {f"last-exit-{n}.json" for n in ("scan", "watch", "clean", "clean-apply")})
        for name in ("scan", "watch"):
            os.unlink(os.path.join(state, f"last-exit-{name}.json"))
        self.assertEqual(self.run_tool("watch", "--log", *limit)[0], 0)  # reads only
        self.assertNotIn("watch", self.report())

    def test_report_writes_nothing(self):
        self.report()
        self.assertEqual(os.listdir(self.home), [])


class CrashTest(NamesCase):
    def test_a_crash_still_ends_as_before_and_leaves_its_lines_only(self):
        # a policy file that is a folder: a real error with a path in its text
        os.makedirs(os.path.join(self.home, ".config/disk-tool/policy.json"))
        env = dict(os.environ, HOME=self.home)
        done = subprocess.run([sys.executable, self.tool.__file__, "policy", "show"], env=env,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("Traceback (most recent call last)", done.stderr)
        self.assertIn("IsADirectoryError", done.stderr.splitlines()[-1])
        path = os.path.join(self.home, ".local/state/disk-tool/last-error.json")
        with open(path) as f:
            saved = json.load(f)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(set(saved), {"at_epoch", "version", "commit", "command", "type",
                                      "errno", "lines"})
        self.assertEqual((saved["type"], saved["errno"], saved["command"]),
                         ("IsADirectoryError", "EISDIR", "policy"))
        self.assertEqual(saved["lines"][-1][1], "load_policy")
        self.assertNotIn(self.home, json.dumps(saved))

    def test_a_full_disk_does_not_hide_the_crash(self):
        def full(*_a, **_k):
            raise OSError(28, "No space left on device")

        def broken(*_):
            raise KeyError(SECRET)
        self.tool._write_json, self.tool.latest_scan = full, broken
        with self.assertRaises(KeyError):
            self.run_tool("undecided")


class VersionTest(unittest.TestCase):
    def setUp(self):
        plain_git(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.tool = load_tool()
        os.makedirs(os.path.join(self.root, "bin"))
        with open(self.tool.__file__, "rb") as src, \
                open(os.path.join(self.root, "bin/disk-tool"), "wb") as dst:
            dst.write(src.read())

    def version(self):
        # an empty PATH: no git, as on a Mac that has none
        done = subprocess.run([sys.executable, os.path.join(self.root, "bin/disk-tool"),
                               "--version"], env={"PATH": "/nonexistent"},
                              capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_only_the_number_without_a_checkout(self):
        self.assertEqual(self.version(), f"disk-tool {self.tool.VERSION}\n")

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_the_commit_of_the_checkout(self):
        git(self.root, "init")
        self.assertEqual(self.version(), f"disk-tool {self.tool.VERSION}\n")  # no commit yet

        def commit():
            git(self.root, "commit", "--allow-empty", "-m", "x")
            return subprocess.run(["git", "-C", self.root, "rev-parse", "HEAD"],
                                  capture_output=True, text=True, check=True).stdout[:7]
        short = commit()
        expected = f"disk-tool {self.tool.VERSION} ({short})\n"
        self.assertEqual(self.version(), expected)
        git(self.root, "pack-refs", "--all")
        self.assertEqual(self.version(), expected)
        git(self.root, "checkout", "--detach")
        self.assertEqual(self.version(), expected)
        git(self.root, "checkout", "main")
        tree = self.root + "/tree"  # a worktree: .git is a file that points to the repository
        git(self.root, "worktree", "add", "-b", "side", tree)
        os.makedirs(tree + "/bin")
        os.rename(self.root + "/bin/disk-tool", tree + "/bin/disk-tool")
        self.root = tree
        self.assertEqual(self.version(), expected)
        short = commit()
        self.assertEqual(self.version(), f"disk-tool {self.tool.VERSION} ({short})\n")
        with open(os.path.join(self.root, ".git"), "w") as f:
            f.write("gitdir: /nonexistent\n")
        self.assertEqual(self.version(), f"disk-tool {self.tool.VERSION}\n")


if __name__ == "__main__":
    unittest.main()
