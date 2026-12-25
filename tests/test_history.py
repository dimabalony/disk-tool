"""The record of every change: one line per watch, and what `history` reads from it."""

import errno
import json
import os
import shutil
import unittest
from unittest.mock import patch

from helpers import ROOT, TOOL, HomeTestCase, load_tool

SAVED = os.path.join(ROOT, "tests", "saved-by-0.1.0")
DAY = 86400
MB = 10 ** 6
CACHE = "Library/Caches/example"
BUILD = "work/app/build"


class Record(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.day = 0

    def later(self, days):
        self.day += days
        self.shift_clock(days)

    def put(self, rel, size):
        """Write a file now, as the clock of the tool has it."""
        path = self.write(rel, size)
        self.touch_future(os.path.dirname(rel), self.day)
        return path

    def watch(self):
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.assertEqual(rc, 0, out)
        return out

    def lines(self):
        with open(self.tool.history_path(self.home), "rb") as f:
            return [json.loads(line) for line in f.read().splitlines()]

    def last(self):
        return {r["path"][2:]: r for r in self.lines()[-1]["items"]}

    def history(self, *argv):
        rc, out = self.run_tool("history", "--json", *argv)
        self.assertEqual(rc, 0, out)
        return json.loads(out)["entries"]


class Changes(Record):
    def test_the_first_line_holds_everything_and_a_quiet_day_nothing(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.put("notes/big", 3 * MB)
        self.put("few/bytes", 1000)
        self.watch()
        first, = self.lines()
        self.assertTrue(first["all"])
        rows = {r["path"]: r for r in first["items"]}
        self.assertEqual(set(rows), {"~/" + CACHE, "~/notes"})
        row = rows["~/" + CACHE]
        self.assertEqual((row["id"], row["kind"], row["what"]), ("library-caches", "cache", "first"))
        self.assertGreaterEqual(row["size"], 2 * MB)
        self.assertTrue(row["last_changed"])
        self.assertIn("last_used", row)
        self.later(1)
        self.watch()
        self.assertEqual(self.lines()[1]["items"], [])

    def test_new_bigger_smaller_gone(self):
        self.put("notes/big", 3 * MB)
        self.watch()
        self.later(1)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual({p: r["what"] for p, r in self.last().items()}, {CACHE: "new"})
        self.assertEqual(self.last()[CACHE]["change"], self.last()[CACHE]["size"])
        self.later(1)
        self.put(CACHE + "/more", 2 * MB)
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "grown")
        self.assertAlmostEqual(self.last()[CACHE]["change"], 2 * MB, delta=20000)
        self.later(1)
        os.unlink(os.path.join(self.home, CACHE, "more"))
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "shrunk")
        self.assertAlmostEqual(self.last()[CACHE]["change"], -2 * MB, delta=20000)
        self.later(1)
        shutil.rmtree(os.path.join(self.home, CACHE))
        self.watch()
        row = self.last()[CACHE]
        self.assertEqual((row["what"], row["size"]), ("gone", 0))
        self.assertLess(row["change"], -MB)
        self.assertEqual([e["what"] for e in self.history("~/" + CACHE)],
                         [["new"], ["changed"], ["changed"], ["gone"]])
        self.later(1)
        self.watch()
        self.assertEqual(self.last(), {})

    def test_only_changed_and_only_read(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.later(3)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "changed")
        self.later(3)
        self.read_on(CACHE + "/blob", 5)
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "used")
        self.assertNotIn("change", self.last()[CACHE])
        self.assertEqual([e["what"] for e in self.history(CACHE)],
                         [["first measured"], ["changed"], ["used"]])

    def test_what_falls_below_the_smallest_size_is_named_once_more(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.put(CACHE + "/blob", 1000)
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "shrunk")
        self.put(CACHE + "/blob", 2000)
        self.watch()
        self.assertEqual(self.last(), {})

    def test_not_readable_is_neither_gone_nor_changed(self):
        self.put("work/deep/closed/blob", 2 * MB)
        self.put("work/deep/blob", 2 * MB)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        before = {r["path"][2:]: r["size"] for r in self.lines()[0]["items"]}
        closed = [os.path.join(self.home, p) for p in ("work/deep/closed", "Library/Caches")]
        for path in closed:
            os.chmod(path, 0)
        self.later(1)
        self.watch()
        for path in closed:
            os.chmod(path, 0o700)
        self.later(1)
        self.watch()
        for line in self.lines()[1:]:
            # closing and opening a folder may count as a change of it, never as one of its size
            self.assertEqual([r for r in line["items"]
                              if r["what"] != "changed" or r["size"] != before[r["path"][2:]]], [])

    def test_a_scan_by_hand_adds_nothing_and_loses_nothing(self):
        self.put("notes/big", 3 * MB)
        self.watch()
        self.later(1)
        self.put(CACHE + "/blob", 2 * MB)
        self.run_tool("scan")
        self.assertEqual(len(self.lines()), 1)
        self.watch()
        self.assertEqual({p: r["what"] for p, r in self.last().items()}, {CACHE: "new"})

    def earlier_tool(self, old, new):
        """The tool with another catalog."""
        with open(TOOL) as f:
            text = f.read()
        self.assertEqual(text.count(old), 1)
        path = os.path.join(self.tmp.name, "earlier")
        with open(path, "w") as f:
            f.write(text.replace(old, new))
        with patch("helpers.TOOL", path):
            tool = load_tool()
        tool._volume_used = self.tool._volume_used
        return tool

    def test_a_catalog_row_with_a_new_name_is_no_change(self):
        now = self.tool
        self.tool = self.earlier_tool('E("maven-repo"', 'E("maven-old"')
        self.put(".m2/repository/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.last()[".m2/repository"]["id"], "maven-old")
        self.tool = now
        self.later(1)
        self.watch()
        self.assertEqual(self.last(), {})
        self.assertEqual(len(self.history("maven-repo")), 1)

    def test_a_catalog_row_of_its_own_is_nothing_new(self):
        now = self.tool
        self.tool = self.earlier_tool('".m2/repository"', '".m2/not-yet"')
        self.put(".m2/repository/blob", 2 * MB)
        self.put(".m2/rest", 3 * MB)
        self.watch()
        self.assertEqual(set(self.last()), {".m2"})
        self.tool = now
        self.later(1)
        self.watch()
        self.assertEqual({p: r["what"] for p, r in self.last().items()},
                         {".m2": "first", ".m2/repository": "first"})
        self.assertEqual([e["what"] for e in self.history("~/.m2")],
                         [["first measured"], ["measured anew"]])

    def test_a_catalog_row_that_is_no_more_is_not_gone(self):
        now = self.tool
        self.put(".m2/repository/blob", 2 * MB)
        self.put(".m2/rest", 3 * MB)
        self.watch()
        self.tool = self.earlier_tool('".m2/repository"', '".m2/not-yet"')
        self.later(1)
        self.watch()
        self.assertEqual({p: r["what"] for p, r in self.last().items()},
                         {".m2": "first", ".m2/repository": "merged"})
        self.tool = now


class Private(Record):
    def test_only_path_and_total_of_a_private_folder(self):
        self.run_tool("private", "add", "work/client")
        self.put("work/client/secret/node_modules/blob", 2 * MB)
        self.watch()
        self.later(1)
        self.put("work/client/secret/other/blob", 2 * MB)
        self.watch()
        with open(self.tool.history_path(self.home)) as f:
            self.assertNotIn("secret", f.read())
        row = self.last()["work/client"]
        self.assertEqual(set(row), {"path", "id", "kind", "size", "change", "what"})
        self.assertEqual(row["kind"], "private")

    def test_private_add_cleans_the_record(self):
        self.put("work/client/app/build.gradle", 10)
        self.put("work/client/app/build/blob", 2 * MB)
        self.put(BUILD + "/blob", 2 * MB)
        self.put("work/app/build.gradle", 10)
        self.watch()
        self.assertIn("work/client/app/build", self.last())
        path = self.tool.history_path(self.home)
        with open(path, "ab") as f:
            f.write(b'{"at_epoch": 1, "items": [{"path": "~/work/client/app/bu')
        rc, out = self.run_tool("private", "add", "work/client")
        self.assertEqual(rc, 0, out)
        with open(path) as f:
            text = f.read()
        self.assertNotIn("client/app", text)
        self.assertIn(BUILD, text)
        self.assertEqual(self.run_tool("history", "~/work/client/app/build")[0], 2)

    def test_private_add_cleans_what_was_cleaned_and_came_back(self):
        rows = [{"path": f"~/{rel}/build", "id": "gradle-build", "removed": 1.0, "size": 5, "days": 2}
                for rel in ("work/client/app", "work/other")]
        self.tool._append_line(self.tool.history_path(self.home), {
            "at_epoch": 5.0, "items": [], "all": True, "cleaned": rows, "back": rows})
        self.run_tool("private", "add", "work/client")
        line, = self.lines()
        self.assertEqual([r["path"] for key in ("cleaned", "back") for r in line[key]],
                         ["~/work/other/build"] * 2)


    def as_an_older_version(self, folder):
        """What `private add` of a version without this record left: only the list is new."""
        path = self.tool.private_path(self.home)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"folders": [folder]}, f)

    def test_a_private_folder_loses_its_names_in_every_older_line(self):
        self.put("work/client/build.gradle", 10)
        self.put("work/client/build/blob", 2 * MB)
        self.put(BUILD + "/blob", 2 * MB)

        def named():
            with open(self.tool.history_path(self.home)) as f:
                return "client/build" in f.read()

        self.watch()
        self.assertTrue(named())
        self.as_an_older_version("work/client")
        self.later(1)
        self.watch()
        self.assertFalse(named())
        self.assertEqual(self.run_tool("private", "remove", "work/client")[0], 0)
        self.assertFalse(named())
        self.assertEqual(self.run_tool("history", "~/work/client/build")[0], 1)
        self.later(1)
        self.watch()  # not private any more: named again from here on
        self.assertEqual([e["what"] for e in self.history("work/client/build")], [["first measured"]])
        # and when no watch ran in between
        self.as_an_older_version("work/client")
        self.run_tool("private", "remove", "work/client")
        self.assertFalse(named())

    def test_places_that_could_not_be_read_lose_their_names_too(self):
        self.put("work/client/closed/blob", 2 * MB)
        closed = os.path.join(self.home, "work/client/closed")
        os.chmod(closed, 0)
        self.watch()
        self.assertEqual(self.lines()[0]["unread"], ["~/work/client/closed"])
        self.run_tool("private", "add", "work/client")
        self.assertEqual(self.lines()[0]["unread"], [])


