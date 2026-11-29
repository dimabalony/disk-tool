"""Folders a scan could not read (macOS privacy protection, as under cron without Full Disk
Access) are never compared as shrunk or gone, never forgotten, and never cleaned."""

import json
import os

from helpers import HomeTestCase

KB = 1024
GB = 1000 * 1000 * 1000


def item(rel, kind, size, partial=False):
    return {"rel": rel, "kind": kind, "description": "", "bytes": size, "partial": partial}


class FakeScans(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.CHANGE_MIN_BYTES = 100 * KB

    def fake(self, items, not_measured=()):
        kinds = {k: 0 for k in self.tool.KINDS}
        for r in items:
            kinds[r["kind"]] += r["bytes"]
        return {"scanned_at": "2026-01-01T00:00:00Z", "scanned_at_epoch": 0,
                "timed_out": False, "complete": True, "disk": {"free": 0}, "kinds": kinds,
                "items": list(items), "not_measured": list(not_measured), "not_reached": []}


class CompareTest(FakeScans):
    def test_a_partly_blocked_item_is_not_shrunk(self):
        # The real case: cron could not open the Photos library inside ~/Pictures, so
        # Pictures came out as 0 B (partial) against 42 GB the day before.
        prev = self.fake([item("Pictures", "user", 42 * GB)])
        cur = self.fake([item("Pictures", "user", 0, partial=True)],
                        [{"rel": "Pictures/Photos Library.photoslibrary", "reason": "privacy",
                          "part_of": "Pictures"}])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual(ch["shrunk"], [])
        [row] = ch["not_readable"]
        self.assertEqual((row["rel"], row["this_time"], row["before"]),
                         ("Pictures", "partly measured", 42 * GB))
        self.assertEqual(ch["not_readable_total"],
                         {"count": 1, "bytes_before": 42 * GB, "bytes_now": 0})
        self.assertEqual(ch["kinds"]["user"], 0)  # not a -42 GB change of "user"
        text = "\n".join(self.tool.render_changes(ch))
        self.assertIn("Not readable this time: 1 folder (42.0 GB at the last scan); sizes "
                      "there are not compared:", text)
        self.assertIn("~/Pictures  (user; size last time; this time only partly read, "
                      "at least 0 B)", text)
        self.assertNotIn("shrank", text)

    def test_a_blocked_item_and_items_inside_a_blocked_folder_are_not_gone(self):
        prev = self.fake([item("Desktop", "user", 5 * GB),
                          item("Documents/app/node_modules", "dev", 2 * GB),
                          item("Documents", "user", 1 * GB),
                          item("Library/Containers/com.example.chat", "apps", 1 * GB),
                          item("Movies/old.mov", "user", 1 * GB)])
        cur = self.fake([item("Library/Containers/com.example.chat", "apps", 37 * KB,
                              partial=True)],
                        [{"rel": "Desktop", "reason": "privacy", "id": "desktop"},
                         {"rel": "Documents", "reason": "privacy", "id": "documents"},
                         {"rel": "Library/Containers/com.example.chat/Data",
                          "reason": "privacy", "part_of": "Library/Containers/com.example.chat"}])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["shrunk"]], ["Movies/old.mov"])  # really gone
        self.assertTrue(ch["shrunk"][0]["gone"])
        unread = {r["rel"]: r["this_time"] for r in ch["not_readable"]}
        self.assertEqual(unread, {"Desktop": "not measured", "Documents": "not measured",
                                  "Documents/app/node_modules": "not measured",
                                  "Library/Containers/com.example.chat": "partly measured"})
        self.assertEqual(ch["not_readable_total"]["count"], 4)
        self.assertEqual(ch["kinds"]["user"], -1 * GB)  # only the real removal

    def test_growth_in_a_partly_read_item_is_still_growth(self):
        prev = self.fake([item("Pictures", "user", 1 * GB)])
        cur = self.fake([item("Pictures", "user", 3 * GB, partial=True)],
                        [{"rel": "Pictures/Locked", "reason": "privacy", "part_of": "Pictures"}])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["grown"]], ["Pictures"])  # at least +2 GB
        self.assertEqual(ch["not_readable"], [])

    def test_the_same_blocked_folder_in_both_scans_still_compares(self):
        gap = [{"rel": "Library/Mail", "reason": "privacy", "part_of": "Library"}]
        prev = self.fake([item("Library", "unknown", 3 * GB, partial=True)], gap)
        cur = self.fake([item("Library", "unknown", 1 * GB, partial=True)], gap)
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["shrunk"]], ["Library"])
        self.assertEqual(ch["not_readable"], [])
        cur = self.fake([item("Library", "unknown", 5 * GB, partial=True)], gap)
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["grown"]], ["Library"])
        self.assertEqual(ch["newly_measured"], [])

    def test_a_blocked_folder_of_another_item_does_not_hide_the_one_around_it(self):
        prev = self.fake([item("Library", "unknown", 3 * GB),
                          item("Library/Containers/com.example.chat", "apps", 1 * GB)])
        cur = self.fake([item("Library", "unknown", 1 * GB),
                         item("Library/Containers/com.example.chat", "apps", 0, partial=True)],
                        [{"rel": "Library/Containers/com.example.chat/Data",
                          "reason": "privacy", "part_of": "Library/Containers/com.example.chat"}])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["shrunk"]], ["Library"])
        self.assertEqual([r["rel"] for r in ch["not_readable"]],
                         ["Library/Containers/com.example.chat"])

    def test_read_again_after_a_blocked_scan_is_measured_now_not_growth(self):
        prev = self.fake([item("Pictures", "user", 0, partial=True)],
                         [{"rel": "Pictures/Photos Library.photoslibrary", "reason": "privacy",
                           "part_of": "Pictures"}])
        cur = self.fake([item("Pictures", "user", 42 * GB)])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual(ch["grown"], [])
        self.assertEqual([r["rel"] for r in ch["newly_measured"]], ["Pictures"])
        self.assertEqual(ch["not_readable"], [])

    def test_clean_knows_which_folders_a_scan_could_not_read(self):
        scan = self.fake([], [{"rel": "Library/Containers", "reason": "skipped-after-stalls",
                               "count": 1, "names": ["com.example.skipped"]},
                              {"rel": "Documents", "reason": "privacy", "id": "documents"},
                              {"rel": "Volumes/USB", "reason": "other-disk"}])
        gap = self.tool.scan_gap
        self.assertIsNone(gap(scan, "Library/Containers/com.example.read"))  # read: fine
        self.assertIn("could not read it (macOS did not answer next to it)",
                      gap(scan, "Library/Containers/com.example.skipped"))
        self.assertIn("could not read ~/Library/Containers/com.example.skipped",
                      gap(scan, "Library/Containers"))  # holds one it could not read
        self.assertIn("could not read ~/Documents (macOS privacy protection)",
                      gap(scan, "Documents/app/node_modules"))
        self.assertIsNone(gap(scan, "Volumes"))  # another disk: clean checks mounts itself

    def test_a_skipped_row_at_the_top_of_home_names_top_level_folders(self):
        prev = self.fake([], [{"rel": "", "reason": "skipped-stall-budget", "count": 1,
                               "names": ["Pictures"]}])
        self.assertEqual(self.tool._gaps(prev), [("Pictures", False)])  # not "/Pictures"
        cur = self.fake([item("Pictures", "user", 42 * GB),
                         item("Downloads", "user", 1 * GB)])
        ch = self.tool.diff_scans(prev, cur)
        self.assertEqual([r["rel"] for r in ch["newly_measured"]], ["Pictures"])
        self.assertEqual([r["rel"] for r in ch["new"]], ["Downloads"])
        self.assertIn("could not read it", self.tool.scan_gap(prev, "Pictures"))
        self.assertIsNone(self.tool.scan_gap(prev, "Downloads"))

    def test_kotlin_versions_stay_while_a_folder_was_not_readable(self):
        scan = self.fake([], [{"rel": "Documents", "reason": "privacy", "id": "documents"}])
        scan["kotlin_pins"], scan["kotlin_catalogs"] = [], []
        test = self.tool.pin_check(scan)
        why = test("konan", ("kotlin-native-prebuilt-macos-aarch64-2.0.0",))
        self.assertIn("could not read ~/Documents", why)
        # Library is never looked in for catalogs: a closed folder there changes nothing
        scan["not_measured"] = [{"rel": "Library/Mail", "reason": "privacy"}]
        self.assertIsNone(self.tool.pin_check(scan)(
            "konan", ("kotlin-native-prebuilt-macos-aarch64-2.0.0",)))


