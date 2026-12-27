"""Time in the Trash and changes that a later clean must distinguish from a macOS mark."""

import ctypes
import datetime
import json
import os
import shutil
import struct
import time
from pathlib import Path
from unittest.mock import patch

from test_trash import OLD, TrashCase


class TrashTimeTest(TrashCase):
    def setUp(self):
        super().setUp()
        self.item = self.trash / Path(OLD).name

    def mark(self, path):
        before = path.stat()
        self.assertEqual(ctypes.CDLL(None).setxattr(
            os.fsencode(path), b"com.example.mark", b"x", ctypes.c_size_t(1), 0, 0), 0)
        self.assertGreater(path.stat().st_ctime_ns, before.st_ctime_ns)
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)

    def during_walk(self, change):
        measure = self.tool.measure_many
        seen = []

        def late(home, rels, *args, **kwargs):
            answer = measure(home, rels, *args, **kwargs)
            for rel in rels:
                if self.tool.CHECKING in rel:
                    seen.append(rel)
                    change(Path(home, *rel))
            return answer
        with patch.object(self.tool, "measure_many", late):
            out = self.ok("clean", "--apply")
        self.assertTrue(seen)
        return out

    def test_mark_after_move_and_between_list_and_apply(self):
        self.move(OLD, OLD + "2")
        for item in self.trash.iterdir():
            self.mark(item)
        self.assertEqual(len(self.plan()["delete"]), 2)
        self.mark(self.item)
        self.ok("clean", "--apply")
        self.assertEqual(os.listdir(self.trash), [])

    def test_mark_just_before_rename(self):
        self.move()
        self.ok("clean")
        mkdir = os.mkdir

        def late(path, *args, **kwargs):
            mkdir(path, *args, **kwargs)
            if os.path.basename(path) == self.tool.CHECKING:
                self.mark(self.item)
        with patch.object(os, "mkdir", late):
            self.ok("clean", "--apply")
        self.assertFalse(self.item.exists())

    def test_mark_during_last_walk(self):
        self.move()
        self.ok("clean")
        self.during_walk(self.mark)
        self.assertFalse(self.item.exists())

    def test_old_log_used_ctime_just_after_entry(self):
        self.move()
        self.mark(self.item)
        changed = self.item.stat().st_ctime_ns

        def old(row):
            if "identity" in row:
                row["identity"] = {k: row["identity"][k] for k in ("volume", "inode", "born")}
                row["identity"]["changed"] = changed
        self.edit_log(old)
        saved = self.log.read_bytes()
        self.mark(self.item)
        self.assertEqual(len(self.plan()["delete"]), 1)
        self.assertEqual(self.log.read_bytes(), saved)
        self.ok("clean", "--apply")
        self.assertFalse(self.item.exists())

    def test_old_log_allows_less_than_one_second_after_entry(self):
        self.move()
        added = self.tool._added_ns(self.item)
        for gap, due in ((-1, False), (0, True), (999999999, True), (10**9, False)):
            def old(row):
                if "identity" in row:
                    row["identity"].pop("generation", None)
                    row["identity"]["changed"] = added + gap
            self.edit_log(old)
            self.assertEqual(bool(self.plan()["delete"]), due, gap)

    def test_old_log_after_clock_correction_and_return(self):
        self.move()

        def ahead(row):
            if "identity" in row:
                row["identity"].pop("generation")
                row["identity"]["changed"] += 3600 * 10**9
                row["looked"] += 3600
        self.edit_log(ahead)
        self.item.rename(Path(self.home, "back")).rename(self.item)
        self.assert_stays("taken out and put back")

    def test_old_log_still_checks_the_thing_and_entry_time_just_before_rename(self):
        self.move()
        row, = self.plan()["delete"]
        row["identity"].pop("generation")

        def check():
            return self.tool.delete_checked(self.home, row, (), self.tool.in_use_check(), 30, 5)
        with self.added_time(None):
            self.assertEqual(check(), self.tool.NO_ADDED)
        row["identity"]["inode"] += 1  # another thing with the very same entry time
        self.assertEqual(check(), self.tool.CHANGED_DURING)
        self.assertTrue(self.item.exists())

    def test_rename_must_advance_entry_time(self):
        self.move()
        self.ok("clean")
        stamp = struct.pack("=qq", *divmod(self.tool._added_ns(self.item), 10**9))
        with self.added_time(stamp, lambda p: self.tool.CHECKING in p.parts):
            self.assertIn(self.tool.CHANGED_DURING, self.ok("clean", "--apply"))
        self.assertTrue(self.item.exists())

    def test_rename_must_preserve_change_count(self):
        self.move()
        self.ok("clean")
        rename = os.rename

        def write(src, dest):
            rename(src, dest)
            if self.tool.CHECKING in Path(dest).parts:
                original = os.stat(dest).st_mtime_ns
                new = Path(dest, "new")
                new.write_text("keep")
                for path in (new, dest):
                    os.utime(path, ns=(original, original))
        with patch.object(os, "rename", write):
            self.assertIn(self.tool.CHANGED_DURING, self.ok("clean", "--apply"))
        self.assertTrue((self.item / "new").exists())

    def test_no_entry_time_at_source_allows_move_but_not_deletion(self):
        with self.added_time(None, lambda p: p == Path(self.home, OLD)):
            self.move()
        self.assert_stays("move could not be proven")

    def test_out_and_back_in_one_second(self):
        for n in range(3):
            start = time.time_ns() // 10**9
            path = Path(self.write(OLD + "/blob")).parent
            record = {"name": "~/" + OLD, "looked": time.time()}
            self.tool.remove_item(self.home, str(path), OLD, self.tool.thing_identity(path), record)
            self.item.rename(path).rename(self.item)
            if time.time_ns() // 10**9 == start:
                self.assertIn("taken out and put back", self.tool.trash_problem(
                    self.home, record["trash"], record))
                return
            shutil.rmtree(self.item)
        self.fail("could not make two moves in the same second")

    def test_metadata_and_rename_within_the_same_folder(self):
        self.move()
        self.item.chmod(0o750)
        self.item.rename(self.trash / "other").rename(self.item)
        self.assertEqual(len(self.plan()["delete"]), 1)
        self.ok("clean", "--apply")
        self.assertFalse(self.item.exists())

    def added_time(self, value, where=lambda path: True):
        attribute = self.tool._attribute

        def read(path, common, volume, size):
            if common == 0x10000000 and where(Path(path)):
                return value
            return attribute(path, common, volume, size)
        return patch.object(self.tool, "_attribute", read)

    def test_no_added_time(self):
        self.move()
        for value in (None, bytes(16)):
            with self.added_time(value):
                self.assert_stays("when it entered")

    def test_unproven_move_records_no_identity(self):
        for n, value in enumerate((None, struct.pack("=qq", 1234, 0))):
            rel = OLD + str(n)
            path = self.write(rel)
            record = {}
            with self.added_time(value):
                self.tool.remove_item(self.home, path, rel, self.tool.thing_identity(path), record)
            self.assertEqual(record, {"trash": "~/.Trash/" + Path(rel).name})

    def test_no_added_time_after_rename(self):
        self.move()
        self.ok("clean")
        with self.added_time(None, lambda p: self.tool.CHECKING in p.parts):
            self.assertIn("when it entered", self.ok("clean", "--apply"))
        self.assertTrue(self.item.exists())

    def test_no_added_time_after_last_walk(self):
        self.move()
        self.ok("clean")
        passed = []
        with self.added_time(None, lambda p: passed and p == passed[0]):
            self.assertIn("when it entered", self.during_walk(passed.append))
        self.assertTrue(self.item.exists())

    def test_no_change_count_still_checks_the_folder_after_the_walk(self):
        attribute = self.tool._attribute

        def without_count(path, common, volume, size):
            if common != 0x80000:
                return attribute(path, common, volume, size)
        with patch.object(self.tool, "_attribute", without_count):
            self.move()
            self.ok("clean")
            self.during_walk(lambda p: (p / "new").touch())
            self.assertTrue((self.item / "new").exists())

    def test_changed_entries_even_when_the_file_has_an_old_date(self):
        for during in (False, True):
            names = [OLD + str(n) for n in range(4)]
            self.move(*names)
            self.ok("clean")

            def change(item):
                n = int(item.name[-1])
                folder = item / "sub" if n % 2 else item
                if n < 2:
                    new = folder / "new"
                    new.write_text("keep")
                    os.utime(new, (1, 1))
                elif n == 2:
                    (folder / "sub").rename(Path(self.outside, "removed" + str(during)))
                else:
                    (folder / "blob").unlink()
            if during:
                self.during_walk(change)
            else:
                for item in self.trash.iterdir():
                    change(item)
                self.assertEqual(len(self.plan()["left_alone"]), 4)
                self.ok("clean", "--apply")
            self.assertEqual(sorted(os.listdir(self.trash)), [Path(n).name for n in names])
            shutil.rmtree(self.trash)

    def test_file_itself_and_a_second_name_for_it(self):
        paths = [OLD + str(i) for i in range(3)]
        for path in paths:
            self.write(path, 200 * 1024)
        self.clock(40)
        self.ok("scan")
        self.ok("clean")
        self.ok("clean", "--apply")
        self.clock(8)
        link, written, copied = [self.trash / Path(p).name for p in paths]
        other = Path(self.outside, "other")
        os.link(link, other)
        self.mark(link)
        written.write_text("new")
        old = copied.stat().st_mtime_ns
        copied.write_text("new with old date")
        os.utime(copied, ns=(old, old))
        self.assertEqual([r["rel"] for r in self.plan()["delete"]], [".Trash/" + link.name])
        self.ok("clean", "--apply")
        self.assertTrue(other.exists())
        self.assertFalse(link.exists())
        self.assertTrue(written.exists() and copied.exists())

    def test_same_weekday_two_minutes_earlier_and_clock_set_back(self):
        self.move()
        moved = datetime.datetime(2023, 1, 1, 11, 6)
        seconds = int(moved.timestamp())
        self.edit_log(lambda r: "identity" in r and r["identity"].update(changed=seconds * 10**9))
        identity = self.tool.thing_identity

        def at_move(path):
            result = identity(path)
            if Path(path) == self.item:
                result["changed"] = seconds * 10**9
            return result
        with patch.object(self.tool, "thing_identity", at_move):
            self.tool._now = lambda: seconds - 1
            self.ok("policy", "set", "moved-to-trash", "clean", "--older-than-days", "0")
            with self.subTest("before the move"):
                self.assertEqual(self.plan()["delete"], [])
            self.ok("policy", "set", "moved-to-trash", "clean")
            self.tool._now = lambda: datetime.datetime(2023, 1, 7, 23, 59).timestamp()
            self.assertEqual(self.plan()["delete"], [])
            self.assertIn("the next from 2023-01-08", self.ok("clean", "--apply"))
            self.tool._now = lambda: datetime.datetime(2023, 1, 8, 11, 4).timestamp()
            self.assertEqual(self.tool.days_since(seconds), 6)
            self.assertIn("due 2023-01-08", self.ok("clean"))
            row, = self.plan()["delete"]
            self.assertEqual(row["due"], "2023-01-08")
            self.assertEqual(len(json.loads(self.ok("clean", "--apply", "--json"))
                                 ["trash"]["deleted"]), 1)
            self.assertFalse(self.item.exists())

    def test_due_date_across_the_spring_clock_change(self):
        with patch.dict(os.environ, TZ="America/New_York"):
            time.tzset()
            self.addCleanup(time.tzset)
            moved = int(datetime.datetime(2023, 3, 5, 23, 30).timestamp())
            row = {"identity": {"changed": moved * 10**9}, "rel": ".Trash/item"}
            self.assertEqual(self.tool._trash_due({}, row, 7), datetime.date(2023, 3, 12))

    def test_keep_after_listing_stops_deletion_and_the_waiting_date(self):
        self.move()
        self.assertEqual(len(self.plan()["delete"]), 1)
        self.ok("policy", "set", "library-caches", "keep")
        out = self.ok("clean", "--apply")
        self.assertIn("your policy says keep", out)
        self.assertNotIn("the next from", out)
        self.assert_stays("your policy says keep")
        self.write(OLD + "/new")
        self.ok("clean", "--path", OLD)
        out = self.ok("clean", "--apply", "--path", OLD)  # no Trash plan to report from
        self.assertIn("stays there for now", out)
        self.assertNotIn("the next from", out)
        self.ok("policy", "set", "~/" + OLD, "ask")
        self.assertEqual(len(self.plan()["delete"]), 1)

    def test_kind_keep_applies_only_without_an_item_rule(self):
        self.move()
        self.ok("policy", "set", "cache", "keep")
        self.assertEqual(len(self.plan()["delete"]), 1)  # default library-caches clean
        self.ok("policy", "set", "library-caches", "ask")
        self.assertEqual(len(self.plan()["delete"]), 1)
        path = Path(self.tool.policy_path(self.home))
        policy = json.loads(path.read_text())
        del policy["items"]["library-caches"]
        path.write_text(json.dumps(policy))
        self.assert_stays("your policy says keep")

    def test_parts_inherit_a_container_keep_after_the_move(self):
        builds = "Library/Developer/Xcode/DerivedData"
        packages = "Library/Caches/org.swift.swiftpm"
        self.move(builds + "/App-x", packages + "/repositories/package")
        self.write(builds + "/App-x/new")
        self.write(packages + "/repositories/other/new")
        self.ok("scan")
        for container in (builds, packages):
            self.ok("policy", "set", "~/" + container, "keep")
        self.assertEqual({r["rel"]: r["reason"] for r in self.plan()["left_alone"]},
                         {".Trash/App-x": "your policy says keep",
                          ".Trash/package": "your policy says keep"})
        self.assertNotIn("the next from", self.ok("clean", "--apply"))
        self.assertEqual(sorted(os.listdir(self.trash)), ["App-x", "package"])
        self.ok("policy", "set", "~/" + builds + "/App-x", "ask")
        self.ok("policy", "set", "~/.Trash/package", "clean", "--older-than-days", "3")
        self.assertEqual(len(self.plan()["delete"]), 2)
        self.ok("clean", "--apply")
        self.assertEqual(os.listdir(self.trash), [])

    def test_trash_clean_beats_item_keep_but_not_the_exact_original_path(self):
        self.move(OLD, OLD + "2", OLD + "3")
        self.write(OLD + "3/new")
        self.ok("scan")
        self.clock(4)

        def clean_in_trash(suffix):
            self.ok("policy", "set", "~/.Trash/" + self.item.name + suffix, "clean",
                    "--older-than-days", "3")
        clean_in_trash("")
        self.ok("policy", "set", "library-caches", "keep")
        clean_in_trash("2")
        clean_in_trash("3")
        self.ok("policy", "set", "~/" + OLD + "3", "keep")
        plan = self.plan()
        self.assertEqual([r["name"] for r in plan["delete"]], ["~/" + OLD, "~/" + OLD + "2"])
        self.assertEqual([r["reason"] for r in plan["left_alone"]], ["your policy says keep"])
        self.ok("clean", "--apply")
        self.assertEqual(os.listdir(self.trash), [self.item.name + "3"])

    def test_missing_or_unknown_id_still_uses_the_original_path(self):
        self.move()
        self.ok("policy", "set", "library-caches", "keep")
        for value in (None, [], "absent"):
            def change(row):
                if "identity" in row:
                    if value is None:
                        row.pop("id")
                    else:
                        row["id"] = value
            self.edit_log(change)
            self.assertEqual(len(self.plan()["delete"]), 1)
        self.ok("policy", "set", "~/" + OLD, "keep")
        self.assert_stays("your policy says keep")

    def test_days_beyond_the_calendar(self):
        self.move(OLD, OLD + "2")
        self.ok("scan")
        other = self.trash / (self.item.name + "2")
        for target in ("moved-to-trash", "~/.Trash/" + self.item.name):
            self.ok("policy", "set", "moved-to-trash", "clean")
            for days in ("3000000", "999999999999"):
                with self.subTest(target=target, days=days):
                    self.ok("policy", "set", target, "clean", "--older-than-days", days)
                    self.assertNotIn(".Trash/" + self.item.name,
                                     [r["rel"] for r in self.plan()["delete"]])
                    self.assertIn("the next from 9999-12-31", self.ok("clean", "--apply"))
                    self.assertTrue(self.item.exists())
                    self.assertEqual(other.exists(), target == "moved-to-trash")