class Mixed(Record):
    """Runs of an older version in between, and a clock that jumps."""

    def why(self, *argv):
        rc, out = self.run_tool("why", "--json", *argv)
        self.assertEqual(rc, 0, out)
        report = json.loads(out)
        return {i["path"]: round(i["delta"] / MB) for key in ("took", "gave_back", "balanced")
                for r in report[key] for i in r["items"]}, report

    def older_watch(self):
        """One that writes the watch log and no record."""
        with patch.object(self.tool, "save_history", side_effect=OSError("an older version")):
            self.watch()

    def test_an_older_version_in_between(self):
        self.tool.CHANGE_MIN_BYTES = MB  # what the watch log names
        self.put("work/a/build.gradle", 10)
        self.put("work/a/build/blob", 2 * MB)
        self.put("notes/big", 2 * MB)
        self.watch()
        self.later(1)
        self.put("work/a/build/blob", 4 * MB)
        self.put("notes/big", 4 * MB)
        self.put(CACHE + "/blob", 3 * MB)
        self.older_watch()
        self.later(1)
        self.put("work/a/build/blob", 7 * MB)
        self.put("notes/big", 2 * MB)
        shutil.rmtree(os.path.join(self.home, CACHE))
        self.watch()
        changes = {"~/work/a/build": 3, "~/notes": -2, "~/" + CACHE: -3}
        self.assertEqual(self.why("--since", "1d")[0], changes)
        self.assertEqual(self.why()[0], {"~/work/a/build": 5})  # the rest came out even
        # the record itself has what changed since its own last line
        last = self.history("work/a/build")[-1]
        self.assertEqual(round(last["change"] / MB), 5)

    def test_a_clock_that_jumps_back_starts_anew(self):
        self.put("notes/big", 2 * MB)
        self.watch()
        self.later(10)
        self.put("notes/big", 4 * MB)
        self.watch()
        self.later(-9)
        self.put("notes/big", 3 * MB)
        self.assertIn("the clock went back", self.watch())
        self.assertEqual(self.why()[0], {})
        entry = self.tool.read_change_log(self.home)[-1]
        self.assertEqual((entry["baseline"], entry["moves"]), (True, {}))
        self.later(1)
        self.put("notes/big", 5 * MB)
        self.watch()
        self.assertEqual(self.why()[0], {"~/notes": 2})
        self.later(9)  # the wrong run is dated before this one
        self.watch()
        found, report = self.why("--since", "30d")
        self.assertEqual(found, {"~/notes": 2})
        self.assertEqual([round(r["delta"] / MB) for r in report["took"] if r["box"] == "~/notes"], [2])
        self.assertEqual([round(r["at_epoch"] - self.lines()[0]["at_epoch"]) // DAY
                          for r in self.lines()], [0, 1, 2, 11])
        self.assertEqual([round(e["size"] / MB) for e in self.history("notes")], [2, 3, 5])

    def test_the_record_stays_sorted_and_within_its_days(self):
        self.put("notes/big", 2 * MB)
        now = self.tool._now
        for day in (0, 500, 1, 450):
            with patch.object(self.tool, "_now", lambda day=day: now() + day * DAY):
                self.watch()
        lines = self.lines()
        self.assertEqual([round((r["at_epoch"] - now()) / DAY) for r in lines], [450])
        self.assertTrue(lines[0]["all"])
        self.assertEqual([r["path"] for r in lines[0]["items"]], ["~/notes"])


