"""The opt-in rule that deletes for good what the tool itself moved to the Trash: only the
very thing the clean log names, and never anything else that happens to be there."""

import errno
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from helpers import HomeTestCase

OLD = "Library/Caches/com.example.old"


class TrashCase(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.log = Path(self.tool.state_dir(self.home), "cleans.jsonl")
        self.trash = Path(self.home, ".Trash")
        self.lsof()
        self.ok("policy", "init")
        self.ok("policy", "set", "moved-to-trash", "clean")

    def ok(self, *args):
        rc, out = self.run_tool(*args)
        self.assertEqual(rc, 0, out)
        return out

    def clock(self, days):
        """Days since now, which is also when the moves of these tests really happen."""
        self.tool._now = lambda: time.time() + days * 86400

    def move(self, *rels):
        """Old caches the tool cleans now: moved to the Trash and recorded."""
        rels = rels or (OLD,)
        for rel in rels:
            self.write(rel + "/sub/blob", 200 * 1024)
        self.clock(40)
        self.ok("scan")
        self.ok("clean")
        self.ok("clean", "--apply")
        for rel in rels:
            self.assertTrue((self.trash / os.path.basename(rel) / "sub/blob").exists())
        self.clock(8)

    def move_own(self, end=""):
        """move() with a name no other run has, for the real lsof: tests may run side by side."""
        name = f"com.example.{uuid.uuid4().hex}{end}"
        self.move("Library/Caches/" + name)
        return name

    def plan(self):
        return json.loads(self.ok("clean", "--json"))["trash"]

    def assert_stays(self, reason, name="com.example.old"):
        """The dry run names the thing with this reason, and --apply leaves it."""
        plan = self.plan()
        self.assertEqual(plan["delete"], [])
        self.assertIn(reason, {r["rel"]: r["reason"] for r in plan["left_alone"]}
                      .get(".Trash/" + name, "not listed"))
        self.assertIn(reason, self.ok("clean"))
        self.ok("clean", "--apply")
        self.assertTrue(os.path.lexists(self.trash / name))

    def events(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def edit_log(self, change):
        events = self.events()
        for e in events:
            for r in e["items"]:
                change(r)
        self.log.write_text("".join(json.dumps(e) + "\n" for e in events))


class TrashRuleTest(TrashCase):
    def test_deleted_for_good_after_the_days_and_not_before(self):
        self.move()
        self.clock(6)
        self.assertEqual(self.plan()["delete"], [])
        self.assertNotIn("for good from the Trash", self.ok("clean"))
        self.clock(8)
        out = self.ok("clean")
        self.assertIn("Would delete for good from the Trash 1 thing", out)
        self.assertIn("~/.Trash/com.example.old  (was ~/" + OLD, out)
        self.assertTrue((self.trash / "com.example.old").exists())
        out = self.ok("clean", "--apply")
        self.assertIn("Deleted for good from the Trash: 1 thing", out)
        self.assertFalse((self.trash / "com.example.old").exists())
        run = json.loads(self.ok("clean", "--log", "--json"))[-1]
        row, = [r for r in run["results"] if r["kind"] == "trash item"]
        self.assertEqual((row["name"], row["was"], row["status"], row["removed"]),
                         ("~/.Trash/com.example.old", "~/" + OLD, "deleted for good", True))
        self.assertTrue(row["moved"].startswith("20"))
        self.assertIn("deleted for good: trash item ~/.Trash/com.example.old",
                      self.ok("clean", "--log"))
        self.assertEqual(self.plan()["left_alone"], [])

    def test_off_until_the_policy_names_it(self):
        self.ok("policy", "init", "--force")
        self.ok("policy", "set", "temp", "clean")
        self.move()
        self.clock(20)
        self.assertIsNone(self.plan())
        self.ok("clean", "--apply")
        self.assertTrue((self.trash / "com.example.old").exists())

    def test_the_days_can_be_changed(self):
        self.assertIn("7 days", self.ok("policy", "set", "moved-to-trash", "clean"))
        self.ok("policy", "set", "moved-to-trash", "clean", "--older-than-days", "3")
        self.move()
        self.clock(4)
        self.assertEqual(len(self.plan()["delete"]), 1)

    def test_a_rule_for_one_thing_beats_the_general_one(self):
        self.write("Library/Caches/com.example.other/blob", 200 * 1024)
        self.move()
        self.ok("scan")
        thing = "~/.Trash/com.example.old"
        self.ok("policy", "set", thing, "clean", "--older-than-days", "90")
        self.assertEqual([r["rel"] for r in self.plan()["delete"]], [".Trash/com.example.other"])
        self.assertIn("7 days ago or earlier:", self.ok("clean"))
        out = self.ok("clean", "--apply")
        self.assertIn("after 7 days there (or the days of its own rule), the next", out)
        self.assertTrue((self.trash / "com.example.old").exists())
        self.assertIn("the next from " + self.tool.when(time.time() + 90 * 86400)[:10], out)
        self.ok("policy", "set", thing, "clean", "--older-than-days", "3")
        self.clock(4)
        self.assertIn("7 days ago or earlier (or the days of its own rule):", self.ok("clean"))
        self.ok("clean", "--apply")
        self.assertFalse((self.trash / "com.example.old").exists())

    def test_a_rule_for_one_thing_gives_other_days_not_fewer_checks(self):
        self.move()
        self.ok("scan")
        self.ok("policy", "set", "~/.Trash/com.example.old", "clean", "--older-than-days", "3")
        file = self.trash / "com.example.old/sub/blob"
        file.write_text("written after the move")
        self.clock(30)
        self.ok("scan")
        self.assert_stays("something in it was written since")
        whole = self.log.read_text()
        with self.log.open("a") as f:
            f.write("{damaged\n")
        self.assertIn("the clean log has a damaged line", self.ok("clean"))
        self.assertEqual(json.loads(self.ok("clean", "--json"))["remove"], [])
        self.log.write_text(whole)
        shutil.rmtree(self.trash / "com.example.old")  # what the user put there: as before
        self.write(".Trash/com.example.old/mine")
        self.ok("scan")
        data = json.loads(self.ok("clean", "--json"))
        self.assertEqual([r["rel"] for r in data["remove"]], [".Trash/com.example.old"])
        self.assertEqual((data["trash"]["delete"], data["trash"]["left_alone"]), ([], []))

    def test_a_run_for_named_paths_deletes_nothing_from_the_trash(self):
        self.move()
        other = "Library/Caches/com.example.other"
        self.write(other + "/blob", 200 * 1024)
        self.ok("scan")
        self.assertIsNone(json.loads(self.ok("clean", "--path", other, "--json"))["trash"])
        self.ok("policy", "set", "library-caches", "clean", "--older-than-days", "1")
        self.assertEqual(len(self.plan()["delete"]), 1)  # due, and in the dry run used now
        self.assertIn("Removed 1 item", self.ok("clean", "--apply", "--path", other))
        self.assertTrue((self.trash / "com.example.other/blob").exists())
        self.assertTrue((self.trash / "com.example.old/sub/blob").exists())

    def test_only_what_the_dry_run_listed(self):
        self.move()
        self.clock(6)
        self.ok("clean")
        self.clock(6.9)
        self.tool._now = lambda: time.time() + 7.5 * 86400  # due since the dry run
        with patch.object(self.tool, "PLAN_MAX_AGE", 10 * 86400):
            self.ok("clean", "--apply")
        self.assertTrue((self.trash / "com.example.old").exists())

    def test_keep_rules_hold(self):
        self.move()
        self.ok("scan")
        self.ok("policy", "set", "~/.Trash/com.example.old", "keep")
        self.assert_stays("your policy says keep")
        other = "Library/Caches/com.example.other"
        self.write(other + "/blob", 200 * 1024)
        self.ok("scan")
        self.ok("clean", "--path", other)
        out = self.ok("clean", "--apply", "--path", other)
        self.assertIn("1 thing this tool may have moved to the Trash", out)
        day = self.tool.when(time.time() + 7 * 86400)[:10]  # of the other one: it moved now
        self.assertIn(f"205 KB that this tool moved waits in the Trash. A clean deletes each "
                      f"thing for good after 7 days there, the next from {day}", out)

    def test_what_the_trash_row_removes_is_not_listed_twice(self):
        self.move()
        self.ok("scan")
        self.ok("policy", "set", "trash", "clean", "--older-than-days", "1")
        data = json.loads(self.ok("clean", "--json"))
        self.assertEqual([r["rel"] for r in data["remove"]], [".Trash/com.example.old"])
        self.assertEqual(data["trash"]["delete"], [])
        self.edit_log(lambda r: r.pop("identity", None))  # now one this rule would leave
        self.assertEqual(self.plan()["left_alone"], [])
        out = self.ok("clean")
        self.assertIn("~/.Trash/com.example.old", out)
        self.assertNotIn("Stays in the Trash", out)
        self.assertIn("Removed 1 item", self.ok("clean", "--apply"))

    def test_report_says_what_waits_and_until_when(self):
        self.write(OLD + "/blob", 200 * 1000)
        self.clock(40)
        self.ok("scan")
        self.ok("clean")
        out = self.ok("clean", "--apply")
        self.assertIn("Free space now:", out)
        self.assertIn("waits in the Trash", out)
        day = self.tool.when(time.time() + 7 * 86400)[:10]
        self.assertIn(f"after 7 days there, the next from {day}", out)
        self.ok("policy", "set", "moved-to-trash", "ask")
        self.write("Library/Caches/com.example.second/blob", 200 * 1000)
        self.ok("scan")
        self.ok("clean")
        out = self.ok("clean", "--apply")
        self.assertIn("until you empty the Trash", out)
        self.assertNotIn("the next from", out)


class TrashProofTest(TrashCase):
    def test_a_thing_the_user_put_there_is_never_listed(self):
        self.move()
        self.write(".Trash/holiday-photos/1.jpg")
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertTrue((self.trash / "holiday-photos/1.jpg").exists())
        self.assertFalse((self.trash / "com.example.old").exists())

    def test_another_thing_with_the_same_name(self):
        self.move()
        shutil.rmtree(self.trash / "com.example.old")  # the user emptied the Trash
        self.write(".Trash/com.example.old/letter.txt")
        self.assert_stays("another thing with this name")
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())

    def test_the_trash_emptied(self):
        self.move()
        self.ok("clean")
        shutil.rmtree(self.trash)
        self.assertIn("already gone", self.ok("clean", "--apply"))
        self.assertEqual(self.plan()["left_alone"], [])

    def test_taken_out_and_thrown_away_again_by_the_user(self):
        self.move()
        os.rename(self.trash / "com.example.old", Path(self.home, "back"))
        os.rename(Path(self.home, "back"), self.trash / "com.example.old")
        self.assert_stays("taken out and put back")

    def test_a_link_in_its_place(self):
        precious = Path(self.outside, "precious")
        precious.write_text("mine")
        self.move()
        shutil.rmtree(self.trash / "com.example.old")
        os.symlink(self.outside, self.trash / "com.example.old")
        self.assert_stays("a link")
        self.assertEqual(precious.read_text(), "mine")

    def test_the_trash_itself_a_link(self):
        self.move()
        os.rename(self.trash, Path(self.outside, "elsewhere"))
        os.symlink(Path(self.outside, "elsewhere"), self.trash)
        self.assert_stays("reached through a link")

    def test_a_place_outside_the_trash(self):
        self.move()
        os.rename(self.trash / "com.example.old", Path(self.home, "com.example.old"))
        self.write("Documents/x/com.example.old")
        for place in ("~/com.example.old", "~/.Trash/../com.example.old", "~/.Trash/..",
                      "~/Documents/x"):
            path = Path(self.home, place[2:])
            identity = self.tool.thing_identity(path)

            def change(r):
                if "trash" in r:
                    r.update(trash=place, identity=identity)
            self.edit_log(change)
            plan = self.plan()
            self.assertEqual(plan["delete"], [])
            self.assertIn("not directly in the Trash", plan["left_alone"][0]["reason"])
            self.ok("clean")
            self.ok("clean", "--apply")
            self.assertTrue(Path(self.home, "com.example.old/sub/blob").exists(), place)
            self.assertTrue(Path(self.home, "Documents/x/com.example.old").exists(), place)

    def test_a_record_from_the_version_before(self):
        self.move()
        self.edit_log(lambda r: r.pop("identity", None))
        self.assert_stays("older version")

    def test_any_part_of_the_identity_must_match(self):
        self.move()
        for key, value in (("volume", "00000000-0000-0000-0000-000000000000"), ("inode", 7),
                           ("born", 1.5), ("changed", 1600000000000000000)):
            saved = self.log.read_text()

            def change(r):
                if "identity" in r:
                    r["identity"][key] = value
            self.edit_log(change)
            self.assertEqual(self.plan()["delete"], [], key)
            self.log.write_text(saved)
        self.assertEqual(len(self.plan()["delete"]), 1)

    def test_written_into_since_the_move(self):
        self.move()
        with open(self.trash / "com.example.old/sub/blob", "ab") as f:
            f.write(b"a program still wrote here")
        self.assert_stays("something in it was written since")
        self.ok("clean")
        out = self.ok("clean", "--apply")
        self.assertIn("1 thing this tool may have moved to the Trash", out)
        self.assertIn("stays there for now (`disk-tool clean` says why)", out)
        self.assertNotIn("the next from", out)  # no date for what will not go

    def test_written_a_moment_after_the_clean_started_and_a_moment_before(self):
        self.move()
        row, = [r for e in self.events() for r in e["items"] if "identity" in r]
        for gap, goes in ((10_000, 0), (-10_000, 1)):  # ten microseconds
            os.utime(self.trash / "com.example.old/sub/blob",
                     ns=(0, int(row["looked"] * 1e9) + gap))
            self.assertEqual(len(self.plan()["delete"]), goes, gap)

    def test_a_running_program_uses_it(self):
        self.move()
        self.lsof("/other" + str(self.trash / "com.example.old/sub/blob"))
        self.assert_stays("a running program uses it")
        self.lsof(own=False)
        self.assert_stays("could not see which files running programs use")

    def test_a_hard_link_made_elsewhere_is_not_a_change(self):
        self.move()
        os.link(self.trash / "com.example.old/sub/blob", Path(self.outside, "link"))
        self.assertEqual(len(self.plan()["delete"]), 1)

    def test_what_the_walk_could_not_see_whole(self):
        self.move()
        measure = self.tool.measure_many
        for what, value, reason in (("mount", True, "another disk is mounted inside it"),
                                    ("timeout", "time", "ran out of time checking it"),
                                    ("no_answer", True, "macOS did not answer"),
                                    ("unreadable", True, "could not look inside all of it")):
            def partly(home, rels, *args, **more):
                res = measure(home, rels, *args, **more)
                for r in rels:
                    res[r][what] = value
                return res
            with self.subTest(what=what), patch.object(self.tool, "measure_many", partly):
                self.assert_stays(reason)

    def test_private_folders(self):
        self.move()
        saved = self.log.read_text()
        self.ok("private", "add", "Library/Caches")  # where it came from
        self.log.write_text(saved)  # even when the log still names it
        self.assertNotIn("com.example.old", self.ok("clean"))
        self.ok("clean", "--apply")
        self.assertTrue((self.trash / "com.example.old/sub/blob").exists())
        self.ok("private", "remove", "Library/Caches")
        self.log.write_text(saved)
        self.ok("private", "add", ".Trash/com.example.old/sub")
        self.assert_stays("private folder")


class TrashRecordTest(TrashCase):
    def test_a_damaged_record_proves_nothing_until_it_is_repaired(self):
        self.move()
        whole = self.log.read_text()
        for broken in ('{"run_id":"half', "{}", whole.splitlines()[0]):
            self.log.write_text(whole + broken + "\n")
            plan = self.plan()
            self.assertEqual((plan["delete"], "damaged" in plan["skipped"]), ([], True))
            self.assertIn("damaged", self.ok("clean"))
        out = self.ok("clean", "--apply")
        self.assertTrue((self.trash / "com.example.old").exists())
        self.assertIn("Removed 1 damaged line from the clean log", out)
        self.assertEqual(len(self.plan()["delete"]), 1)

    def test_damaged_between_list_and_apply(self):
        self.move()
        self.ok("clean")
        with self.log.open("a") as f:
            f.write("garbage\n")
        self.assertIn("damaged", self.ok("clean", "--apply"))
        self.assertTrue((self.trash / "com.example.old").exists())

    def test_a_malformed_identity_is_damage(self):
        self.move()
        whole = self.log.read_text()
        for bad in ([], {}, {"inode": 1}, "x"):
            self.edit_log(lambda r: "identity" in r and r.update(identity=bad))
            self.assertIn("damaged", self.plan()["skipped"], bad)
            self.log.write_text(whole)

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_an_unreadable_record(self):
        self.move()
        self.log.chmod(0)
        self.assertIn("cannot be read", self.plan()["skipped"])
        self.log.chmod(0o600)
        real = self.log.rename(self.log.parent / "real")
        os.symlink(real, self.log)
        self.assertIn("cannot be read", self.plan()["skipped"])

    def test_no_record_at_all(self):
        self.move()
        self.log.unlink()
        self.assertEqual(self.plan()["delete"], [])
        self.ok("clean", "--apply")
        self.assertTrue((self.trash / "com.example.old").exists())

    def test_killed_between_move_and_record(self):
        self.write(OLD + "/blob", 200 * 1024)
        self.clock(40)
        self.ok("scan")
        self.ok("clean")
        child = """
import os, signal, sys
from helpers import load_tool
t = load_tool()
now = t._now
t._now = lambda: now() + 40 * 86400
move = t.remove_item
def stop(*args, **more):
    move(*args, **more)
    os.kill(os.getpid(), signal.SIGKILL)
t.remove_item = stop
t.main(["clean", "--apply", "--home", sys.argv[1]])
"""
        proc = subprocess.run([sys.executable, "-c", child, self.home],
                              cwd=os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertTrue((self.trash / "com.example.old").exists())
        self.assert_stays("stopped before it recorded")

    def test_no_identity_when_another_thing_took_its_place_during_the_move(self):
        rename = self.tool._rename_new

        def swap(src, dest):
            rename(src, dest)
            shutil.rmtree(dest)
            os.mkdir(dest)
        path, record = os.path.dirname(self.write(OLD + "/blob")), {}
        with patch.object(self.tool, "_rename_new", swap):
            self.tool.remove_item(self.home, path, OLD, self.tool.thing_identity(path), record)
        self.assertEqual(record, {"trash": "~/.Trash/com.example.old"})

    def test_a_thing_that_cannot_be_looked_at_after_the_move_is_not_deleted(self):
        path, record = os.path.dirname(self.write(OLD + "/blob")), {}
        known = self.tool.thing_identity(path)
        with patch.object(self.tool, "thing_identity", side_effect=[known, None]):
            how, _ = self.tool.remove_item(self.home, path, OLD, known, record)
        self.assertEqual((how, record), ("moved to the Trash",
                                         {"trash": "~/.Trash/com.example.old"}))
        self.assertTrue((self.trash / "com.example.old/blob").exists())


class TrashApplyTest(TrashCase):
    def test_another_thing_between_list_and_apply(self):
        self.move()
        self.ok("clean")
        shutil.rmtree(self.trash / "com.example.old")
        self.write(".Trash/com.example.old/letter.txt")
        self.assertIn("another thing with this name", self.ok("clean", "--apply"))
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())

    def test_the_record_now_names_another_thing_than_the_list(self):
        self.move()
        self.ok("clean")
        shutil.rmtree(self.trash / "com.example.old")
        letter = self.write(".Trash/com.example.old/letter.txt")
        for old in (letter, os.path.dirname(letter)):
            os.utime(old, (0, 0))
        identity = self.tool.thing_identity(self.trash / "com.example.old")
        self.edit_log(lambda r: "identity" in r and r.update(identity=identity))
        self.assertIn("not the thing the dry run listed", self.ok("clean", "--apply"))
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())

    def apply_with(self, change, look=2):
        """--apply, with `change` run after its first look inside the thing (the plan's), or
        after the second, right before it deletes. `change` gets where the thing is then."""
        measure, looks = self.tool.measure_many, []

        def late(home, rels, *args, **more):
            res = measure(home, rels, *args, **more)
            looks.extend(r for r in rels if r[0] == ".Trash")
            if looks and len(looks) == look:
                looks.append(None)
                change(Path(self.home, *rels[0]))
            return res
        with patch.object(self.tool, "measure_many", late):
            return self.ok("clean", "--apply")

    def test_written_between_the_last_look_and_the_move(self):
        self.write(OLD + "/sub/blob")
        self.clock(40)
        self.ok("scan")
        self.ok("clean")
        remove = self.tool.remove_item

        def late(home, path, *args, **more):  # all checks are done
            self.write(OLD + "/sub/saved")
            return remove(home, path, *args, **more)
        with patch.object(self.tool, "remove_item", late):
            self.assertIn("moved to the Trash", self.ok("clean", "--apply"))
        self.clock(48)
        self.assert_stays("something in it was written since the clean that moved it started")
        self.assertTrue((self.trash / "com.example.old/sub/saved").exists())

    def test_a_record_without_the_start_of_its_clean_proves_nothing(self):
        self.move()
        self.edit_log(lambda r: r.pop("looked", None))
        self.assert_stays("the move could not be proven")
        for bad in (float("nan"), float("inf")):
            self.edit_log(lambda r: "identity" in r and r.update(looked=bad))
            self.assertIn("the clean log has a damaged line", self.ok("clean"), bad)

    def test_what_is_inside_a_thing_that_goes_goes_with_it(self):
        app, blob = "Library/Containers/com.old.app", "Data/Library/Caches/com.old.app/blob"
        cache = f"{app}/Data/Library/Caches"
        for paths in ((), ("--path", app, "--path", cache)):
            with self.subTest(paths=paths):
                self.write(f"{app}/{blob}", 300 * 1024)
                self.write(app + "/Data/Documents/notes", 200 * 1024)
                self.clock(40)
                self.ok("scan")
                self.ok("policy", "set", "~/" + app, "clean", "--older-than-days", "30")
                plan = json.loads(self.ok("clean", "--json", *paths))
                row, = plan["remove"]
                self.assertEqual(row["rel"], app)
                self.assertGreaterEqual(row["bytes"], 500 * 1024)
                self.assertEqual(plan["remove_bytes"], row["bytes"])  # the cache counts once
                self.assertEqual({r["rel"]: r["reason"] for r in plan["left_alone"]},
                                 {cache: f"goes with ~/{app} around it"})
                self.assertIn("moved to the Trash", self.ok("clean", "--apply", *paths))
                self.assertEqual(os.listdir(self.trash), ["com.old.app"])
                self.assertTrue((self.trash / "com.old.app" / blob).exists())
                self.clock(48)
                self.assertEqual([r["rel"] for r in self.plan()["delete"]], [".Trash/com.old.app"])
                self.assertIn("Deleted for good from the Trash: 1 thing",
                              self.ok("clean", "--apply"))
                self.assertEqual(os.listdir(self.trash), [])

    def test_what_is_inside_a_thing_that_stays_goes_on_its_own(self):
        app = "Library/Containers/com.old.app"
        cache = app + "/Data/Library/Caches"
        self.write(cache + "/com.old.app/blob", 300 * 1024)
        self.write(app + "/Data/Documents/notes", 200 * 1024)
        self.clock(40)
        self.ok("scan")
        self.close(os.path.join(self.home, app, "Data/Documents/notes"))
        self.ok("policy", "set", "~/" + app, "clean", "--older-than-days", "30")
        plan = json.loads(self.ok("clean", "--json"))
        self.assertEqual([r["rel"] for r in plan["remove"]], [cache])
        self.assertIn("could not look inside all of it",
                      {r["rel"]: r["reason"] for r in plan["left_alone"]}[app])
        self.ok("clean", "--apply")
        self.assertEqual(os.listdir(self.trash), ["Caches"])
        self.assertTrue(Path(self.home, app, "Data/Documents").exists())

    def test_checked_again_directly_before_deleting(self):
        self.move()
        self.ok("clean")

        def out_and_back(path):
            os.rename(path, Path(self.home, "back"))
            os.rename(Path(self.home, "back"), path)

        def another(path):
            shutil.rmtree(path)
            self.write(".Trash/com.example.old/letter.txt")
        self.assertIn("it changed while the tool looked", self.apply_with(out_and_back))
        self.assertTrue((self.trash / "com.example.old/sub/blob").exists())
        shutil.rmtree(self.trash / "com.example.old")
        self.move()
        self.ok("clean")
        self.assertIn("it changed while the tool looked", self.apply_with(another))
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())
        row, = [r for r in json.loads(self.ok("clean", "--log", "--json"))[-1]["results"]
                if r["kind"] == "trash item"]
        self.assertFalse(row["removed"])
        shutil.rmtree(self.trash / "com.example.old")
        self.move()
        self.ok("clean")

        def an_old_one(path):  # nothing in it is new: only its identity tells
            shutil.rmtree(path)
            os.makedirs(path)
            for old in (self.write(".Trash/com.example.old/letter.txt"), path):
                os.utime(old, (0, 0))
        self.assertIn("another thing with this name is there now",
                      self.apply_at_the_move(before=an_old_one))
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())

    def test_looked_into_again_directly_before_deleting(self):
        self.move()
        self.ok("clean")

        def nested(path):
            with open(path / "sub/blob", "ab") as f:
                f.write(b"a program still wrote here")
        out = self.apply_with(nested, look=1)
        self.assertIn("something in it was written since", out)
        self.assertIn("1 thing this tool may have moved to the Trash", out)
        self.assertNotIn("the next from", out)  # no date for what the last look kept
        self.assert_back("com.example.old/sub/blob", b"a program still wrote here")
        shutil.rmtree(self.trash / "com.example.old")
        self.move()
        self.ok("clean")

        def another(path):
            shutil.rmtree(path)
            os.utime(self.write(".Trash/com.example.old/letter.txt"), (0, 0))
        self.apply_with(another, look=1)
        self.assertTrue((self.trash / "com.example.old/letter.txt").exists())
        shutil.rmtree(self.trash / "com.example.old")
        self.move()
        self.ok("clean")
        self.assertIn("a running program uses it", self.apply_at_the_move(
            after=lambda held: self.lsof(held + "/sub/blob")))  # where lsof sees it then
        self.assert_back("com.example.old/sub/blob")

    def apply_at_the_move(self, before=lambda path: None, after=lambda path: None):
        """--apply, with `before` run directly before the thing moves into the tool's folder,
        when all looks at its old place are done, and `after` directly after."""
        rename = os.rename

        def moving(src, dest):
            ours = os.path.basename(os.path.dirname(dest)) == self.tool.CHECKING
            if ours:
                before(src)
            rename(src, dest)
            if ours:
                after(dest)
        with patch.object(self.tool.os, "rename", moving):
            return self.ok("clean", "--apply")

    def assert_back(self, name, end=b""):
        """It is in the Trash where it was, nothing is left of the tool's folder there, and no
        later clean deletes it."""
        self.assertTrue((self.trash / name).is_dir()
                        or (self.trash / name).read_bytes().endswith(end))
        self.assertEqual(os.listdir(self.trash), [name.split("/")[0]])
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertTrue((self.trash / name).exists())

    def program(self, code, first="", **more):
        """A real program that runs `first`, waits for a line, then runs `code`."""
        proc = subprocess.Popen([sys.executable, "-c",
                                 f"{first}\nprint('up', flush=True); input()\n{code}"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, **more)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline(), "up\n")
        return proc

    def test_a_write_the_last_walk_has_passed_is_not_lost(self):
        name = self.move_own()
        self.ok("clean")
        self.tool.LSOF = "/usr/sbin/lsof"
        file = self.trash / name / "sub/blob"
        writer = self.program(f"""
try:
    with open({str(file)!r}, "r+b") as f:
        f.write(b"saved at the last moment")
    print("written")
except FileNotFoundError:
    print("not there")
""")
        said = []
        out = self.apply_with(lambda _path: said.append(writer.communicate("go\n")[0]))
        if said == ["written\n"]:  # then it must be there
            self.assertTrue(file.exists(), "a program saved a file, and it was deleted for good")
        self.assertEqual(said, ["not there\n"])  # the program knows
        self.assertIn("Deleted for good from the Trash: 1 thing", out)
        self.assertEqual(os.listdir(self.trash), [])

    def test_a_program_that_has_its_folder_open_keeps_it(self):
        name = self.move_own()
        self.ok("clean")
        self.tool.LSOF, self.tool.LOOK_MAX_AGE = "/usr/sbin/lsof", 600
        delete, started = self.tool.delete_from_trash, []

        def late(*args):  # it starts after the plan's look at the open files
            started.append(self.program("open('new', 'w').write('made in the open folder')",
                                        cwd=self.trash / name / "sub"))
            return delete(*args)

        def go(_path=None):  # after the last walk, or, when there is none, after the clean
            if started[0].poll() is None:
                started[0].communicate("go\n")
        with patch.object(self.tool, "delete_from_trash", late):
            out = self.apply_with(go)
        go()
        self.assertIn("a running program uses it", out)
        self.assert_back(name + "/sub/new", b"made in the open folder")

    def test_killed_between_the_rename_and_the_delete(self):
        child = """
import os, shutil, signal, sys
from helpers import load_tool
t = load_tool()
t.LSOF, half = sys.argv[2:]
now = t._now
t._now = lambda: now() + 8 * 86400
def stop(path):
    if half:
        os.unlink(path + "/sub/blob")
    os.kill(os.getpid(), signal.SIGKILL)
t._delete = stop
t.main(["clean", "--apply", "--home", sys.argv[1]])
"""
        for half in ("", "half"):
            with self.subTest(half=half):
                self.move()
                self.ok("clean")
                proc = subprocess.run([sys.executable, "-c", child, self.home, self.tool.LSOF,
                                       half], cwd=os.path.dirname(os.path.abspath(__file__)))
                self.assertEqual(proc.returncode, -signal.SIGKILL)
                self.assertEqual(os.listdir(self.trash), [self.tool.CHECKING])
                self.ok("scan")  # one more thing in the Trash, nothing unknown
                self.assertEqual([r["id"] for r in self.tool.latest_scan(self.home)["items"]
                                  if r["rel"].startswith(".Trash/")], ["trash"])
                self.assertIn("Put back in the Trash what a stopped clean", self.ok("clean"))
                self.assert_stays("taken out and put back")
                self.assert_back("com.example.old/sub" + ("" if half else "/blob"))
                shutil.rmtree(self.trash / "com.example.old")

    def test_a_clean_with_another_state_folder_waits(self):
        delete, tool = self.tool._delete, Path(self.tool.__file__)
        for there in (False, True):  # its state folder, before it starts
            with self.subTest(there=there):
                self.move()
                self.ok("clean")
                state, seen = Path(self.outside, f"state {there}"), []
                if there:
                    (state / "disk-tool").mkdir(parents=True)

                def second(path):  # while the first one is about to delete
                    other = subprocess.Popen(
                        [sys.executable, str(tool), "clean", "--home", self.home],
                        env=dict(os.environ, XDG_STATE_HOME=str(state)),
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                    self.addCleanup(other.communicate)
                    self.addCleanup(other.kill)
                    seen.extend([other, other.stderr.readline(), os.path.exists(path)])
                    delete(path)
                with patch.object(self.tool, "_delete", second):
                    out = self.ok("clean", "--apply")
                other, said, still = seen
                self.assertIn("another disk-tool run is busy", said)
                self.assertTrue(still)
                self.assertIn("Deleted for good from the Trash: 1 thing", out)
                other.communicate(timeout=60)
                self.assertEqual(os.listdir(self.trash), [])

    def test_what_comes_back_never_takes_the_place_of_another_thing(self):
        self.move()
        self.ok("clean")
        letter = "com.example.old/letter.txt"
        out = self.apply_with(lambda path: (self.write(".Trash/" + letter),
                                            (path / "new").mkdir()))
        self.assertTrue((self.trash / letter).exists())
        other, = set(os.listdir(self.trash)) - {"com.example.old"}
        self.assertTrue((self.trash / other / "sub/blob").exists())
        self.assertIn("so it is now ~/.Trash/" + other, out)  # no later clean names it
        self.assertNotIn(other, self.log.read_text())

    def cannot_refuse(self):
        """In place of ctypes.CDLL: what a disk that cannot refuse to replace answers."""
        libc, ctypes = self.tool.ctypes.CDLL, self.tool.ctypes

        class NoExclusiveRename:
            def __init__(self, *_args, **_more):
                self.getattrlist = libc(None).getattrlist

            def renamex_np(self, *_args):
                ctypes.set_errno(errno.ENOTSUP)
                return -1
        return NoExclusiveRename

    def test_what_appears_under_the_name_in_that_moment_is_not_replaced(self):
        there, libc, cannot = os.path.lexists, self.tool.ctypes.CDLL, self.cannot_refuse()
        for back in (False, True):
            for folder in (False, True):
                for refuses in (True, False):
                    with self.subTest(back=back, folder=folder, refuses=refuses):
                        shutil.rmtree(self.trash, ignore_errors=True)
                        rel = (f".Trash/{self.tool.CHECKING}/" if back else "Library/") + "thing"
                        self.write(rel + "/blob" if folder else rel, 10)
                        place, inodes = self.trash / "thing", []

                        def late(path):
                            if there(path) or os.fspath(path) != str(place) or inodes:
                                return there(path)
                            os.makedirs(place if folder else self.trash, exist_ok=True)
                            place.touch()  # nothing was there when the tool looked
                            inodes.append(os.stat(place).st_ino)
                            return False
                        with patch.object(os.path, "lexists", late), patch.object(
                                self.tool.ctypes, "CDLL", libc if refuses else cannot):
                            if back:
                                self.tool.put_back(self.home)
                            else:
                                path = os.path.join(self.home, rel)
                                self.tool.remove_item(self.home, path, rel,
                                                      self.tool.thing_identity(path), {})
                        names = sorted(os.listdir(self.trash))
                        self.assertEqual(len(names), 2, names)
                        self.assertEqual(os.stat(place).st_ino, inodes[0])
                        thing = self.trash / names[1]
                        self.assertTrue((thing / "blob" if folder else thing).stat().st_size)
                        self.assertFalse(there(os.path.join(self.home, rel)))

    def test_a_rename_that_fails_after_the_name_was_taken(self):
        rename, place = os.rename, self.trash / "thing"
        for folder in (False, True):
            for used in (False, True):  # somebody writes to what was put there to take the name
                with self.subTest(folder=folder, used=used):
                    shutil.rmtree(self.trash, ignore_errors=True)
                    self.trash.mkdir()
                    path = os.path.join(self.home, "a folder" if folder else "a file")
                    self.write(path + "/blob" * folder, 10)

                    def fails(src, dest):
                        self.assertTrue(place.is_dir() if folder else place.is_file())
                        if used:
                            (place / "theirs" if folder else place).write_text("theirs")
                            if folder:
                                return rename(src, dest)  # the disk itself refuses this one
                        raise PermissionError(errno.EACCES, "not allowed", src)
                    with patch.object(self.tool.ctypes, "CDLL", self.cannot_refuse()), \
                            patch.object(self.tool.os, "rename", fails):
                        with self.assertRaises(FileExistsError if folder and used
                                               else PermissionError):
                            self.tool._rename_new(path, str(place))
                    self.assertTrue(os.path.exists(path))
                    self.assertEqual(os.listdir(self.trash), ["thing"] if used else [])
                    if used:
                        self.assertEqual((place / "theirs" if folder else place).read_text(),
                                         "theirs")

    def test_what_is_open_before_the_move_is_not_touched(self):
        name = self.move_own()
        self.ok("clean")
        self.tool.LSOF = "/usr/sbin/lsof"
        delete, thing = self.tool.delete_from_trash, self.trash / name
        before, started = self.tool.thing_identity(thing), []

        def late(*args):  # it starts after the plan's look at the open files
            started.append(self.program("f.close(); print('closed', flush=True); input()",
                                        first=f"f = open({str(thing / 'sub/blob')!r})"))
            return delete(*args)
        with patch.object(self.tool, "delete_from_trash", late), \
                patch.object(self.tool, "LOOK_MAX_AGE", 600):
            self.assertIn("a running program uses it", self.ok("clean", "--apply"))
        self.assertEqual(self.tool.thing_identity(thing), before)
        started[0].stdin.write("go\n")
        started[0].stdin.flush()
        self.assertEqual(started[0].stdout.readline(), "closed\n")
        self.assertIn(name, self.ok("clean"))
        self.assertIn("Deleted for good from the Trash: 1 thing", self.ok("clean", "--apply"))
        self.assertEqual(os.listdir(self.trash), [])

    def test_what_cannot_be_looked_at_after_the_move_comes_back(self):
        self.move()
        self.ok("clean")
        look = self.tool.thing_identity
        with patch.object(self.tool, "thing_identity",
                          lambda path: None if self.tool.CHECKING in str(path) else look(path)):
            self.assertIn("another thing with this name is there now",
                          self.ok("clean", "--apply"))
        self.assert_back("com.example.old/sub/blob")

    def test_a_private_folder_named_in_other_capitals_before_it_was_there(self):
        self.ok("private", "add", ".Trash/COM.EXAMPLE.OLD/sub")
        self.move()
        self.assert_stays("it is or holds a private folder")

    def test_taken_out_and_put_back_directly_before_the_move(self):
        self.move()
        self.ok("clean")
        mkdir, after, thing = os.mkdir, [], self.trash / "com.example.old"

        def out_and_back(path, *args, **more):  # the last thing before the identity and the move
            mkdir(path, *args, **more)
            if os.path.basename(path) == self.tool.CHECKING:
                os.rename(thing, Path(self.home, "back"))
                os.rename(Path(self.home, "back"), thing)
                after.append(self.tool.thing_identity(thing))
        with patch.object(self.tool.os, "mkdir", out_and_back):
            self.assertIn("it changed while the tool looked", self.ok("clean", "--apply"))
        self.assertEqual([self.tool.thing_identity(thing)], after)  # it did not even move
        self.assert_back("com.example.old/sub/blob")

    def test_nothing_is_put_back_through_a_linked_trash(self):
        self.ok("scan")
        there = Path(self.outside, "elsewhere", self.tool.CHECKING, "thing")
        there.mkdir(parents=True)
        shutil.rmtree(self.trash, ignore_errors=True)
        self.trash.symlink_to(there.parent.parent)
        self.ok("clean")
        self.assertTrue(there.exists())

    def test_a_look_that_fails_once_costs_at_most_one_thing(self):
        look, names = self.tool.files_in_use, ("com.example.a", "com.example.b", "com.example.c")
        for failing in range(1, 8):  # the plan's look, then two for each thing
            with self.subTest(failing=failing):
                self.move(*("Library/Caches/" + name for name in names))
                self.ok("clean")
                before = {n: self.tool.thing_identity(self.trash / n) for n in names}
                looks = []

                def once():
                    looks.append(None)
                    return ([], False) if len(looks) == failing else look()
                with patch.object(self.tool, "files_in_use", once), \
                        patch.object(self.tool, "LOOK_MAX_AGE", 600):
                    self.assertIn("could not see which files", self.ok("clean", "--apply"))
                left = set(os.listdir(self.trash))
                touched = {n for n in left if self.tool.thing_identity(self.trash / n)
                           != before[n]}
                self.assertEqual(len(touched), failing > 1 and failing % 2)
                self.ok("clean")
                self.ok("clean", "--apply")
                self.assertEqual(set(os.listdir(self.trash)), touched)
                shutil.rmtree(self.trash)

    def test_what_is_stuck_in_the_tools_own_folder_is_said(self):
        self.move()
        self.ok("clean")
        held = self.trash / self.tool.CHECKING
        self.write(f".Trash/{self.tool.CHECKING}/other/blob")
        os.chmod(held, 0o500)
        self.addCleanup(lambda: held.exists() and os.chmod(held, 0o700))
        stuck = "could not be emptied, so nothing can be deleted for good; empty the Trash"
        before = self.tool.thing_identity(self.trash / "com.example.old")
        out = self.ok("clean", "--apply")
        self.assertIn(f"com.example.old: the tool's own folder ~/.Trash/{self.tool.CHECKING} "
                      + stuck, out)
        self.assertNotIn("File exists", out)
        self.assertEqual(self.tool.thing_identity(self.trash / "com.example.old"), before)
        self.ok("policy", "set", "moved-to-trash", "ask")  # said too when nothing is due
        self.assertIn(stuck, self.ok("clean"))
        self.ok("policy", "set", "moved-to-trash", "clean")
        os.chmod(held, 0o700)
        shutil.rmtree(held)  # the Trash emptied of it
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertEqual(os.listdir(self.trash), [])

    def test_names_lsof_writes_in_its_own_way(self):
        self.tool.LSOF = "/usr/sbin/lsof"
        for name in ("line\nbreak", "line\rbreak", "back\\slash", "tab\t", "\u2028x", "\u00fc",
                     "new emoji \U0001fadf"):
            with self.subTest(name=ascii(name)):
                name = self.move_own("." + name)
                with open(self.trash / name / "sub/blob"):
                    self.assert_stays("a running program uses it", name)
                self.assertEqual(len(self.plan()["delete"]), 1)  # closed: it may go
                self.ok("clean")
                self.ok("clean", "--apply")
                self.assertEqual(os.listdir(self.trash), [])

    def test_a_name_with_many_such_characters_is_compared_at_once(self):
        code = r"""
from helpers import load_tool
t = load_tool()
for name, shown, same in (
        ("\u00fca" * 32 + "b", "a" * 64, False), ("\u00fca" * 32 + "b", "xa" * 32 + "b", True),
        ("a\u00fc1" * 60, "a" * 900, False), ("a\u00fc1" * 60, "ax1" * 60, True),
        ("\u00fca" * 120, "xa" * 120, True), ("\u00fca" * 120, "xa" * 119, False),
        ("\u00fcab\u00fcb", "xabxab", True), ("\u00fcab\u00fcb", "xabab", True),
        ("\u00fcab\u00fcb", "xab", False), ("\u00fcab\u00fcb", "xab/xb", False),
        ("\u00fcab\u00fcb", "xabxb.txt", False)):
    t.files_in_use = lambda: (["/home/.Trash/" + shown + "/sub/file"], True)
    assert bool(t.in_use_check()("", (".Trash", name))) == same, ascii((name, shown))
"""
        subprocess.run([sys.executable, "-c", code], check=True, timeout=10,
                       cwd=os.path.dirname(os.path.abspath(__file__)))

    def test_the_rule_turned_off_between_list_and_apply(self):
        self.move()
        for form in ((), ("--json",)):
            with self.subTest(form=form):
                self.ok("policy", "set", "moved-to-trash", "clean", "--older-than-days", "7")
                self.ok("clean")
                self.ok("policy", "set", "moved-to-trash", "ask")
                self.assertIn("the rule is off", self.ok("clean", "--apply", *form))
                self.assertTrue((self.trash / "com.example.old").exists())

    def test_more_days_between_list_and_apply(self):
        self.move()
        self.ok("clean")
        self.ok("policy", "set", "moved-to-trash", "clean", "--older-than-days", "30")
        self.assertIn("not due any more", self.ok("clean", "--apply"))
        self.assertTrue((self.trash / "com.example.old").exists())

    def test_the_other_name_of_a_hard_link_keeps_its_permissions(self):
        other, thing = os.path.join(self.outside, "other"), self.mkdir("thing/sub")
        with open(other, "w") as f:
            f.write("mine")
        os.chmod(other, 0o444)
        os.link(other, thing + "/link")  # alone: removing a folder first unlocks this one
        for folder in (thing, os.path.dirname(thing)):
            os.chmod(folder, 0o500)  # as in Go's module cache
        self.tool._delete(os.path.dirname(thing))
        self.assertFalse(os.path.exists(os.path.dirname(thing)))
        self.assertEqual(os.stat(other).st_mode & 0o777, 0o444)

    def test_a_failed_delete_is_said_and_recorded(self):
        self.move()
        self.ok("clean")
        with patch.object(self.tool, "_delete", side_effect=PermissionError(1, "refused")):
            self.assertIn("could not remove it", self.ok("clean", "--apply"))
        self.assertIn("could not remove it: trash item", self.ok("clean", "--log"))

    def test_a_damaged_plan_deletes_nothing(self):
        self.move()
        self.ok("clean")
        path = self.tool._plan_file(self.home)
        for bad in ({"x": 1}, [1], [{"rel": 1}], [{"rel": ".Trash/com.example.old"}], "x"):
            with open(path) as f:
                plan = json.load(f)
            plan["trash"] = bad
            with open(path, "w") as f:
                json.dump(plan, f)
            self.ok("clean", "--apply")
            self.assertTrue((self.trash / "com.example.old").exists())
            self.ok("clean")


class TrashTrimTest(TrashCase):
    def runs(self):
        return {e["run_id"] for e in self.events()}

    def test_trimming_keeps_what_still_waits(self):
        self.move()
        first = self.events()[0]["run_id"]
        self.clock(1)
        for runs, size, most in ((2, 5000000, 3), (200, 1, 2)):
            self.tool.CLEAN_LOG_RUNS, self.tool.CLEAN_LOG_BYTES = runs, size
            for _ in range(3):
                self.ok("clean")
                self.ok("clean", "--apply")
            self.assertIn(first, self.runs())
            self.assertLessEqual(len(self.runs()), most)
        self.clock(8)
        self.assertEqual(len(self.plan()["delete"]), 1)
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertFalse((self.trash / "com.example.old").exists())
        self.assertNotIn(first, self.runs())  # nothing of it waits any more

    def test_a_trimmed_run_keeps_only_the_waiting_things(self):
        self.write("Library/Caches/com.example.gone/blob", 200 * 1024)
        self.move()
        shutil.rmtree(self.trash / "com.example.gone")
        self.tool.CLEAN_LOG_BYTES = 1
        self.clock(1)
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertIn("com.example.old", self.log.read_text())
        self.assertNotIn("com.example.gone", self.log.read_text())
        self.assertIn("moved to the Trash: path ~/" + OLD, self.ok("clean", "--log"))

    def test_what_cannot_be_looked_at_is_kept(self):
        self.move()
        self.tool.CLEAN_LOG_BYTES = 1
        self.clock(1)
        self.ok("clean")
        self.trash.chmod(0)
        try:
            self.ok("clean", "--apply")
        finally:
            self.trash.chmod(0o700)
        self.clock(8)
        self.assertEqual(len(self.plan()["delete"]), 1)
