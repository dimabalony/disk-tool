"""Whole-disk history, including the older lines that only list changes."""
import datetime
import json
import os
import plistlib
import subprocess
from unittest.mock import patch

from helpers import HomeTestCase, load_tool


class History(HomeTestCase):
    def test_same_container(self):
        t = load_tool()  # exercise the real volume reader against the two replies below
        volumes = [{"DeviceIdentifier": "disk1s1", "Roles": ["Data"], "CapacityInUse": 30},
                   {"DeviceIdentifier": "disk1s2", "Roles": ["VM"], "CapacityInUse": 5},
                   {"DeviceIdentifier": "disk1s3", "Roles": [], "CapacityInUse": 3}]
        data = {"Containers": [{"Volumes": [dict(volumes[1], DeviceIdentifier="disk2s1")]},
                               {"Volumes": volumes}]}
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, "header\n/dev/disk1s1 1 2 3 4 /data"),
                subprocess.CompletedProcess([], 0, plistlib.dumps(data))]) as run:
            disk = t.disk_numbers(self.home, 20, 0)
        self.assertEqual(run.call_args.args[0], ["diskutil", "apfs", "list", "-plist"])
        self.assertEqual(disk["data_volume_used"], 30)
        self.assertEqual(disk["volumes"], {"VM": 5, "Other": 3})

    def test_every_box(self):
        t = self.tool
        def item(kind, name):
            return dict(kind=kind, id=kind, rel=name, bytes=20, on_disk=10)
        scan = dict(disk=dict(total=100, free=50, volumes={"Recovery": 7}),
                    items=[item("cache", "a"), item("cache", "b"), item("unknown", "work"),
                           item("private", "work/client"), item("cache", "work/client/secret")],
                    private=["work/client"], outside=dict(local_snapshots=2,
                    locations=[dict(path="/opt", bytes=15)]))
        self.assertEqual(self.history(scan)[0]["boxes"], {"catalog:cache": 20, "~/work": 10,
                         "private:~/work/client": 10, "/opt": 15, "volume:Recovery": 7,
                         "snapshots": 2, "rest": -12})

    def test_watch_and_scrub(self):
        self.write("work/client/secret/file")
        self.run_tool("private", "add", "work/client")
        self.run_tool("watch", "--no-notify")
        entry = self.tool.read_change_log(self.home)[0]
        self.assertNotIn("secret", json.dumps(entry))
        self.assertGreater(entry["boxes"]["private:~/work/client"], 0)
        entry["moves"] = {"private:~/work/client": 100}
        self.tool.append_change_log(self.home, entry)
        self.run_tool("private", "add", "work")
        self.assertNotIn("client", json.dumps(self.tool.read_change_log(self.home)))

    def test_private_add_scrubs_old_names_and_keeps_the_folder(self):
        t = self.tool
        folder = "~/work/client"
        rows = [dict(path=folder), dict(path=folder + "/hidden")]
        t.append_change_log(self.home, dict(items=rows, not_readable_items=rows,
                            newly_measured=rows, not_readable=rows,
                            reasons=[folder + "/hidden grew by 1 GB", "low"],
                            moves={"private:" + folder + "/hidden": 500}))
        self.run_tool("private", "add", "work/client")
        entry, = t.read_change_log(self.home)
        self.assertNotIn("hidden", json.dumps(entry))
        self.assertEqual(entry["reasons"], ["low"])
        for key in ("items", "not_readable_items", "newly_measured", "not_readable"):
            self.assertEqual(entry[key], [rows[0]])

    def line(self, day, free, moves=None, items=()):
        import datetime

        t = self.tool
        epoch = datetime.datetime(2026, 1, day, 12).timestamp()
        line = dict(at_epoch=epoch, at=t.iso(epoch), free_now=free * t.GB, items=items)
        if moves is not None:
            line["boxes"] = {"snapshots": moves.get("snapshots")}
            line["moves"] = {k: round(v * t.GB) for k, v in moves.items() if k != "snapshots"}
        t.append_change_log(self.home, line)
        return line

    def why(self, *args):
        with patch.object(self.tool, "scan_home", side_effect=AssertionError):
            rc, out = self.run_tool("why", *args)
        self.assertEqual(rc, 0, out)
        return out

    def test_history(self):
        t = self.tool
        self.line(1, 120, {})
        start = self.line(3, 100, {"catalog:cache": 5, "/opt": 6, "snapshots": 2})
        self.line(5, 80, {"catalog:cache": 15, "volume:VM": 4},
                  [dict(path="~/cache/app", box="catalog:cache", delta=14 * t.GB)])
        self.line(10, 81, {"catalog:cache": 3, "/opt": -5,
                            "snapshots": 3, "~/small": .01, "~/tiny": .02})
        log = t.CleanLog(self.home)
        log.write("start", started="2026-01-07T00:00:00", by="terminal", free_before=0)
        log.write("end", free_after=5 * t.GB, frees_now=4 * t.GB)
        report = json.loads(self.why("--json"))
        self.assertEqual(report["since"], start["at"])
        first, second, *small = report["took"]
        self.assertEqual(first["delta"], 18 * t.GB)
        self.assertEqual(first["items"], [dict(path="~/cache/app", delta=14 * t.GB)])
        self.assertEqual(first["days"], {"2026-01-05": 15 * t.GB, "2026-01-10": 3 * t.GB})
        self.assertEqual(first["biggest_day"], "2026-01-05")
        self.assertEqual(second["box"], "volume:VM")
        self.assertEqual([(r["box"], r["delta"]) for r in small],
                         [("~/tiny", 20000000), ("~/small", 10000000)])
        self.assertEqual(report["gave_back"][0]["delta"], -5 * t.GB)
        self.assertEqual(report["cleans"][0]["free_change"], 5 * t.GB)
        self.assertEqual(report["unexplained"], 1970000000)
        self.assertEqual(report["snapshots"], [2, 3])
        out = self.why("--since", "2026-01-04")
        self.assertLess(out.index("100.0 GB"), out.index("~/cache/app"))
        self.assertLess(out.index("2026-01-05"), out.index("/opt"))
        self.assertLess(out.index("/opt"), out.index("2026-01-07"))
        self.assertLess(out.index("2026-01-07"), out.index(
            "Another 2.0 GB went to places the log does not name."))
        self.assertNotIn("Small changes together", out)
        self.assertIn("1 smaller one: 30.0 MB", out)
        self.assertIn("    on 2026-01-10\n", out)
        self.assertIn("on 2026-01-05, 2026-01-10, most on 2026-01-05", out)

    def test_ten_each_way_and_one_total_for_the_rest(self):
        self.line(1, 100, {})
        boxes = {f"~/added-{i}": i for i in range(1, 13)}
        boxes.update({f"~/removed-{i}": -i for i in range(1, 13)})
        boxes.update({f"~/tiny-{i}": .05 for i in range(80)})
        self.line(2, 96, boxes)
        out = self.why()
        self.assertEqual(out.count("~/added-"), 10)
        self.assertEqual(out.count("~/removed-"), 10)
        self.assertIn("~/added-3\n", out)
        self.assertNotIn("Small changes together", out)
        self.assertIn("  and 3 smaller ones: 7.0 GB (--json lists them all)", out)
        self.assertIn("  and 2 smaller ones: 3.0 GB (--json lists them all)", out)
        self.assertNotIn("most on", out)
        report = json.loads(self.why("--json"))
        self.assertEqual(len(report["took"]), 92)
        self.assertEqual(len(report["gave_back"]), 12)
        self.assertEqual(report["unexplained"], 0)

    def test_old_log_and_unnamed_space_returned(self):
        self.line(1, 100)
        self.line(2, 107, items=[dict(path="~/work", delta=400000000)])
        out = self.why()
        self.assertIn("The log so far keeps only the largest changes of each day.", out)
        self.assertIn("7.4 GB more came back than the log names.", out)

    def test_only_small_changes(self):
        self.line(1, 100, {})
        self.line(2, 100, {"~/small": .02})
        self.assertIn("What took space:\n  Smaller changes: 20.0 MB (--json shows it)", self.why())

    def test_only_print_significant_differences(self):
        self.line(1, 100, {})
        self.line(2, 99, {"~/work": .91})
        out = self.why()
        self.assertNotIn("log", out)
        self.assertNotIn("Unexplained", out)
        self.assertEqual(json.loads(self.why("--json"))["unexplained"], 90000000)
        self.line(3, 99, {"~/work": -.01})
        self.assertIn("Another 100.0 MB went to places the log does not name.", self.why())

    def test_mixed_and_old(self):
        t = self.tool
        self.line(1, 100)
        self.line(4, 90, items=[dict(path="~/work", delta=7 * t.GB)])
        self.line(6, 88, {"~/work": 1}, [dict(path="~/work", delta=t.GB)])
        self.line(8, 84, {"~/work": 3}, [dict(path="~/work", delta=3 * t.GB)])
        report = json.loads(self.why("--since", "10d", "--json"))
        self.assertEqual(report["unexplained"], 5 * t.GB)
        self.assertEqual(report["took"][0]["delta"], 11 * t.GB)
        self.assertIn("The log before 2026-01-06 kept only the largest changes of each day.",
                      self.why())
        self.assertEqual(self.run_tool("why", "--since", "0d")[0], 2)
        self.assertEqual(self.run_tool("why", "--since", "2026-02-30")[0], 2)

    def test_no_history_or_only_one_line(self):
        self.assertEqual(self.run_tool("why")[0], 1)
        self.line(1, 100)
        self.assertEqual(self.run_tool("why")[0], 1)

    def test_hidden_history(self):
        self.run_tool("private", "add", "work")
        self.line(1, 100)
        self.line(3, 80, items=[dict(path="~/work/secret", delta=self.tool.GB)])
        self.line(6, 70, {})
        self.line(7, 60, {"private:~/work/hidden": 10})
        out = self.why("--json")
        self.assertNotIn("secret", out)
        self.assertNotIn("hidden", out)
        self.assertEqual(json.loads(out)["unexplained"], 40 * self.tool.GB)

    def history(self, *scans):
        t = self.tool
        prev = None
        limits = dict(min_free=0, max_drop=100 * t.GB, max_item_growth=100 * t.GB)
        for day, scan in enumerate(scans, 1):
            epoch = 1767268800 + day * 86400
            cur = dict(scanned_at=t.iso(epoch), scanned_at_epoch=epoch,
                       complete=True, items=[], not_measured=[], not_reached=[], catalog=t.CATALOG_MARKS,
                       disk=dict(total=500 * t.GB, free=100 * t.GB))
            cur.update(scan)
            ledger, steps = t.next_ledger(prev, cur)
            t.append_change_log(self.home, t.watch_entry(prev, cur, ledger, steps, limits))
            prev = ledger
        return t.read_change_log(self.home)

    def work(self, size, **kwargs):
        return dict(items=[dict(rel="work", kind="unknown", id="unknown", description="",
                                bytes=size, on_disk=size)], **kwargs)

    def december(self, days=((25, 25), (26, 26), (27, 27), (28, 28))):
        t = self.tool
        scans = []
        readings = {25: (21.64, 14.09, 1.24, 3.07, 14.20),
                    26: (10.99, 13.66, .06, 3.07, 12.98),
                    27: (20.58, 19.64, 1.28, 3.11, 16.89),
                    28: (20.59, 19.64, 1.28, 3.11, 17.02)}
        for day, reading in days:
            waiting = reading != 26
            epoch = datetime.datetime(2026, 12, day, 10).timestamp()
            values = [round(n * t.GB) for n in readings[reading]]
            volumes = dict(zip(("Preboot", "System", "Update", "Recovery"), values))
            place = dict(path="/System/Library/AssetsV2", bytes=values[-1])
            scans.append(dict(scanned_at=t.iso(epoch), scanned_at_epoch=epoch,
                              disk=dict(volumes=volumes, total=500 * t.GB,
                                        free=100 * t.GB - sum(values)),
                              outside=dict(scanned=True, local_snapshots=3 if waiting else 0,
                                           macos_update_waiting=waiting, locations=[place])))
        t._now = lambda: epoch
        return self.history(*scans)

    def test_two_updates_in_four_days(self):
        t = self.tool
        log = self.december()
        waiting = "A macOS update that is fetched and waits for a restart"
        installed = "The macOS update that waited is installed"
        for first, last, took, gave in [(25, 26, 0, 13.48), (25, 27, 20.74, 13.48),
                                        (25, 28, 20.88, 13.48), (26, 27, 20.74, 0),
                                        (26, 28, 20.88, 0), (27, 28, .14, 0)]:
            with self.subTest(first=first, last=last), patch.object(
                    t, "read_change_log", return_value=log[:last - 24]):
                args = ("--since", f"2026-12-{first}")
                text = self.why(*args)
                report = json.loads(self.why(*args, "--json"))
                self.assertEqual(text.count(waiting), int(bool(took)))
                self.assertEqual(text.count("The space comes back after the update is installed."),
                                 int(bool(took)))
                self.assertEqual(text.count(installed), int(bool(gave)))
                self.assertNotIn("Start volume", text)
                self.assertEqual(report["snapshots"], [0 if d == 26 else 3 for d in (first, last)])
                for key, n in (("took", took), ("gave_back", -gave)):
                    self.assertEqual([r["delta"] for r in report[key]], [round(n * t.GB)] if n else [])
                rows = report["took"] + report["gave_back"]
                self.assertEqual(report["unexplained"], 0)
                self.assertEqual(sum(r["delta"] for r in rows) + report["unexplained"],
                                 -report["free_change"])

    def test_installation_after_older_or_unanswered_watches(self):
        t = self.tool
        log = self.december([(24, 25), (26, 26), (27, 27), (29, 27), (30, 28), (31, 26)])
        for entry in log[:3]:
            del entry["macos_update_waiting"]
        with patch.object(t, "read_change_log", return_value=log):
            for first, returned in [(log[3], 20.74), (log[4], 20.88)]:
                with self.subTest(first=first["at"]):
                    self.assertIn("The macOS update that waited is installed", self.why())
                    report = json.loads(self.why("--json"))
                    rows = report["took"] + report["gave_back"]
                    changes = {r["box"]: r["delta"] for r in rows}
                    self.assertEqual(changes["macos-installed"], -round(returned * t.GB))
                    for key in t.UPDATE_BOXES:
                        self.assertEqual(changes[key], first["boxes"][key] - log[0]["boxes"][key])
                    self.assertEqual(report["unexplained"], 0)
                    self.assertEqual(sum(changes.values()), -report["free_change"])
                first["macos_update_waiting"] = None

    def test_growth_before_the_last_clear_day_keeps_its_name(self):
        t = self.tool
        _, clear, waiting, _ = self.december()
        previous = dict(clear, at_epoch=clear["at_epoch"] - 86400, free_now=clear["free_now"] + 4*t.GB,
                        boxes=dict(clear["boxes"]), moves={})
        previous["boxes"]["volume:System"] -= 3*t.GB
        clear["moves"] = {"volume:System": 3*t.GB}
        with patch.object(t, "read_change_log", return_value=[previous, clear, waiting]):
            report = json.loads(self.why("--json"))
            self.assertEqual(report["took"][1]["box"], "volume:System")
            self.assertEqual(report["took"][1]["delta"], 3*t.GB)
            self.assertEqual(report["unexplained"], t.GB)
            self.assertIn("Another 1.0 GB went to places the log does not name.", self.why())

    def test_no_guess_from_an_old_log_or_a_smaller_total(self):
        t = self.tool
        clear, waiting, same, smaller = self.december([(26, 26), (27, 27), (28, 28), (29, 27)])
        old = clear.copy()
        del old["macos_update_waiting"]
        larger_clear = dict(same, macos_update_waiting=False, boxes=dict(same["boxes"], snapshots=0))
        for log in ([old, waiting], [waiting, same], [larger_clear, smaller]):
            with patch.object(t, "read_change_log", return_value=log):
                text = self.why()
                self.assertRegex(text, r"(?m)^ +A macOS update that is fetched and waits for a restart$")
                report = json.loads(self.why("--json"))
                rows = report["took"] + report["gave_back"]
                self.assertEqual(sum(r["delta"] for r in rows), -report["free_change"])
                self.assertEqual(report["unexplained"], 0)
        with patch.object(t, "read_change_log", return_value=[waiting, dict(same, macos_update_waiting=None)]):
            self.assertNotIn("installed", self.why())

    def test_new_catalog_row_moves_space_and_compares_the_remainder(self):
        t = self.tool
        old = self.work(10 * t.GB, catalog={"unknown": 1})
        cur = self.work(7 * t.GB, catalog={"unknown": 1, "app-support": 1})
        cur["items"].append(dict(rel="work/app", kind="apps", id="app-support",
                                 bytes=4 * t.GB, on_disk=4 * t.GB, description=""))
        first, second = self.history(old, cur)
        self.assertEqual(second["boxes"]["catalog:app-support"], 4 * t.GB)
        self.assertEqual([(r["path"], r["delta"]) for r in second["items"]], [("~/work", t.GB)])
        self.assertEqual([(r["box"], r["delta"]) for r in t._movements([first, second], [])],
                         [("~/work", t.GB)])
        self.assertEqual(old["items"][0]["bytes"], 10 * t.GB)

    def test_known_catalog_row_still_reports_new(self):
        t = self.tool
        cur = self.work(t.GB, catalog={"unknown": 1, "app-support": 1})
        cur["items"].append(dict(rel="work/app", kind="apps", id="app-support",
                                 bytes=4 * t.GB, on_disk=4 * t.GB, description=""))
        old = self.work(t.GB, catalog=cur["catalog"])
        first, second = self.history(old, cur)
        self.assertEqual(second["items"][0]["change"], "new")
        self.assertEqual(t._movements([first, second], [])[0]["delta"], 4 * t.GB)

    def test_private_changes_skip_only_the_affected_boxes_once(self):
        t = self.tool
        t.WATCH_MIN_FREE_GB = 0
        t.CHANGE_MIN_BYTES = 100000
        self.write("work/client/package.json", 10)
        self.write("work/client/node_modules/pkg/lib", 1000000)
        self.write("work/client/data", 2000000)
        self.write("work/file")
        self.write("other/file")
        self.run_tool("watch", "--no-notify")
        self.assertEqual(t.latest_scan(self.home)["catalog"], t.CATALOG_MARKS)
        for action in ("add", "remove"):
            self.run_tool("private", action, "work/client")
            if action == "remove":
                self.run_tool("scan")
            self.write("other/" + action, 300000)
            self.shift_clock(1)
            self.run_tool("watch", "--no-notify", "--max-item-growth-gb", "0.001")
            entries = t.read_change_log(self.home)[-2:]
            self.assertFalse(entries[-1]["alert"], entries[-1]["reasons"])
            self.assertEqual([r["path"] for r in entries[-1]["items"]], ["~/other"])
            rows = t._movements(entries, [])
            self.assertEqual([r["box"] for r in rows if abs(r["delta"]) >= 100000], ["~/other"])
            self.write("work/client/" + action, 2000000)
            self.shift_clock(1)
            self.run_tool("watch", "--no-notify", "--max-item-growth-gb", "0.001")
            self.assertTrue(t.read_change_log(self.home)[-1]["alert"])

    def test_gaps_count_only_on_return(self):
        t = self.tool
        gap = dict(not_measured=[dict(rel="work", reason="permission")])
        first = self.work(5 * t.GB)
        cut = dict(complete=False, timed_out=True)
        for middle in (dict(gap, complete=False), cut):
            entries = self.history(first, middle, gap)
            self.assertEqual([e["boxes"]["~/work"] for e in entries], [5 * t.GB] * 3)
            self.assertFalse(t._movements(entries, []))
            self.assertIn("Some folders could not be read on some days. Their changes count "
                          "on the day they were read again.", self.why())
            os.unlink(t.change_log_path(self.home))
        entries = self.history(first, gap, self.work(8 * t.GB))
        row, = t._movements(entries, [])
        self.assertEqual(row["days"], {entries[2]["at"][:10]: 3 * t.GB})
        self.assertEqual(entries[2]["items"][0]["delta"], 3 * t.GB)

    def test_first_measurement_after_two_gaps(self):
        t = self.tool
        gap = dict(not_measured=[dict(rel="work", reason="permission")])
        entries = self.history(gap, dict(gap, complete=False), self.work(5 * t.GB))
        self.assertFalse(json.loads(self.why("--json"))["took"])
        self.assertFalse(t._movements(entries, []))
        self.assertNotIn("could not be read", self.why())

    def test_same_partial_read_each_day(self):
        t = self.tool
        scans = [self.work(n * t.GB, not_measured=[dict(rel="work/sub", reason="privacy")])
                 for n in (5, 8)]
        for scan in scans:
            scan["items"][0]["partial"] = True
        entries = self.history(*scans)
        self.assertEqual(t._movements(entries, [])[0]["delta"], 3 * t.GB)
        self.assertNotIn("could not be read", self.why())

    def test_partial_read_after_whole_and_then_gone(self):
        t = self.tool
        part = self.work(t.GB, not_measured=[dict(rel="work/sub", reason="privacy")])
        part["items"][0]["partial"] = True
        entries = self.history(self.work(5 * t.GB), part, part, {})
        self.assertFalse(t._movements(entries[:3], []))
        row, = t._movements(entries, [])
        self.assertEqual(row["days"], {entries[3]["at"][:10]: -5 * t.GB})

    def test_growth_while_another_folder_never_answers(self):
        t = self.tool
        t.CHANGE_MIN_BYTES = 100000
        gap = dict(complete=False, not_measured=[dict(rel="stuck", reason="no-answer")])
        self.history(self.work(500000, **gap), self.work(9500000, **gap))
        self.assertIn("~/work", self.why())
        self.assertNotIn("could not be read", self.why())
        self.assertEqual(t._weekly_causes(self.home)[0]["delta"], 9000000)

    def test_volume_and_outside_gaps(self):
        t = self.tool
        disk = dict(total=500 * t.GB, free=100 * t.GB, volumes={"VM": 5 * t.GB, "System": 12 * t.GB})
        loc = dict(path="/Library", bytes=6 * t.GB)
        full = dict(disk=disk, outside=dict(locations=[loc]))
        gap = dict(disk=dict(disk, volumes={}), outside=dict(locations=[
            dict(loc, bytes=t.GB, partial=True)]))
        entries = self.history(full, gap, full)
        self.assertEqual(entries[0]["boxes"], entries[1]["boxes"])
        self.assertFalse(t._movements(entries, []))
        self.assertIn("could not be read", self.why())

    def test_published_watch_compares_paper_once(self):
        t = self.tool
        old = self.line(1, 100)
        before = self.work(4 * t.GB, scanned_at=old["at"], scanned_at_epoch=old["at_epoch"],
                           disk={"free": 100 * t.GB}, complete=True)
        del before["items"][0]["on_disk"]
        before["items"][0]["last_changed_epoch"] = old["at_epoch"]
        t.save_scan(self.home, before)
        base = t.load_ledger(self.home)
        scan = dict(before, catalog=t.CATALOG_MARKS, items=[
            dict(before["items"][0], on_disk=t.GB)])
        ledger, changes = t.next_ledger(base, scan)
        self.assertEqual(changes, {})
        self.assertEqual(ledger["rows"]["work"]["size"], t.GB)
        self.assertEqual(t.next_ledger(ledger, scan)[1], {})

    def test_no_whole_size_for_outside_or_volumes_yet(self):
        t = self.tool
        with patch.dict(os.environ, DISK_TOOL_ROOT=self.outside):
            for n in (1, 2, 3):
                with patch.object(t, "_volume_used", return_value=(None, {} if n < 3 else {"VM": t.GB})), \
                        patch.object(t, "scan_outside", return_value=dict(
                            scanned=True, on_disk=n * t.GB, locations=[
                                dict(path="/Library", bytes=n * t.GB, partial=n < 3)])):
                    self.run_tool("watch", "--no-notify")
                self.shift_clock(1)
        first, second, third = t.read_change_log(self.home)
        self.assertEqual(second["boxes"]["/Library"], 2 * t.GB)
        self.assertFalse(any(r["box"] in ("/Library", "volume:VM")
                             for r in t._movements([second, third], [])))
        self.assertNotIn("could not be read", self.why())

    def test_old_version_among_partial_runs(self):
        t = self.tool
        entries = self.history(self.work(5 * t.GB), self.work(8 * t.GB, complete=False),
                               self.work(12 * t.GB), self.work(12 * t.GB))
        del entries[2]["boxes"], entries[2]["moves"]
        row, = t._movements(entries, [])
        self.assertEqual(row["delta"], 7 * t.GB)
        self.assertEqual(list(row["days"].values()), [3 * t.GB, 4 * t.GB])

    def test_alert_names_the_week_in_the_terminal_and_notification(self):
        import datetime

        t = self.tool
        self.line(1, 100, {"~/old": 0})
        self.line(2, 90, {"~/old": 10})
        self.line(7, 90, {})
        now = datetime.datetime(2026, 1, 8, 12).timestamp()
        entry = dict(at_epoch=now, at=t.iso(now), free_now=20 * t.GB,
                     free_before=90 * t.GB, free_change=-70 * t.GB, compared=True,
                     boxes={"~/old": 10 * t.GB, "~/new": t.GB}, moves={"~/new": t.GB}, alert=True,
                     items=[dict(path="~/new", kind="unknown", bytes=t.GB,
                                 change="new", delta=t.GB)], reasons=["low"])
        with patch.object(t, "scan_and_save", return_value=(None, {"disk": {"free": 0}}, None)), \
                patch.object(t, "watch_entry", return_value=entry), \
                patch.object(t, "undecided_summary", return_value=None), \
                patch.object(t, "notify") as notify:
            rc, out = self.run_tool("watch")
        self.assertEqual(rc, 3)
        for text in (out, notify.call_args.args[1]):
            self.assertLess(text.index("~/old"), text.index("~/new"))
            self.assertIn("7 days", text)
        self.assertNotIn("week", t.read_change_log(self.home)[-1])

    def test_unreadable_home_does_not_hide_growth_elsewhere(self):
        t = self.tool
        first = self.line(1, 100, {"~/work": 5, "/opt": 1})
        last = self.line(3, 90, {"/opt": 2, "volume:VM": 8})
        last["not_readable"] = {"count": 1}
        rows = t._movements([first, last], [])
        self.assertEqual([(r["box"], r["delta"]) for r in rows],
                         [("volume:VM", 8 * t.GB), ("/opt", 2 * t.GB)])

    def test_one_small_gap_keeps_the_other_balances(self):
        t = self.tool

        def scan(day, missing, size):
            rows = [dict(rel=f"apps/{i}", kind="apps", id="app-support",
                         description="", bytes=size, on_disk=size) for i in range(40)]
            if not missing:
                rows.append(dict(rel="work", kind="unknown", id="unknown",
                                 description="", bytes=500, on_disk=500))
            return dict(scanned_at=t.iso(day * 86400), scanned_at_epoch=day * 86400,
                        complete=True, items=rows, kinds={}, not_reached=[],
                        disk=dict(total=10 * t.GB, free=5 * t.GB - size * 40),
                        not_measured=[dict(rel="work", reason="permission")] if missing else [])

        entries = self.history(scan(1, False, 0), scan(2, True, 5000000), scan(3, False, 5000000))
        self.assertEqual(entries[1]["items"], [])
        for window in (entries[:2], entries[1:], entries):
            report = t._why(self.home, window)
            self.assertEqual(report["unexplained"], 0)
            self.assertFalse(report["gave_back"])
            self.assertNotIn("~/work", str(report))
        self.assertEqual(t._why(self.home, entries)["took"][0]["delta"], 200000000)

    def test_names_and_dates(self):
        t = self.tool
        key = "catalog:app-support"
        self.line(1, 100, {key: 40})
        items = [dict(path="~/" + path, box=key, delta=n * t.GB)
                 for path, n in [("a", 48), ("b", 4), ("c", 2), ("d", 1), ("e", -40)]]
        self.line(2, 85, {key: 15}, items)
        for day in (3, 4, 5):
            self.line(day, 87 - day, {key: 1},
                      [dict(path="~/a", box=key, delta=t.GB)])
        row = json.loads(self.why("--json"))["took"][0]
        self.assertEqual(row["delta"], 18 * t.GB)
        self.assertEqual(len(row["days"]), 4)
        self.assertEqual([(r["path"], r["delta"]) for r in row["items"]],
                         [("~/a", 51 * t.GB), ("~/e", -40 * t.GB), ("~/b", 4 * t.GB),
                          ("~/c", 2 * t.GB), ("~/d", t.GB)])
        out = self.why()
        self.assertIn("An app's data and settings. [app-support]", out)
        self.assertIn("on 4 days, most on 2026-01-02 (15.0 GB)", out)
        self.assertNotIn("2026-01-03", out)
        self.assertIn("51.0 GB", out)
        self.assertNotIn("~/d", out)
        self.assertNotIn("~/e", out)
        entry = dict(week=t._weekly_causes(self.home), free_now=t.GB, reasons=["low"])
        for text in (t.render_alert(entry, "log"), t._notification_text(entry)):
            self.assertIn("~/a", text)
            self.assertIn("51.0 GB", text)
            self.assertNotIn("18.0 GB", text)

    def test_week_lists_multiple_apps_and_combines_old_and_new_paths(self):
        t = self.tool
        key = "catalog:app-support"
        self.line(1, 100)
        self.line(2, 97, items=[dict(path="~/a", delta=3 * t.GB)])
        self.line(3, 96, {key: 1}, [dict(path="~/a", box=key, delta=t.GB)])
        self.line(4, 85, {key: 11}, [dict(path="~/a", box=key, delta=2 * t.GB),
                                    dict(path="~/b", box=key, delta=9 * t.GB)])
        self.assertEqual(t._weekly_causes(self.home), [dict(path="~/b", box=key, delta=9 * t.GB),
                                                      dict(path="~/a", delta=6 * t.GB)])

    def test_week_names_collective_growth(self):
        t = self.tool
        t.CHANGE_MIN_BYTES = 50000000
        key = "catalog:node-modules"
        self.line(1, 100, {key: 100})
        self.line(2, 96, {key: 4.02}, [dict(path="~/a/node_modules", box=key, delta=60000000)])
        big, = t._weekly_causes(self.home)
        self.assertIn("[node-modules]", big["path"])
        self.assertEqual(big["delta"], 4020000000)
        entry = dict(week=[big], free_now=t.GB, reasons=["low"])
        for text in (t.render_alert(entry, "log"), t._notification_text(entry)):
            self.assertIn("[node-modules]", text)
            self.assertNotIn("~/a/node_modules", text)

    def test_later_than_tomorrow_is_ignored_and_kept(self):
        t = self.tool
        now = self.line(1, 100, {})["at_epoch"]
        self.line(2, 97, {"~/work": 3})
        self.line(3, 20, {"~/future": 80})
        with patch.object(t, "_now", return_value=now):
            self.assertNotIn("future", self.why())
            self.assertEqual(t._weekly_causes(self.home), [dict(path="~/work", delta=3 * t.GB)])
        self.assertEqual(len(t.read_change_log(self.home)), 3)

    def test_biggest_losses(self):
        t = self.tool
        key = "catalog:app-support"
        self.line(1, 1, {key: 15})
        self.line(2, 10, {key: -9}, [dict(path="~/first", box=key, delta=-10 * t.GB),
                                    dict(path="~/second", box=key, delta=t.GB)])
        row = json.loads(self.why("--json"))["gave_back"][0]
        self.assertEqual(row["items"], [dict(path="~/first", delta=-10 * t.GB),
                                        dict(path="~/second", delta=t.GB)])
        self.assertNotIn("~/second", self.why())