class Keeping(Record):
    def test_a_cut_last_line_spoils_nothing(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.put("notes/caf\u00e9", 2 * MB)
        self.watch()
        self.later(1)
        self.put(CACHE + "/more", 2 * MB)
        self.watch()
        history, changes = self.tool.history_path(self.home), self.tool.change_log_path(self.home)
        for path in (history, changes):
            with open(path, "rb+") as f:
                whole = f.read()
                f.truncate(len(whole) - 40)
        self.assertEqual(len(self.history(CACHE)), 1)
        self.later(1)
        self.watch()
        # the next line has the size again that was cut
        self.assertEqual(len(self.tool.read_history(self.home)), 2)
        self.assertEqual(self.tool.read_history(self.home)[-1]["items"][0]["path"], "~/" + CACHE)
        self.assertGreater(self.history(CACHE)[-1]["size"], 3 * MB)
        self.assertEqual(len(self.tool.read_change_log(self.home)), 2)

    def test_a_line_cut_within_a_character(self):
        path = self.tool.history_path(self.home)
        line = {"at_epoch": 5.0, "items": [], "all": True}
        self.tool._append_line(path, line)
        with open(path, "ab") as f:
            f.write('{"at_epoch": 6, "items": [{"path": "~/caf\u00e9'.encode()[:-1])
        self.tool._append_line(path, dict(line, at_epoch=7.0))
        self.assertEqual([x["at_epoch"] for x in self.tool.read_history(self.home)], [5.0, 7.0])

    def test_a_full_disk_costs_the_line_and_not_the_watch(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.later(1)
        self.put(CACHE + "/more", 2 * MB)
        with patch.object(self.tool, "save_history", side_effect=OSError(errno.ENOSPC, "full")):
            self.assertIn("could not add this run to the record", self.watch())
        self.later(1)
        self.watch()
        self.assertEqual(self.last()[CACHE]["what"], "first")
        self.assertGreater(self.last()[CACHE]["size"], 3 * MB)

    def test_lines_of_400_days(self):
        self.put(CACHE + "/blob", 2 * MB)
        self.put("notes/big", 3 * MB)
        self.watch()
        self.later(200)
        self.put(CACHE + "/more", 2 * MB)
        self.watch()
        self.later(199)
        self.watch()
        self.assertEqual(len(self.lines()), 3)
        self.later(2)
        self.watch()
        lines = self.lines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0]["all"])
        self.assertEqual({r["path"][2:] for r in lines[0]["items"]}, {CACHE, "notes"})
        self.assertEqual(self.last(), {})
        self.later(1)
        shutil.rmtree(os.path.join(self.home, "notes"))
        self.watch()
        self.assertEqual({p: r["what"] for p, r in self.last().items()}, {"notes": "gone"})


