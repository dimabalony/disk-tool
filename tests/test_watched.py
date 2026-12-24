"""What watch can tell, even when two runs saw different parts of the disk."""
import hashlib
import json
import os
import random
from unittest.mock import patch

from helpers import HomeTestCase


MB = 1000000


def item(rel, mb, name="unknown", partial=False):
    kind = name if name in ("private", "unknown") else "cache"
    return dict(rel=rel, bytes=mb * MB, on_disk=mb * MB, id=name, kind=kind,
                partial=partial, description="", last_changed_epoch=None if kind == "private" else 0)


def place(mb, missing=0):
    return dict(path="/private/var", bytes=mb * MB, on_disk=mb * MB,
                partial=bool(missing), not_measured=missing, description="", biggest_inside=[])


class Watched(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.CHANGE_MIN_BYTES = 1
        self.day = 0

    def run_day(self, *items, gap=None, cut=None, outside=None, volumes=None, new=False,
                manual=False, free=100000, error=""):
        t = self.tool
        self.day += 1
        epoch = 1767268800 + self.day * 86400
        catalog = dict(t.CATALOG_MARKS)
        if new:
            catalog["added"] = 1
        scan = dict(home=self.home, scanned_at_epoch=epoch, scanned_at=t.iso(epoch),
                    catalog=catalog, private=t.load_private(self.home), items=list(items),
                    kinds=dict.fromkeys(t.KINDS, 0), complete=not cut, timed_out=bool(cut),
                    not_measured=[dict(rel=gap, reason="permission")] if gap else [],
                    not_reached=[dict(rel=cut, status="partly")] if cut else [],
                    disk=dict(total=500000 * MB, free=free * MB, volumes=volumes or {}),
                    outside=dict(scanned=True, locations=[outside] if outside else []))
        for name in error:
            path = "work/" + "x" * 1024 + name
            scan["not_measured"].append(dict(rel=path, reason="error"))
        with patch.object(t, "scan_home", return_value=scan):
            rc, out = self.run_tool(*(("scan", "--json") if manual else ("watch", "--no-notify")))
        self.assertIn(rc, (0, 3), out)
        if manual:
            return json.loads(out)["changes"]
        return t.read_change_log(self.home)[-1]

    def changes(self):
        rc, out = self.run_tool("why", "--since", "60d", "--json")
        self.assertEqual(rc, 0, out)
        report = json.loads(out)
        return {r["box"]: r["delta"] // MB for r in report["took"] + report["gave_back"]}

    def test_new_pattern_matches_an_item_already_counted_separately(self):
        path = "Library/Caches/B"
        self.run_day(item(path, 60, "library-caches"))
        self.run_day(item(path, 60, "added"), new=True)
        self.assertEqual(self.changes(), {})

    def test_manual_scan_cannot_turn_first_measurement_into_growth(self):
        first = self.run_day(gap="dotnew")
        self.run_day(item("dotnew", 400), manual=True)
        last = self.run_day(item("dotnew", 400))
        self.assertEqual(last["since_epoch"], first["at_epoch"])
        self.assertEqual(self.changes(), {})

    def test_new_item_and_unreadable_parent_never_count_the_same_space(self):
        big = item("Library/Big", 570, "added")
        self.run_day(item("Library", 620))
        second = self.run_day(item("Library", 0, partial=True), big, new=True, gap="Library/misc")
        self.assertLessEqual(second["boxes"]["~/Library"] + second["boxes"]["catalog:added"],
                             620 * MB)
        self.assertEqual(self.changes(), {})
        self.run_day(item("Library", 50), big, new=True)
        self.assertEqual(self.changes(), {})

    def test_partly_read_then_not_at_all(self):
        self.run_day(item("Library", 190, partial=True), gap="Library/misc")
        self.run_day(gap="Library")
        self.assertEqual(self.changes(), {})

    def test_visible_growth_with_different_long_paths_and_then_removal(self):
        self.run_day(item("work", 500))
        self.run_day(item("work", 100, partial=True), error="ABCDE")
        grown = self.run_day(item("work", 300, partial=True), error="FGH")
        self.assertEqual(grown["moves"], {})
        self.assertEqual(self.run_day()["moves"], {"~/work": -500 * MB})

    def test_different_long_paths_do_not_invent_growth_or_loss(self):
        self.run_day(item("work", 500))
        for size, hidden in ((100, "A"), (300, "B"), (500, "")):
            entry = self.run_day(item("work", size, partial=bool(hidden)), error=hidden)
            self.assertEqual(entry["moves"], {})

    def test_same_long_paths_in_any_order_show_growth_and_shrinkage(self):
        self.run_day(item("work", 500))
        self.run_day(item("work", 100, partial=True), error="AB")
        ledger = self.tool.load_ledger(self.home)
        self.assertNotIn("x" * 1024, json.dumps(ledger))
        paths = "\0".join("work/" + "x" * 1024 + name for name in "AB")
        mark = "\0" + hashlib.sha256(paths.encode()).hexdigest()[:16]
        self.assertEqual(ledger["rows"]["work"]["read"][0][0], [mark])
        for size, hidden, change in ((300, "BA", 200), (220, "AB", -80)):
            entry = self.run_day(item("work", size, partial=True), error=hidden)
            self.assertEqual(entry["moves"], {"~/work": change * MB})

    def test_old_long_path_mark_is_read_but_never_matched(self):
        t = self.tool
        self.run_day(item("work", 500))
        self.run_day(item("work", 100, partial=True), error="A")
        ledger = t.load_ledger(self.home)
        ledger["rows"]["work"]["read"] = [[["\0"], 100 * MB]]
        ledger["gaps"] = [["work/" + "x" * 1024 + "A", False, False]]
        t._write_json(t.ledger_path(self.home), ledger)
        entry = self.run_day(item("work", 300, partial=True), error="A")
        self.assertFalse(entry["baseline"])
        self.assertEqual(entry["moves"], {})
        self.assertNotIn("x" * 1024, json.dumps(t.load_ledger(self.home)))

    def test_private_add_scrubs_long_paths_and_keeps_the_partial_reading(self):
        self.run_day(item("work", 100, partial=True), error="A")
        self.assertEqual(self.run_tool("private", "add", "work")[0], 0)
        ledger = self.tool.load_ledger(self.home)
        self.assertNotIn("x" * 1024, json.dumps(ledger))
        self.assertFalse(ledger["rows"]["work"]["whole"])
        self.assertTrue(ledger["rows"]["work"]["read"])

    def test_watch_replaces_a_record_with_a_null_size(self):
        t = self.tool
        self.run_day(item("work", 100))
        record = t.load_ledger(self.home)
        record["rows"]["work"]["size"] = None
        t._write_json(t.ledger_path(self.home), record)
        self.assertTrue(self.run_day(item("work", 120))["baseline"])
        self.assertEqual(t.load_ledger(self.home)["rows"]["work"]["size"], 120 * MB)

    def test_wrong_types_in_saved_records_are_rejected(self):
        t = self.tool
        for _ in range(2):
            self.run_day(item("work", 100, partial=True), gap="work/closed")
        for name, keys, bad in (
                ("watched", ("catalog",), {"cache": False}),
                ("watched", ("rows", "work", "known"), 1),
                ("watched", ("rows", "work", "read"), {}),
                ("watched", ("rows", "work", "read", 0, 0), [False]),
                ("watched", ("rows", "work", "read", 0, 1), "100"),
                ("watched", ("gaps", 0), ["work", False]),
                ("watched", ("private",), [None]),
                ("watched", ("free",), True),
                ("watched", ("at_epoch",), 1e30),
                ("latest", ("scanned_at_epoch",), 1e30),
                ("latest", ("disk", "free"), False),
                ("latest", ("items", 0, "on_disk"), None),
                ("latest", ("not_measured", 0, "reason"), []),
                ("previous", ("items",), {}),
                ("previous", ("items", 0, "rel"), 7),
                ("previous", ("items", 0, "bytes"), "100"),
                ("first-seen", ("items", "work", "first_seen_epoch"), True),
                ("first-seen", ("started_epoch",), 1e30),
                ("first-seen", ("items", "work", "first_seen_epoch"), 1e30),
                ("first-seen", ("items", "work", "last_seen_epoch"), None)):
            with self.subTest(name=name, keys=keys):
                path = os.path.join(t.state_dir(self.home), name + ".json")
                data = row = t._read_json(path)
                for key in keys[:-1]:
                    row = row[key]
                row[keys[-1]] = bad
                with patch.object(json, "load", return_value=data):
                    self.assertIsNone(t._read_json(path))

    def published_scan(self):
        # Before copy accounting: only bytes, no catalog marks or volume roles.
        row = dict(rel="work", id="unknown", kind="unknown", description="", bytes=10,
                   last_changed_epoch=1, biggest_inside=[dict(name="src", bytes=10)],
                   whole_folder_bytes=12, counted_elsewhere=dict(bytes=2, by_kind={"dev": 2},
                                                               names=["target"]))
        place = dict(path="/Library", description="", bytes=5, not_measured=0, partial=False,
                     biggest_inside=[dict(name="Caches", bytes=5)])
        return dict(scanned_at=self.tool.iso(2), scanned_at_epoch=2, disk=dict(free=100), items=[row],
                    projects={"work": dict(newest=1, newest_all=2, git=False, partial=False)},
                    kotlin_pins=[dict(project="work", version="1.9.0")],
                    kotlin_catalogs=[dict(project="work", read=True)],
                    outside=dict(scanned=True, locations=[place], local_snapshots=None),
                    not_measured=[dict(rel="other", reason="permission")])

    def test_published_scan_still_loads(self):
        scan = self.published_scan()
        self.tool.save_scan(self.home, scan)
        self.assertEqual(self.tool.latest_scan(self.home), scan)

    def test_damaged_nested_scan_fields_are_rejected(self):
        t = self.tool
        for path, bad in (
                ("projects.work", None), ("projects.work.newest", True),
                ("projects.work.newest_all", []), ("projects.work.git", 1),
                ("projects.work.partial", "no"), ("kotlin_pins.0", {"project": "work"}),
                ("kotlin_catalogs.0.read", 1), ("not_measured.0.id", []),
                ("items.0.last_changed_epoch", "yesterday"), ("items.0.whole_folder_bytes", []),
                ("items.0.whole_folder_on_disk", True), ("items.0.biggest_inside.0.private", 0),
                ("items.0.counted_elsewhere.names", [1]), ("items.0.counted_elsewhere.by_kind", {"dev": False}),
                ("items.0.counted_elsewhere.bytes", None), ("items.0.counted_elsewhere.on_disk", "1"),
                ("outside", []), ("outside.scanned", 0), ("outside.locations", {}),
                ("outside.complete", 1), ("outside.seconds", []), ("outside.bytes", None),
                ("outside.locations.0.path", None), ("outside.locations.0.description", 7),
                ("outside.locations.0.bytes", False), ("outside.locations.0.partial", 0),
                ("outside.locations.0.not_measured", "1"), ("outside.locations.0.on_disk", []),
                ("outside.locations.0.cut", 1), ("outside.locations.0.gap_mark", False),
                ("outside.locations.0.biggest_inside", {}), ("outside.locations.0.biggest_inside.0.name", 1),
                ("outside.locations.0.biggest_inside.0.on_disk", True), ("outside.local_snapshots", []),
                ("outside.other_accounts", [None]), ("outside.on_disk", False)):
            with self.subTest(path=path):
                scan = row = self.published_scan()
                *parents, key = path.split(".")
                for part in parents:
                    row = row[int(part) if isinstance(row, list) else part]
                row[int(key) if isinstance(row, list) else key] = bad
                with self.assertRaises((KeyError, TypeError, ValueError)):
                    t._check_record("previous.json", scan)

    def test_time_limit_in_caches_does_not_hide_growth_next_to_it(self):
        cache = item("Library/Caches/A", 70, "library-caches")
        self.run_day(item("Library", 50), cache)
        self.run_day(item("Library", 50), cut="Library/Caches")
        self.run_day(item("Library", 330), cache)
        self.assertEqual(self.changes(), {"~/Library": 280})

    def test_make_private_and_public_after_an_unreadable_day(self):
        self.run_day(item("stuff", 460))
        for action, name in (("add", "private"), ("remove", "unknown")):
            self.run_day(gap="stuff")
            self.run_tool("private", action, "stuff")
            self.run_day(item("stuff", 460, name))
            self.assertEqual(self.changes(), {})

    def test_nested_private_setting_does_not_restart_the_parent_every_day(self):
        self.run_tool("private", "add", "stuff")
        self.run_tool("private", "add", "stuff/inside")
        self.run_day()
        self.run_day(item("stuff", 600, "private"))
        self.assertEqual(self.changes(), {"private:~/stuff": 600})

    def test_first_watch_after_manual_scan_has_no_whole_outside_size(self):
        self.run_day(outside=place(800, 1), manual=True)
        first = self.run_day(outside=place(800, 1))
        self.assertTrue(first["baseline"])
        self.run_day(outside=place(1000))
        self.assertEqual(self.changes(), {})

    def test_older_watch_in_between_counts_growth_once(self):
        t = self.tool
        first = self.run_day(item("work", 100))
        epoch = first["at_epoch"] + 3600
        t.append_change_log(self.home, dict(at_epoch=epoch, at=t.iso(epoch), free_now=99000 * MB,
                                            items=[dict(path="~/work", delta=290 * MB)]))
        self.run_day(item("work", 390, partial=True), gap="work/unread")
        self.assertEqual(self.changes(), {"~/work": 290})
        self.assertEqual(t._weekly_causes(self.home)[0]["delta"], 290 * MB)

    def test_same_partial_outside_reading_shows_growth_on_the_day(self):
        old = self.line_from_published_scan()
        first = self.run_day(outside=place(800, 2))
        self.assertEqual(first["since_epoch"], old["scanned_at_epoch"])
        self.assertEqual(first["boxes"]["/private/var"], 800 * MB)
        self.assertEqual(self.changes(), {})
        day = self.run_day(outside=place(6800, 2))
        self.assertEqual(day["moves"], {"/private/var": 6000 * MB})
        self.assertEqual(self.changes(), {"/private/var": 6000})

    def line_from_published_scan(self):
        t = self.tool
        self.run_day(outside=place(800, 2), manual=True)
        old = t.latest_scan(self.home)
        old.pop("catalog")
        location, = old["outside"]["locations"]
        location.pop("on_disk")
        location["bytes"] = 30000 * MB
        t.save_scan(self.home, old)
        t.append_change_log(self.home, dict(at=old["scanned_at"], at_epoch=old["scanned_at_epoch"],
                                            free_now=old["disk"]["free"], items=[]))
        return old

    def test_deletion_and_later_creation_belong_to_different_catalogs(self):
        t = self.tool
        first = self.run_day(item("project", 450))
        epoch = first["at_epoch"] + 3600
        t.append_change_log(self.home, dict(at=t.iso(epoch), at_epoch=epoch, free_now=100000 * MB,
                                           items=[dict(path="~/project", delta=-450 * MB)]))
        self.run_day()
        self.run_day(new=True)
        self.run_day(item("project", 250, "added"), new=True)
        self.assertEqual(self.changes(), {"~/project": -450, "catalog:added": 250})

    def test_crash_after_appending_the_line_counts_nothing_twice(self):
        t = self.tool
        first = self.run_day(item("work", 100))
        record = t._read_json(t.ledger_path(self.home))
        self.run_day(item("work", 200))
        t._write_json(t.ledger_path(self.home), record)
        last = self.run_day(item("work", 400))
        self.assertEqual(last["since_epoch"], first["at_epoch"])
        self.assertEqual(self.changes(), {"~/work": 300})

    def test_different_outside_gaps_are_not_a_loss(self):
        self.run_day(outside=place(100, 1))
        self.run_day(outside=place(50, 2))
        self.assertEqual(self.changes(), {})

    def outside_listing(self, size, *failed):
        os.makedirs(os.path.join(self.outside, "Library"), exist_ok=True)

        def walk(root, roots, on_listing, *args, **kwargs):
            rel = ("Library",)
            on_listing(rel, roots[rel], {"x": [[name, "permission"] for name in failed],
                                         "f": [size, 0, 1, size, 0]})
            return None, {}

        with patch.object(self.tool, "walk", walk):
            location, = self.tool.scan_outside(self.outside, self.home, 60, 20)["locations"]
        self.assertEqual(location["not_measured"], 1)
        for name in failed:
            self.assertNotIn(name, json.dumps(location))
        return location

    def test_different_unreadable_entries_in_one_folder_are_not_growth(self):
        self.run_day(outside=self.outside_listing(self.tool.GB, "large.bin"))
        self.run_day(outside=self.outside_listing(10 * self.tool.GB, "small.bin"))
        self.assertEqual(self.changes(), {})

    def test_unreadable_entry_order_does_not_change_the_mark(self):
        first = self.outside_listing(MB, "one.bin", "two.bin")
        second = self.outside_listing(2 * MB, "two.bin", "one.bin")
        self.assertEqual(first["gap_mark"], second["gap_mark"])
        self.run_day(outside=first)
        self.run_day(outside=second)
        self.assertEqual(self.changes(), {"/Library": 1})

    def test_home_name_cannot_overwrite_a_volume(self):
        self.run_day(item("volume:VM", 50), volumes={"VM": 90 * MB})
        self.run_day(item("volume:VM", 80), volumes={"VM": 70 * MB})
        self.assertEqual(self.changes(), {"~/volume:VM": 30, "volume:VM": -20})

    def test_two_watches_start_with_the_same_record(self):
        t = self.tool
        self.run_day(item("work", 100))
        day = self.run_day(item("work", 200))
        later = dict(day, at_epoch=day["at_epoch"] + 1, moves={"~/work": 300 * MB}, items=[])
        t.append_change_log(self.home, later)
        self.assertEqual(self.changes(), {"~/work": 300})

    def test_two_different_blocked_folders_with_the_same_count(self):
        for name, size in (("a", 1000000), ("b", 4000000)):
            self.write("Library/" + name + "/data", size)
        with patch.dict(os.environ, DISK_TOOL_ROOT=self.home):
            for closed in ("a", "b"):
                path = self.home + "/Library/" + closed
                os.chmod(path, 0)
                try:
                    self.run_tool("watch", "--no-notify")
                finally:
                    os.chmod(path, 0o700)
        self.assertNotIn("/Library", self.changes())

    def test_new_item_under_a_previously_visible_parent(self):
        self.run_day(item("work", 100))
        self.run_day(gap="work")
        self.run_day(item("work", 100), item("work/cache", 400, "library-caches"))
        self.assertEqual(self.changes(), {"catalog:library-caches": 400})

    def test_scan_skips_one_comparison_when_patterns_or_privacy_change(self):
        self.run_day(item("work", 100), manual=True)
        for action in ("catalog", "private"):
            if action == "private":
                self.run_tool("private", "add", "stuff")
            changes = self.run_day(item("work", 100), new=True, manual=True)
            self.assertIn("not compared this once", changes["reason"])
            self.assertTrue(self.run_day(item("work", 100), new=True, manual=True)["available"])

    def private_watch(self):
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0")
        self.assertEqual(rc, 0, out)
        return self.tool.read_change_log(self.home)[-1]

    def test_different_closed_private_folders_do_not_mean_a_loss(self):
        self.run_tool("private", "add", "work/client")
        unit = 1024 * 1024
        self.write("work/client/small/data", unit)
        self.write("work/client/large/data", 9 * unit)
        whole = self.private_watch()["boxes"]["private:~/work/client"]
        self.assertNotIn("gap_mark", self.private_row())
        marks = []
        for name in ("small", "large"):
            path = self.home + "/work/client/" + name
            os.chmod(path, 0)
            try:
                line = self.private_watch()
            finally:
                os.chmod(path, 0o700)
            self.assertNotIn("private:~/work/client", line["moves"])
            self.assertEqual(line["boxes"]["private:~/work/client"], whole)
            marks.append(self.private_row()["gap_mark"])
        for name in ("small", "large"):
            os.chmod(self.home + "/work/client/" + name, 0)
        self.private_watch()
        self.assertNotIn(self.private_row()["gap_mark"], marks)

    def private_row(self):
        scan = self.tool.latest_scan(self.home)
        return next(r for r in scan["items"] if r["kind"] == "private")

    def test_same_closed_private_folder_shows_growth_and_shrinkage(self):
        self.run_tool("private", "add", "work")
        os.chmod(self.mkdir("work/closed"), 0)
        self.private_watch()
        file = self.write("work/visible", 65536)
        self.assertEqual(self.private_watch()["moves"].get("private:~/work"), 65536)
        os.unlink(file)
        self.assertEqual(self.private_watch()["moves"].get("private:~/work"), -65536)

    def test_old_empty_row_for_a_top_level_private_folder_is_not_growth(self):
        self.run_tool("private", "add", "work")
        self.run_day(item("work", 0))
        line = self.run_day(item("work", 10000, "private"))
        self.assertEqual(line["moves"], {})
        self.assertEqual(line["boxes"]["private:~/work"], 10000 * MB)

    def test_private_count_without_a_mark_is_not_comparable(self):
        t = self.tool
        self.run_tool("private", "add", "work")
        self.run_day(item("work", 10000, "private"))
        self.run_day(dict(item("work", 9000, "private", partial=True), not_measured=1))
        ledger = t.load_ledger(self.home)
        self.assertEqual(ledger["rows"]["work"]["read"], [])
        # Earlier versions saved just the count. Accept it without matching it.
        ledger["rows"]["work"]["read"] = [[[1], 9000 * MB]]
        t._write_json(t.ledger_path(self.home), ledger)
        line = self.run_day(dict(item("work", 1000, "private", partial=True), not_measured=1, gap_mark=7))
        self.assertFalse(line["baseline"])
        self.assertEqual(line["moves"], {})
        self.assertEqual(line["boxes"]["private:~/work"], 10000 * MB)

    def test_renaming_closed_private_folders_keeps_the_mark_and_saves_no_names(self):
        t = self.tool
        self.run_tool("private", "add", "work")
        one = self.mkdir("work/hidden-one")
        os.chmod(one, 0)
        os.chmod(self.mkdir("work/hidden-two"), 0)
        self.private_watch()
        mark = self.private_row()["gap_mark"]
        os.rename(one, self.home + "/work/hidden-three")
        self.private_watch()
        self.assertEqual(self.private_row()["gap_mark"], mark)
        self.assertEqual(t.load_ledger(self.home)["rows"]["work"]["read"][0][0], [2, mark])
        for name in os.listdir(t.state_dir(self.home)):
            with open(os.path.join(t.state_dir(self.home), name)) as f:
                self.assertNotIn("hidden-", f.read(), name)

    def private_readings(self, *messages):
        def walk(root, roots, on_listing, *args, **kwargs):
            owner = on_listing((), None, {"e": [["work", 1, 0, 0, None, [], 0, 0]]})["work"]
            for message in messages:
                on_listing(("work",), owner, {"p": message})
            return None, {}

        with patch.object(self.tool, "walk", walk):
            return self.tool.scan_home(self.home, 60, private=["work"])

    def test_different_unreadable_entries_in_one_private_folder_are_not_a_loss(self):
        t = self.tool
        self.run_tool("private", "add", "work")
        self.run_day(item("work", 10000, "private"))
        for failed in ("small", "large"):
            entries = [(name, "permission" if name == failed else None, 0, size, 0, 0, 1, 0, 0, 1, 0, 0)
                       for name, size in (("small", t.GB), ("large", 9 * t.GB))]
            with patch.object(t, "_entries", return_value=entries):
                message = t._private_total(self.home, 0, None, None)
            row, = self.private_readings(message)["items"]
            line = self.run_day(row)
            self.assertEqual(line["moves"], {})
            self.assertEqual(line["boxes"]["private:~/work"], 10 * t.GB)
            self.assertEqual(row["not_measured"], 1)
        self.assertNotIn("gap_mark", row)

    def test_a_vanished_private_entry_does_not_make_the_reading_partial(self):
        gone = ("vanished", "gone", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        with patch.object(self.tool, "_entries", return_value=[gone]):
            self.assertEqual(self.tool._private_total(self.home, 0, None, None), (0, 0, 0, 0))

    def test_missing_private_mark_stays_missing_in_either_order(self):
        marks = ([10, 1, 8, None], [20, 2, 18, 23])
        for messages in (marks, marks[::-1]):
            row, = self.private_readings(*messages)["items"]
            self.assertNotIn("gap_mark", row)
            self.assertEqual(row["not_measured"], 3)

    def test_private_readings_for_one_item_combine_counts_and_marks(self):
        scan = self.private_readings([10, 1, 8, 17], [20, 2, 18, 23])
        row = next(r for r in scan["items"] if r["kind"] == "private")
        self.assertEqual((row["on_disk"], row["not_measured"], row["gap_mark"]), (26, 3, 17 ^ 23))
        row["gap_mark"] = True
        with self.assertRaises(ValueError):
            self.tool._check_record("latest.json", scan)

    def test_private_parent_hides_the_names_of_blocked_folders(self):
        t = self.tool
        self.run_tool("private", "add", "work/client")
        self.write("work/client/open")
        closed = self.mkdir("work/client/closed")
        os.chmod(closed, 0)
        self.run_tool("watch", "--no-notify")
        scan = t.latest_scan(self.home)
        row = next(r for r in scan["items"] if r["kind"] == "private")
        self.assertEqual(row["not_measured"], 1)
        self.assertNotIn("closed", json.dumps(t._read_json(t.ledger_path(self.home))))
        self.run_tool("scan")
        self.run_tool("private", "add", "work")
        for data in (t.latest_scan(self.home), t.previous_scan(self.home),
                     t._read_json(t.ledger_path(self.home)), self.run_tool("scan", "--json")[1]):
            self.assertNotIn("work/client", json.dumps(data))

    def test_mixed_histories_match_the_bytes_written(self):
        # The library and private folder never grow, only their boundaries move.
        # The other three balances change while readings can be missing.
        t = self.tool
        for seed in (1, 9, 31, 82):
            rng = random.Random(seed)
            start = len(t.read_change_log(self.home) or [])
            work = outside = swap = 1000
            for day in range(20):
                edge = day in (0, 19)
                new, private = day >= 10, 5 <= day < 15
                if day in (5, 15):
                    self.run_tool("private", "add" if private else "remove", "stuff")
                if day:
                    work, outside, swap = [rng.randrange(700, 1400) for _ in range(3)]
                mode = "full" if edge or day == 10 else rng.choice(("full", "cut", "gap", "error"))
                rows = [item("stuff", 460, "private" if private else "unknown"),
                        item("Library", 50 if new else 620)]
                if new:
                    rows.append(item("Library/Big", 570, "added"))
                if mode != "gap":
                    rows.append(item("work", 0 if mode == "cut" else work, partial=mode != "full"))
                if not edge and rng.randrange(3) == 0:
                    self.run_day(item("work", work), manual=True)
                if not edge and rng.randrange(4) == 0:
                    epoch = 1767268800 + self.day * 86400 + 1
                    t.append_change_log(self.home, dict(at=t.iso(epoch), at_epoch=epoch,
                        free_now=100000 * MB, items=[dict(path="~/work", delta=900 * MB)]))
                partial = not edge and rng.choice((True, False))
                self.run_day(*rows, new=new, gap="work" if mode == "gap" else None,
                             cut="work" if mode == "cut" else None, error=[str(day)] if mode == "error" else [],
                             outside=place(outside - 500, 2) if partial else place(outside),
                             volumes={"VM": swap * MB} if edge or rng.randrange(3) else {},
                             free=103000 - work - outside - swap)
            entries = t.read_change_log(self.home)[start:]
            rows = t._movements(entries, [])
            expected = {"~/work": work - 1000, "/private/var": outside - 1000,
                        "volume:VM": swap - 1000}
            self.assertEqual({r["box"]: r["delta"] for r in rows},
                             {k: v * MB for k, v in expected.items() if v}, seed)