class BlockedHomeTest(HomeTestCase):
    """End to end in a temporary home: chmod 000 stands in for macOS privacy protection."""

    def setUp(self):
        super().setUp()
        self.tool.CHANGE_MIN_BYTES = 100 * KB
        self.tool.LIST_MIN_BYTES = 0
        self.tool.notify = lambda title, message: True
        self.locked = []
        self.addCleanup(self.unlock)

    def lock(self, rel):
        path = os.path.join(self.home, rel)
        os.chmod(path, 0)
        self.locked.append(path)

    def unlock(self):
        for path in self.locked:
            os.chmod(path, 0o700)
        self.locked = []

    def scan_json(self):
        rc, out = self.run_tool("scan", "--json")
        self.assertEqual(rc, 0, out)
        return json.loads(out)

    def test_a_blocked_library_inside_pictures_is_recorded_and_not_compared(self):
        self.write("Pictures/Photos Library.photoslibrary/originals/a.heic", 400 * KB)
        self.write("Desktop/notes.txt", 300 * KB)
        self.scan_json()
        self.lock("Pictures/Photos Library.photoslibrary")
        self.lock("Desktop")
        data = self.scan_json()
        rows = {r["rel"]: r for r in data["not_measured"]}
        self.assertEqual(rows["Pictures/Photos Library.photoslibrary"]["part_of"], "Pictures")
        self.assertNotIn("part_of", rows["Desktop"])  # the item itself
        pictures = next(r for r in data["kinds"]["user"]["items"] if r["rel"] == "Pictures")
        self.assertTrue(pictures["partial"])
        ch = data["changes"]
        self.assertEqual(ch["shrunk"], [])
        self.assertEqual({r["rel"]: r["this_time"] for r in ch["not_readable"]},
                         {"Pictures": "partly measured", "Desktop": "not measured"})
        rc, out = self.run_tool("scan")
        self.assertIn("(so ~/Pictures is only partly measured)", out)

    def test_first_seen_keeps_what_this_scan_could_not_read(self):
        self.write("Desktop/notes.txt", 300 * KB)
        self.run_tool("scan", "--json")
        path = os.path.join(self.home, ".local/state/disk-tool/first-seen.json")
        with open(path) as f:
            first = json.load(f)["items"]["Desktop"]
        self.lock("Desktop")
        self.tool.FIRST_SEEN_FORGET = 0  # anything not seen this scan would be forgotten
        self.shift_clock(1)
        self.run_tool("scan", "--json")
        with open(path) as f:
            items = json.load(f)["items"]
        self.assertEqual(items["Desktop"]["first_seen_epoch"], first["first_seen_epoch"])
        self.assertEqual(items["Desktop"]["full_bytes"], first["full_bytes"])
        self.unlock()
        self.shift_clock(1)
        self.run_tool("scan", "--json")
        with open(path) as f:
            items = json.load(f)["items"]
        self.assertEqual(items["Desktop"]["first_seen_epoch"], first["first_seen_epoch"])

    def test_undecided_says_what_the_last_scan_could_not_read(self):
        self.write("stuff/blob.bin", 500 * KB)  # unknown: ask
        self.write("stuff/inner/more.bin", 300 * KB)
        self.run_tool("scan", "--json")
        self.lock("stuff")
        self.run_tool("scan", "--json")
        self.run_tool("scan", "--json")  # two blocked scans in a row: still said
        rc, out = self.run_tool("undecided", "--json")
        data = json.loads(out)
        self.assertNotIn("~/stuff", [r["path"] for r in data["items"]])
        self.assertEqual(data["not_readable"]["count"], 1)
        self.assertGreaterEqual(data["not_readable"]["bytes"], 800 * KB)
        rc, out = self.run_tool("undecided")
        self.assertEqual(rc, 0, out)
        self.assertIn("The last scan could not read 1 folder that an earlier scan measured",
                      out)
        self.unlock()
        self.run_tool("scan", "--json")
        rc, out = self.run_tool("undecided", "--json")
        self.assertEqual(json.loads(out)["not_readable"]["count"], 0)

    def test_upgrade_after_a_full_and_a_blocked_scan_of_the_older_version(self):
        # The real case on macB: previous.json is a full scan by the older version,
        # latest.json the blocked cron scan, and first-seen.json has no full sizes yet.
        self.write("Pictures/Photos Library.photoslibrary/originals/a.heic", 400 * KB)
        self.write("Desktop/notes.txt", 300 * KB)
        self.run_tool("scan", "--json")
        self.lock("Pictures/Photos Library.photoslibrary")
        self.lock("Desktop")
        self.shift_clock(1)
        self.run_tool("scan", "--json")
        state = os.path.join(self.home, ".local/state/disk-tool")
        with open(os.path.join(state, "first-seen.json")) as f:
            seen = json.load(f)
        for e in seen["items"].values():  # as the older version wrote it
            e.pop("full_epoch", None)
            e.pop("full_bytes", None)
        with open(os.path.join(state, "first-seen.json"), "w") as f:
            json.dump(seen, f)
        with open(os.path.join(state, "latest.json")) as f:
            latest = json.load(f)
        for r in latest["not_measured"]:
            r.pop("part_of", None)
        with open(os.path.join(state, "latest.json"), "w") as f:
            json.dump(latest, f)
        rc, out = self.run_tool("undecided", "--json")
        data = json.loads(out)
        self.assertEqual(data["not_readable"]["count"], 2, data["not_readable"])
        self.assertGreaterEqual(data["not_readable"]["bytes"], 700 * KB)
        rc, out = self.run_tool("undecided")
        self.assertIn("could not read 2 folders that an earlier scan measured", out)
        # the next scheduled run, still blocked
        self.shift_clock(1)
        rc, out = self.run_tool("watch", "--time-limit", "60", "--no-notify")
        self.assertIn("Not readable this time: 2 folders an earlier scan measured", out)
        self.assertNotIn("shrank", out)
        with open(os.path.join(state, "changes.jsonl")) as f:
            entry = json.loads(f.readlines()[-1])
        self.assertEqual(entry["items"], [])  # nothing shrunk or gone
        self.assertEqual(entry["not_readable_since_earlier"]["count"], 2)
        with open(os.path.join(state, "first-seen.json")) as f:
            items = json.load(f)["items"]
        self.assertGreaterEqual(items["Pictures"]["full_bytes"], 400 * KB)  # seeded
        rc, out = self.run_tool("undecided", "--json")
        self.assertEqual(json.loads(out)["not_readable"]["count"], 2)

    def test_nothing_undecided_is_not_an_all_clear_while_folders_were_closed(self):
        self.write("Downloads/a.dmg", 300 * KB)  # user: keep, never undecided
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "unknown", "keep")
        self.run_tool("policy", "set", "dev", "keep")
        self.run_tool("policy", "set", "apps", "keep")
        self.run_tool("policy", "set", "cache", "keep")
        self.run_tool("policy", "set", "temp", "keep")
        self.run_tool("scan", "--json")
        self.lock("Downloads")
        self.run_tool("scan", "--json")
        rc, out = self.run_tool("undecided")
        self.assertIn("Nothing undecided in the last scan", out)
        self.assertIn("could not read 1 folder that an earlier scan measured", out)


class WatchBlockedTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.CHANGE_MIN_BYTES = 100 * KB
        self.tool.LIST_MIN_BYTES = 0
        self.tool.notify = lambda title, message: True
        real = self.tool.disk_numbers

        def disk_numbers(*a, **k):
            d = real(*a, **k)
            d["free"] = 100 * GB
            return d
        self.tool.disk_numbers = disk_numbers
        # chmod 000 gives "permission"; cron without Full Disk Access gives "privacy"
        scan_home = self.tool.scan_home

        def as_privacy(*a, **k):
            result = scan_home(*a, **k)
            for r in result["not_measured"]:
                if r["reason"] == "permission":
                    r["reason"] = "privacy"
            return result
        self.tool.scan_home = as_privacy
        self.locked = []
        self.addCleanup(self.unlock)

    def lock(self, rel):
        path = os.path.join(self.home, rel)
        os.chmod(path, 0)
        self.locked.append(path)

    def unlock(self):
        for path in self.locked:
            os.chmod(path, 0o700)
        self.locked = []

    def log(self):
        with open(os.path.join(self.home, ".local/state/disk-tool/changes.jsonl")) as f:
            return [json.loads(line) for line in f]

    def test_watch_logs_unreadable_folders_apart_and_hints_at_full_disk_access(self):
        names = ["Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music"]
        for name in names:
            self.write(f"{name}/x.bin", 200 * KB)
        rc, out = self.run_tool("watch", "--time-limit", "60")
        self.assertEqual(rc, 0, out)
        for name in names:
            self.lock(name)
        rc, out = self.run_tool("watch", "--time-limit", "60")
        self.assertEqual(rc, 0, out)
        self.assertIn("0 changes logged. No alert.", out)
        self.assertIn("Not readable this time: 6 folders", out)
        self.assertIn("needs Full Disk Access in System Settings > Privacy & Security, or "
                      "the scheduled results cover less than a terminal scan.", out)
        entry = self.log()[-1]
        self.assertEqual(entry["items"], [])  # nothing "gone" or "shrank"
        self.assertEqual(entry["not_readable"]["count"], 6)
        self.assertEqual(entry["privacy_blocked"], 6)
        self.assertTrue(entry["fda_hint"])
        self.assertEqual(sorted(r["path"] for r in entry["not_readable_items"]),
                         sorted("~/" + n for n in names))
        rc, out = self.run_tool("watch", "--log")
        self.assertIn("not readable this time: 6 folders", out)
        self.assertNotIn("gone", out)
        # the same blocks again: no new hint, but still not an all-clear
        rc, out = self.run_tool("watch", "--time-limit", "60")
        self.assertNotIn("Full Disk Access", out)
        self.assertIn("Not readable this time: 6 folders an earlier scan measured", out)
        self.assertFalse(self.log()[-1]["fda_hint"])
        self.assertEqual(self.log()[-1]["not_readable"]["count"], 0)  # vs the last run
        self.assertEqual(self.log()[-1]["not_readable_since_earlier"]["count"], 6)
        # read again: measured now, not growth
        self.unlock()
        rc, out = self.run_tool("watch", "--time-limit", "60")
        entry = self.log()[-1]
        self.assertEqual(entry["items"], [])
        self.assertEqual(entry["newly_measured"], 6)


class CleanBlockedTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(40)  # everything written now looks 40 days old
        self.locked = []
        self.addCleanup(self.unlock)

    def lock(self, rel):
        path = os.path.join(self.home, rel)
        os.chmod(path, 0)
        self.locked.append(path)

    def unlock(self):
        for path in self.locked:
            os.chmod(path, 0o700)
        self.locked = []

    def exists(self, rel):
        return os.path.lexists(os.path.join(self.home, rel))

    def test_an_item_the_scan_read_only_partly_is_left_alone_even_if_readable_now(self):
        self.write("Library/Caches/com.example.half/blob", 300 * KB)
        self.write("Library/Caches/com.example.half/locked/inner", 300 * KB)
        self.write("Library/Caches/com.example.old/blob", 300 * KB)
        self.run_tool("policy", "init")
        self.lock("Library/Caches/com.example.half/locked")
        self.run_tool("scan")
        self.unlock()  # readable again by the time clean runs: the scan is still stale
        rc, out = self.run_tool("clean", "--json")
        data = json.loads(out)
        self.assertEqual([r["rel"] for r in data["remove"]], ["Library/Caches/com.example.old"])
        left = {r["rel"]: r["reason"] for r in data["left_alone"]}
        self.assertIn("the last scan could not read ~/Library/Caches/com.example.half/locked",
                      left["Library/Caches/com.example.half"])
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Library/Caches/com.example.half/locked/inner"))
        self.assertFalse(self.exists("Library/Caches/com.example.old"))

    def test_an_item_the_scan_could_not_read_is_left_alone_with_a_reason(self):
        self.write("Library/Caches/com.example.closed/blob", 300 * KB)
        self.run_tool("policy", "init")
        self.lock("Library/Caches/com.example.closed")
        self.run_tool("scan")
        self.unlock()
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertIn("~/Library/Caches/com.example.closed: the last scan could not read it "
                      "(no permission to read it)", out)
        self.assertIn("Nothing to remove.", out)
        rc, out = self.run_tool("clean", "--path", "~/Library/Caches/com.example.closed")
        self.assertEqual(rc, 0, out)  # not "is not an item from the last scan"
        self.assertIn("the last scan could not read it", out)
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Library/Caches/com.example.closed/blob"))