class CameBack(Record):
    def setUp(self):
        super().setUp()
        self.run_tool("policy", "init")
        self.put(CACHE + "/blob", 2 * MB)
        self.put("notes/big", 3 * MB)
        self.watch()
        self.later(40)

    def clean(self):
        for command in (["scan"], ["clean"], ["clean", "--apply"]):
            rc, out = self.run_tool(*command)
            self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.home, CACHE)))

    def backs(self):
        return [(r["path"][2:], r["days"]) for line in self.lines() for r in line.get("back", ())]

    def test_within_30_days_is_told_once(self):
        self.clean()
        self.watch()
        self.assertEqual([r["path"] for r in self.lines()[-1]["cleaned"]], ["~/" + CACHE])
        self.assertEqual(self.backs(), [])
        self.later(12)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 12)])
        self.later(1)
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 12)])
        self.assertEqual(sum(len(line.get("cleaned", ())) for line in self.lines()), 1)
        self.assertEqual([e["what"] for e in self.history(CACHE)],
                         [["first measured"], ["cleaned by this tool"], ["new", "came back after 12 days"]])

    def test_after_30_days_is_not(self):
        self.clean()
        self.later(31)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.backs(), [])

    def test_on_day_29_is(self):
        self.clean()
        self.later(29)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 29)])

    def test_removed_by_hand_is_not(self):
        shutil.rmtree(os.path.join(self.home, CACHE))
        self.watch()
        self.later(5)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.backs(), [])
        self.assertFalse(any("cleaned" in line for line in self.lines()))
        self.assertEqual([e["what"] for e in self.history(CACHE)],
                         [["first measured"], ["gone"], ["new"]])

    def test_the_day_it_was_made_counts_and_not_the_day_of_the_watch(self):
        self.later(-60)  # a clean 20 days ago
        rows = [{"path": "~/" + CACHE, "id": "library-caches", "size": 5, "removed": self.tool._now()}]
        self.tool._append_line(self.tool.history_path(self.home), {
            "at_epoch": self.tool._now(), "items": [], "cleaned": rows})
        shutil.rmtree(os.path.join(self.home, CACHE))
        self.write(CACHE + "/blob", 2 * MB)
        self.later(55)
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 20)])

    def test_cleaned_twice(self):
        self.clean()
        self.later(5)
        self.put(CACHE + "/blob", 2 * MB)
        self.later(35)
        self.clean()  # no watch saw it in between
        self.watch()
        self.assertEqual(self.backs(), [])  # 40 days between the cleans prove nothing
        self.later(3)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 3)])

    def test_cleaned_again_before_a_watch_saw_it(self):
        self.clean()
        self.later(5)
        self.put(CACHE + "/blob", 2 * MB)
        self.later(3)
        self.run_tool("scan")
        self.run_tool("clean", "--path", CACHE)
        self.assertIn("moved to the Trash", self.run_tool("clean", "--path", CACHE, "--apply")[1])
        self.watch()
        self.assertEqual(self.backs(), [(CACHE, 8)])


    def test_what_a_clean_left_alone_was_not_cleaned(self):
        self.run_tool("scan")
        self.run_tool("clean")
        self.read_on(CACHE + "/blob", self.day - 1)
        self.run_tool("clean", "--apply")
        self.assertTrue(os.path.exists(os.path.join(self.home, CACHE)))
        with open(self.tool.clean_log_path(self.home)) as f:
            self.assertIn(CACHE, f.read())
        self.watch()
        self.assertFalse(any("cleaned" in line for line in self.lines()))


