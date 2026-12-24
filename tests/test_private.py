"""Private folders: one line with the path and total size, nothing inside ever named."""

import contextlib
import errno
import io
import json
import os
import select
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from helpers import TOOL, HomeTestCase

KB = 1024
SECRETS = ("zebra", "quokka", "ClientDocs", "secret-project")
HANG_ENV = "DISK_TOOL_TEST_HANG"


class PrivateTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.environ.pop, HANG_ENV, None)

    def build(self):
        self.write("Developer/Acme/secret-project-zebra/package.json", 10)
        self.write("Developer/Acme/secret-project-zebra/node_modules/dep/index.js", 300 * KB)
        self.write("Developer/Acme/secret-project-zebra/src/main.js", 200 * KB)
        self.write("Developer/Acme/ClientDocs/contract-quokka.pdf", 400 * KB)
        self.write("Developer/Acme/.cache/quokka-cache/blob", 50 * KB)
        self.write("Developer/mine/notes.txt", 100 * KB)
        self.tool.LIST_MIN_BYTES = 0
        self.tool.BIG_UNKNOWN_BYTES = 1  # two-level breakdowns everywhere
        self.tool.PROGRESS_EVERY = 0

    def assert_no_secrets(self, text, where):
        for word in SECRETS:
            self.assertNotIn(word, text, f"{word!r} leaked in {where}")

    def plain_total(self, rel):
        top = os.path.join(self.home, rel)
        total = os.lstat(top).st_blocks * 512
        for root, dirs, files in os.walk(top):
            for name in dirs + files:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
        return total

    def private_add(self, path):
        rc, out = self.run_tool("private", "add", path)
        self.assertEqual(rc, 0, out)
        return out

    def test_commands_work_before_any_scan_or_policy(self):
        self.mkdir("Developer/Acme")
        self.private_add("~/Developer/Acme")
        self.private_add(os.path.join(self.home, "Work"))
        self.private_add("Clients/Big")  # taken from the home folder
        rc, out = self.run_tool("private", "list")
        self.assertEqual(rc, 0)
        for rel in ("~/Developer/Acme", "~/Work", "~/Clients/Big"):
            self.assertIn(rel, out)
        path = os.path.join(self.home, ".config/disk-tool/private.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        rc, out = self.run_tool("private", "remove", "~/Work")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("~/Work", self.run_tool("private", "list")[1])
        for bad in (self.outside, self.home, "~"):
            rc, out = self.run_tool("private", "add", bad)
            self.assertEqual(rc, 2, bad)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config/disk-tool/policy.json")))

    def test_names_inside_appear_nowhere(self):
        self.build()
        self.private_add("~/Developer/Acme")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, text = self.run_tool("scan")
        self.assertEqual(rc, 0, text)
        self.assert_no_secrets(text + err.getvalue(), "text output and progress")
        self.assertIn("~/Developer/Acme", text)
        rc, out = self.run_tool("scan", "--json")
        self.assert_no_secrets(out, "JSON")
        data = json.loads(out)
        acme = [i for i in data["kinds"]["private"]["items"] if i["rel"] == "Developer/Acme"]
        self.assertEqual(len(acme), 1)
        self.assertEqual(acme[0]["bytes"], self.plain_total("Developer/Acme"))
        self.assertEqual(acme[0]["biggest_inside"], [])
        dev = [i for i in data["kinds"]["unknown"]["items"] if i["rel"] == "Developer"][0]
        self.assertIn({"name": "Acme", "bytes": acme[0]["bytes"], "private": True},
                      dev["biggest_inside"])
        for name in ("latest.json", "previous.json"):
            with open(os.path.join(self.home, ".local/state/disk-tool", name)) as f:
                self.assert_no_secrets(f.read(), name)
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "dev", "clean", "--older-than-days", "0")
        for argv in (("clean",), ("clean", "--json")):
            rc, out = self.run_tool(*argv)
            self.assert_no_secrets(out, " ".join(argv))
        with open(os.path.join(self.home, ".local/state/disk-tool/clean-plan.json")) as f:
            self.assert_no_secrets(f.read(), "clean plan")

    def test_clean_refuses_the_private_folder_and_anything_inside(self):
        self.build()
        self.private_add("~/Developer/Acme")
        self.run_tool("scan")
        for rel in ("Developer/Acme", "Developer/Acme/secret-project-zebra/node_modules"):
            rc, out = self.run_tool("clean", "--path", rel)
            self.assertEqual(rc, 2, rel)
            self.assertIn("~/Developer/Acme is private", out)
        self.assertTrue(os.path.isdir(os.path.join(
            self.home, "Developer/Acme/secret-project-zebra/node_modules")))

    def test_saved_scans_are_scrubbed_when_a_folder_becomes_private(self):
        self.build()
        self.run_tool("scan")
        self.run_tool("scan")
        self.run_tool("clean", "--path", "Developer/Acme/secret-project-zebra/node_modules")
        self.private_add("~/Developer/Acme")
        state = os.path.join(self.home, ".local/state/disk-tool")
        for name in ("latest.json", "previous.json"):
            with open(os.path.join(state, name)) as f:
                self.assert_no_secrets(f.read(), name)
        self.assertFalse(os.path.exists(os.path.join(state, "clean-plan.json")))
        rc, out = self.run_tool("scan")
        self.assert_no_secrets(out, "the scan after")

    def saved(self):
        with open(os.path.join(self.home, ".config/disk-tool/private.json")) as f:
            return json.load(f)["folders"]

    def spelled(self):
        """build, but skips on a disk that tells capitals apart: there it is another folder."""
        self.build()
        if not os.path.isdir(os.path.join(self.home, "developer/acme")):
            self.skipTest("the disk tells capitals apart")

    def test_other_capitals_name_the_same_folder(self):
        self.spelled()
        self.run_tool("scan")
        self.assertIn("~/Developer/Acme is private:", self.private_add("~/developer/ACME"))
        self.assertIn("already private", self.private_add("developer/acme"))
        self.private_add("developer/acme/Not/there")  # as typed from where it ends
        self.assertEqual(self.saved(), ["Developer/Acme", "Developer/Acme/Not/there"])
        with open(os.path.join(self.home, ".local/state/disk-tool/latest.json")) as f:
            self.assert_no_secrets(f.read(), "the scan before")
        self.assert_no_secrets(self.run_tool("scan", "--json")[1], "the scan after")
        for path in ("DEVELOPER/acme/Not/there", "~/developer/acme"):
            rc, out = self.run_tool("private", "remove", path)
            self.assertEqual(rc, 0, out)
        self.assertEqual(self.saved(), [])

    def test_private_after_rename_scrubs_both_spellings(self):
        self.spelled()
        self.tool.CHANGE_MIN_BYTES = 1
        self.run_tool("watch", "--no-notify")
        self.write("Developer/Acme/secret-project-zebra/node_modules/extra")
        self.run_tool("watch", "--no-notify")
        os.rename(self.home + "/Developer/Acme", self.home + "/Developer/ACME")
        self.private_add("Developer/ACME")
        self.check_records()
        self.assert_no_secrets(self.run_tool("why", "--json")[1], "history")

    def test_private_add_removes_damaged_records_with_private_names(self):
        state = Path(self.mkdir(".local/state/disk-tool"))
        for name in ("latest", "previous", "watched", "first-seen"):
            (state / (name + ".json")).write_text('{"items": ["work/secret"]}')
        self.private_add("work")
        self.assertEqual(list(state.iterdir()), [])

    def test_private_add_reports_failure_to_remove_a_damaged_record_and_retries(self):
        path = Path(self.write(".local/state/disk-tool/latest.json"))
        path.write_text('{"work/secret"')
        plan = Path(self.tool._plan_file(self.home))
        plan.write_text("work/secret")
        unlink = os.unlink

        def refuse_record(file):
            if Path(file) == path:
                raise PermissionError(errno.EACCES, "denied")
            unlink(file)

        with patch.object(os, "unlink", refuse_record):
            rc, out = self.run_tool("private", "add", "work")
        self.assertEqual(rc, 2, out)
        self.assertIn("denied", out)
        self.private_add("work")
        self.assertFalse(path.exists())
        self.assertFalse(plan.exists())

    def test_private_add_waits_until_it_can_remove_the_plan(self):
        plan = Path(self.write(".local/state/disk-tool/clean-plan-cron.json"))
        plan.write_text("work/secret")
        unlink = os.unlink

        def refuse_plan(file):
            if Path(file) == plan:
                raise PermissionError(errno.EACCES, "denied")
            unlink(file)

        with patch.object(os, "unlink", refuse_plan):
            rc, out = self.run_tool("private", "add", "work")
        self.assertEqual(rc, 2, out)
        self.assertIn("~/work is not private yet", out)
        self.assertIn(plan.name, out)
        self.assertIn("denied", out)
        self.assertEqual(self.tool.load_private(self.home), [])
        self.private_add("work")
        self.assertFalse(plan.exists())
        self.assertEqual(self.saved(), ["work"])
        plan.write_text("later plan")
        self.private_add("work")
        self.assertEqual(plan.read_text(), "later plan")

    def test_private_add_removes_only_regular_state_temp_files(self):
        state = Path(self.mkdir(".local/state/disk-tool"))
        other = Path(self.write("outside.tmp"))
        (state / "latest.json.999999.tmp").write_text("hidden")
        (state / "changes.jsonl.tmp").write_text("hidden")
        (state / "link.tmp").symlink_to(other)
        (state / "dir.tmp").mkdir()
        self.private_add("work")
        self.assertEqual(sorted(p.name for p in state.iterdir()), ["dir.tmp", "link.tmp"])
        self.assertTrue(other.is_file())

    def test_privacy_change_during_a_walk_saves_nothing(self):
        self.build()
        original = self.tool.scan_home
        state = Path(self.tool.state_dir(self.home))

        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            self.private_add("Developer/Acme")
            return result

        for cmd in (("watch", "--no-notify"), ("scan", "--json")):
            with patch.object(self.tool, "scan_home", change):
                rc, out = self.run_tool(*cmd)
            self.assertEqual(rc, 1, out)
            self.assertIn("run it again", out)
            self.assertEqual(list(state.iterdir()), [])
            self.run_tool("private", "remove", "Developer/Acme")

    def test_writing_json_reaps_only_its_own_abandoned_files(self):
        state = Path(self.mkdir(".local/state/disk-tool"))
        path = state / "latest.json"
        abandoned = state / "latest.json.999999.tmp"
        other = state / "previous.json.999999.tmp"
        active = state / f"latest.json.{os.getppid()}.tmp"
        for p in (abandoned, other, active):
            p.write_text("in progress")
        self.tool._write_json(str(path), {})
        self.assertFalse(abandoned.exists())
        self.assertTrue(other.exists())
        self.assertTrue(active.exists())

    def check_records(self, child_only=False):
        folder = self.tool.state_dir(self.home)
        for name in os.listdir(folder):
            with open(os.path.join(folder, name)) as f:
                if child_only:
                    self.assertNotIn("quokka", f.read(), name)
                else:
                    self.assert_no_secrets(f.read(), name)

    def test_private_parent_after_rename_hides_nested_setting(self):
        self.spelled()
        self.private_add("Developer/Acme/ClientDocs")
        self.run_tool("watch", "--no-notify")
        os.rename(self.home + "/Developer/Acme", self.home + "/Developer/ACME")
        self.private_add("Developer/ACME")
        self.check_records()
        self.assert_no_secrets(self.run_tool("scan", "--json")[1], "scan")
        self.run_tool("private", "remove", "Developer/ACME")
        self.assertEqual(self.saved(), ["Developer/Acme/ClientDocs"])
        self.assertNotIn("quokka", self.run_tool("watch", "--no-notify")[1])
        output = self.run_tool("scan", "--json")[1]
        self.assertNotIn("quokka", output)
        items = json.loads(output)["kinds"]["private"]["items"]
        self.assertEqual([r["rel"] for r in items], ["Developer/ACME/ClientDocs"])
        self.check_records(child_only=True)

    def test_case_sensitive_volume_keeps_different_folders(self):
        self.build()
        with patch.object(os, "pathconf", return_value=1):
            self.run_tool("scan")
            self.private_add("Developer/Acme")
            self.assertIsNone(self.tool._inside("Developer/acme/other", self.saved()))
            self.assertEqual(self.tool._outer_private(["A", "a/b"]), ["A", "a/b"])
            self.assertNotEqual(self.tool._any_capitals(("A",)), self.tool._any_capitals(("a",)))

    def test_an_entry_saved_with_other_capitals_works(self):
        self.spelled()
        self.run_tool("scan")
        path = os.path.join(self.home, ".config/disk-tool/private.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"folders": ["developer/acme"]}, f)
        with patch.object(self.tool, "_as_on_disk", side_effect=AssertionError("looked")):
            rc, out = self.run_tool("scan")  # only `add` and `remove` look at the disk for it
        self.assertEqual(rc, 0, out)
        self.assert_no_secrets(out, "the scan's output")
        with open(os.path.join(self.home, ".local/state/disk-tool/latest.json")) as f:
            self.assert_no_secrets(f.read(), "the saved scan")  # before `add` repairs it
        found = self.tool.measure_many(self.home, [("Developer",)], 60, 20,
                                       private=["developer/acme"])
        self.assertTrue(found["Developer",]["private"])  # nor does the child look inside
        rc, out = self.run_tool("private", "add", "~/Developer/Acme")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("already", out)
        self.assertEqual(self.saved(), ["Developer/Acme"])
        for name in ("latest.json", "previous.json"):  # what the scans had named
            with open(os.path.join(self.home, ".local/state/disk-tool", name)) as f:
                self.assert_no_secrets(f.read(), name)

    def test_remove_changes_nothing_but_the_list_of_private_folders(self):
        self.spelled()
        self.run_tool("scan")
        rel = "Developer/Acme/secret-project-zebra/node_modules"
        for argv in (("clean", "--path", rel), ("clean", "--path", rel, "--apply"),
                     ("policy", "set", "~/" + rel, "keep")):
            rc, out = self.run_tool(*argv)
            self.assertEqual(rc, 0, out)
        private = os.path.join(self.home, ".config/disk-tool/private.json")

        def rest():
            files = {}
            for folder in (".config/disk-tool", ".local/state/disk-tool"):
                for top, _dirs, names in os.walk(os.path.join(self.home, folder)):
                    for name in names:
                        path = os.path.join(top, name)
                        if path != private:
                            with open(path, "rb") as f:
                                files[path] = f.read()
            return files

        before = rest()
        for name in ("policy.json", "latest.json", "cleans.jsonl"):
            self.assertTrue(any(path.endswith(name) and b"zebra/node_modules" in data
                                for path, data in before.items()), name)
        for spelled in ("developer/acme", "Developer/Acme"):
            with open(private, "w") as f:
                json.dump({"folders": [spelled]}, f)
            rc, out = self.run_tool("private", "remove", "~/Developer/Acme")
            self.assertEqual(rc, 0, out)
            self.assertEqual(self.saved(), [])
            self.assertEqual(rest(), before)

    def at_once(self, saved, *commands):
        """Two processes on a home without a state folder. The list of private folders is a
        pipe at first, so the one that reads it stands still until the other one waits."""
        path = os.path.join(self.home, ".config/disk-tool/private.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.assertFalse(os.path.exists(self.tool.state_dir(self.home)))
        os.mkfifo(path)
        procs = [subprocess.Popen([sys.executable, TOOL, "private", *argv, "--home", self.home],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for argv in commands]
        try:
            deadline, pipe = time.monotonic() + 30, None
            while pipe is None and time.monotonic() < deadline:
                try:
                    pipe = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
                except OSError as exc:  # nobody reads it yet
                    self.assertEqual(exc.errno, errno.ENXIO)
                    time.sleep(0.02)
            self.assertIsNotNone(pipe, "nobody read the list")
            waiting = select.select([p.stderr for p in procs], [], [], 30)[0]
            os.write(pipe, json.dumps({"folders": saved}).encode())
            os.close(pipe)
            self.assertEqual(len(waiting), 1, "both read the list at the same time")
            for p in procs:
                out, err = p.communicate(timeout=30)
                self.assertEqual(p.returncode, 0, out + err)
        finally:
            for p in procs:
                p.kill()
                p.communicate()

    def test_two_adds_at_once_on_a_first_run_save_both(self):
        self.run_tool("private", "list")  # only reads: no lock, no state folder
        self.at_once([], ("add", "~/Developer/Acme"), ("add", "~/Work"))
        self.assertEqual(self.saved(), ["Developer/Acme", "Work"])

    def test_a_remove_next_to_an_add_does_not_undo_it(self):
        self.at_once(["Developer/Acme"], ("remove", "~/Developer/Acme"), ("add", "~/Work"))
        self.assertEqual(self.saved(), ["Work"])

    def test_a_folder_inside_that_never_answers_names_only_the_private_folder(self):
        self.build()
        self.private_add("~/Developer/Acme")
        os.environ[HANG_ENV] = "secret-project-zebra"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = self.tool.scan_home(self.home, 30, stall_limit=0.5, progress=True)
        self.assert_no_secrets(err.getvalue() + json.dumps(result), "stall report")
        rows = [r for r in result["not_measured"] if r["reason"] == "no-answer"]
        self.assertEqual([r["rel"] for r in rows], ["Developer/Acme"])

    def test_a_deep_private_folder_handed_between_walkers_stays_one_line(self):
        self.tool.UNIT_DEPTH, self.tool.UNITS_PER_JOB = 1, 1
        self.write("Work/clients/2026/Acme/secret-project-zebra/node_modules/x.js", 100 * KB)
        self.write("Work/clients/2026/Acme/secret-project-zebra/package.json", 10)
        self.write("Work/clients/2026/Acme/ClientDocs/a/b/c/quokka.txt", 70 * KB)
        self.private_add("~/Work/clients/2026/Acme")
        result, items = self.scan()
        self.assert_no_secrets(json.dumps(result), "deep private scan")
        self.assertEqual(items["Work/clients/2026/Acme"]["bytes"],
                         self.plain_total("Work/clients/2026/Acme"))
        self.assertEqual(items["Work/clients/2026/Acme"]["kind"], "private")