class Reading(Record):
    def test_one_thing_one_id_one_kind_and_since(self):
        self.assertIn("No record yet", self.run_tool("history", "notes")[1])
        self.put(CACHE + "/blob", 2 * MB)
        self.put(BUILD + "/out", 3 * MB)
        self.put("work/app/build.gradle", 10)
        self.watch()
        self.later(10)
        self.put("work/other/build.gradle", 10)
        self.put("work/other/build/out", 5 * MB)
        self.watch()
        self.assertEqual(self.history("~/" + BUILD), self.history(os.path.join(self.home, BUILD)))
        self.assertEqual(self.history("~/" + BUILD)[0]["what"], ["first measured"])
        first, second = self.history("gradle-build")
        self.assertEqual((first["things"], second["things"]), (1, 2))
        self.assertEqual(second["what"], {"new": 1})
        self.assertAlmostEqual(second["change"], 5 * MB, delta=20000)
        self.assertEqual(len(self.history("cache")), 1)
        self.assertEqual(len(self.history("gradle-build", "--since", "5d")), 1)
        self.assertEqual(len(self.history("gradle-build", "--since", "20d")), 2)
        out = self.run_tool("history", "gradle-build")[1]
        self.assertIn("+5.0 MB", out)
        self.assertIn("1 new, 2 in all", out)
        self.assertIn("first measured, last changed ", self.run_tool("history", "~/" + BUILD)[1])
        rc, out = self.run_tool("history", "~/nothing/here")
        self.assertEqual(rc, 1)
        self.assertIn("The record has nothing about ~/nothing/here", out)

    def test_why_all_names_every_change(self):
        self.put("notes/big", 3 * MB)
        self.watch()
        self.later(1)
        for n in range(25):
            self.put(f"work/app{n}/build.gradle", 10)
            self.put(f"work/app{n}/build/out", 2 * MB)
        self.watch()
        short, everything = (self.run_tool("why", "--since", "5d", *more)[1]
                             for more in ((), ("--all",)))
        self.assertLess(short.count("/build"), 25)
        for n in range(25):
            self.assertIn(f"~/work/app{n}/build", everything)


    def test_why_all_names_what_came_out_even(self):
        for name in ("a", "b"):
            self.put(f"work/{name}/build.gradle", 10)
        self.put("work/a/build/out", 2 * MB)
        self.watch()
        self.later(1)
        shutil.rmtree(os.path.join(self.home, "work/a/build"))
        self.put("work/b/build/out", 2 * MB)
        self.watch()
        self.assertNotIn("work/a/build", self.run_tool("why", "--since", "5d")[1])
        out = self.run_tool("why", "--since", "5d", "--all")[1]
        for text in ("What changed and came out even", "~/work/a/build", "~/work/b/build"):
            self.assertIn(text, out)


class Update(Record):
    """Files that version 0.1.0 wrote, on the day after its last watch."""

    def setUp(self):
        super().setUp()
        self.put(BUILD + "/out", 5 * MB)
        self.put("work/app/build.gradle", 10)
        self.put("notes/big", 4 * MB)
        for name in os.listdir(SAVED):
            folder = (os.path.dirname(self.tool.policy_path(self.home)) if name == "policy.json"
                      else self.tool.state_dir(self.home))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(SAVED, name)) as f, open(os.path.join(folder, name), "w") as to:
                to.write(f.read().replace("@HOME@", self.home))
        with open(os.path.join(SAVED, "latest.json")) as f:
            last = json.load(f)["scanned_at_epoch"]
        self.tool._now = lambda: last + self.day * DAY + 60
        self.shift_clock = lambda days: None

    def test_its_files_go_on_working(self):
        for command in (["clean"], ["clean", "--log"], ["undecided"],
                        ["why", "--since", "60d", "--all"], ["suggest"], ["watch", "--log"]):
            rc, out = self.run_tool(*command)
            self.assertEqual((command, rc), (command, 0), out)
        self.later(1)
        self.assertNotIn("record", self.watch())
        line, = self.lines()
        self.assertTrue(line["all"])
        self.assertEqual({r["path"][2:] for r in line["items"]}, {BUILD, "notes"})
        # what the old version cleaned: its log names no rule, and the thing is not back
        cleaned, = line["cleaned"]
        self.assertEqual((cleaned["path"], cleaned["id"]), ("~/" + CACHE, "library-caches"))
        self.assertNotIn("back", line)
        self.later(1)
        self.put(CACHE + "/blob", 2 * MB)
        self.watch()
        back, = self.lines()[-1]["back"]
        self.assertEqual(back["path"], "~/" + CACHE)


if __name__ == "__main__":
    unittest.main()
