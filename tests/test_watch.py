"""watch: a scan on a schedule that keeps a change log and alerts before the disk is full."""

import errno
import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from helpers import HomeTestCase

KB = 1024
GB = 1000 * 1000 * 1000


class ProjectMoves(HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["XDG_STATE_HOME"] = self.outside  # exclude changes to the log itself
        self.tool.CHANGE_MIN_BYTES = 100 * KB

    def watch(self):
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0")
        self.assertEqual(rc, 0, out)
        return self.tool.read_change_log(self.home)[-1]

    def node_project(self):
        self.write("work/app/package.json", 0)
        self.write("work/app/node_modules/lib", 2000 * KB)
        self.watch()
        return Path(self.home) / "work/app"

    def assert_moves(self, expected):
        self.assertEqual(self.watch()["moves"], expected)
        rc, out = self.run_tool("why", "--json")
        self.assertEqual(rc, 0, out)
        report = json.loads(out)
        self.assertEqual({r["box"]: r["delta"] for r in report["took"] + report["gave_back"]},
                         expected)

    def test_rename_project_within_work(self):
        app = self.node_project()
        app.rename(app.with_name("shop"))
        self.assert_moves({})

    def test_watch_does_not_measure_live_volumes_in_the_test_home(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("live volume query")):
            self.watch()

    def test_rename_past_the_path_limit_and_back_is_not_a_change(self):
        if os.uname().sysname != "Darwin":
            self.skipTest("macOS path limit")
        short = Path(self.home) / "work/a"
        deep = short
        while len(os.fsencode(deep)) < 840:
            deep /= "x" * 140
        self.write(deep / "file", 200 * KB)
        self.watch()
        long = short.rename(short.with_name("y" * 220))
        try:
            hidden = self.watch()
        finally:
            long.rename(short)
        self.assertEqual([hidden["moves"], self.watch()["moves"]], [{}, {}])

    def test_rename_top_folder_by_capitals_only(self):
        self.write("work/video", 1200 * KB)
        renamed = Path(self.home) / "Work"
        if not renamed.is_dir():
            self.skipTest("the disk tells capitals apart")
        self.node_project().parent.rename(renamed)
        self.assert_moves({"~/work": -1200 * KB, "~/Work": 1200 * KB})

    def test_rename_project_and_delete_a_large_video(self):
        video = self.write("work/video", 1200 * KB)
        app = self.node_project()
        app.rename(app.with_name("shop"))
        os.unlink(video)
        self.assert_moves({"~/work": -1200 * KB})

    def test_marker_returns_with_an_unreadable_folder_inside_the_build(self):
        os.chmod(self.mkdir("work/app/node_modules/closed"), 0)
        app = self.node_project()
        (app / "package.json").unlink()
        self.assert_moves({})
        self.write("work/app/package.json", 0)
        self.assert_moves({})

    def test_rename_project_and_delete_a_small_note(self):
        self.tool.CHANGE_MIN_BYTES = 1
        note = self.write("work/note", 8 * KB)
        app = self.node_project()
        app.rename(app.with_name("shop"))
        os.unlink(note)
        self.assert_moves({"~/work": -8 * KB})

    def test_rename_project_next_to_an_unreadable_folder(self):
        os.chmod(self.mkdir("work/closed"), 0)
        app = self.node_project()
        app.rename(app.with_name("shop"))
        self.assert_moves({})

    def test_marker_returns_with_the_same_unreadable_neighbour(self):
        os.chmod(self.mkdir("work/closed"), 0)
        self.write("work/app/node_modules/lib", 2000 * KB)
        self.watch()
        self.write("work/app/package.json", 0)
        self.assert_moves({})

    def test_copy_project_when_a_neighbour_becomes_unreadable(self):
        closed = self.mkdir("work/closed")
        app = self.node_project()
        os.chmod(closed, 0)
        subprocess.run(["cp", "-Rp", app, app.with_name("shop")], check=True)
        self.assert_moves({"catalog:node-modules": 2000 * KB})

    def test_one_project_marker_replaces_another(self):
        self.write("work/shop/target/lib", 1500 * KB)
        app = self.node_project()
        (app / "package.json").rename(app.parent / "shop/Cargo.toml")
        self.assert_moves({})

    def test_rename_top_level_project(self):
        self.write("app/Cargo.toml", 4 * KB)
        self.write("app/target/lib", 2000 * KB)
        self.write("app/src/code", 300 * KB)
        self.watch()
        os.rename(self.home + "/app", self.home + "/shop")
        self.assert_moves({"~/app": -304 * KB, "~/shop": 304 * KB})

    def test_rename_and_grow_project(self):
        app = self.node_project()
        app.rename(app.with_name("shop"))
        self.write("work/shop/node_modules/extra", 200 * KB)
        self.assert_moves({"catalog:node-modules": 200 * KB})

    def test_rename_cache_next_to_another_cache(self):
        self.write("Library/Caches/one/lib", 2000 * KB)
        self.write("Library/Caches/two/lib", 300 * KB)
        self.watch()
        os.rename(self.home + "/Library/Caches/one", self.home + "/Library/Caches/three")
        self.assert_moves({})

    def test_move_project_out_of_home_and_back(self):
        app = self.node_project()
        away = app.rename(Path(self.outside) / "app")
        self.assert_moves({"catalog:node-modules": -2000 * KB})
        away.rename(app)
        self.assertEqual(self.watch()["moves"], {"catalog:node-modules": 2000 * KB})

    def test_copy_project_with_original_dates(self):
        app = self.node_project()
        copy = app.with_name("shop")
        subprocess.run(["cp", "-Rp", app, copy], check=True)
        first, = self.tool.read_change_log(self.home)
        self.assertLessEqual((copy / "node_modules").stat().st_birthtime, first["at_epoch"])
        self.assert_moves({"catalog:node-modules": 2000 * KB})


class WatchTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.CHANGE_MIN_BYTES = 100 * KB
        self.tool.LIST_MIN_BYTES = 0
        # free space is whatever the test says, not the real disk's
        self.free = 100 * GB
        real = self.tool.disk_numbers

        def disk_numbers(*a, **k):
            d = real(*a, **k)
            d["free"] = self.free
            return d
        self.tool.disk_numbers = disk_numbers
        # tests never call the real osascript
        self.notes = []
        self.tool.notify = lambda title, message: self.notes.append((title, message)) or True

    def watch(self, *argv):
        return self.run_tool("watch", "--time-limit", "60", *argv)

    def log(self):
        with open(os.path.join(self.home, ".local/state/disk-tool/changes.jsonl")) as f:
            return [json.loads(line) for line in f]

    def test_project_marker_can_go_and_come_back_without_moving_bytes(self):
        marker = self.write("work/app/package.json", 0)
        self.write("work/app/node_modules/lib", 512 * KB)
        self.watch()
        os.unlink(marker)
        self.watch()
        self.assertEqual(self.log()[-1]["items"], [])
        self.write("work/app/package.json", 0)
        self.write("work/app/node_modules/new", 200 * KB)
        rc, out = self.watch("--max-item-growth-gb", "0")
        self.assertEqual(rc, 3, out)
        row, = self.log()[-1]["items"]
        self.assertEqual((row["path"], row["delta"]), ("~/work", 200 * KB))
        self.assertNotIn("node_modules", out + self.notes[-1][1] + self.run_tool("why")[1])
        shutil.rmtree(os.path.dirname(marker) + "/node_modules")
        self.watch()
        self.assertEqual(self.log()[-1]["items"][0]["change"], "gone")
        self.write("work/app/node_modules/new", 200 * KB)
        self.watch()
        self.assertEqual(self.log()[-1]["items"][0]["change"], "new")

    def test_marker_change_with_a_partial_parent_starts_over(self):
        marker = self.write("work/app/package.json", 0)
        self.write("work/app/node_modules/lib", 512 * KB)
        self.watch()
        os.unlink(marker)
        os.chmod(self.mkdir("work/closed"), 0)
        self.watch()
        self.assertEqual(self.log()[-1]["items"], [])

    def test_first_run_records_a_baseline_without_an_alert(self):
        self.write("Downloads/a.dmg", 200 * KB)
        rc, out = self.watch()
        self.assertEqual(rc, 0, out)
        self.assertIn("first run, baseline saved; 100.0 GB free. No alert.", out)
        self.assertEqual(out.count("\n"), 1, out)  # one line
        [entry] = self.log()
        self.assertTrue(entry["baseline"])
        self.assertFalse(entry["alert"])
        self.assertIsNone(entry["free_before"])
        self.assertEqual(entry["free_now"], 100 * GB)
        self.assertEqual(entry["items"], [])
        self.assertEqual(self.notes, [])
        path = os.path.join(self.home, ".local/state/disk-tool/changes.jsonl")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        # it saved a scan, as `scan` does
        self.assertTrue(os.path.exists(os.path.join(self.home,
                                                    ".local/state/disk-tool/latest.json")))

    def test_first_run_alerts_when_free_space_is_already_low(self):
        self.free = 10 * GB
        rc, out = self.watch()
        self.assertEqual(rc, 3, out)
        self.assertIn("free space 10.0 GB is below 40.0 GB", out)
        self.assertEqual(len(self.notes), 1)
        self.assertTrue(self.log()[0]["baseline"])

    def test_watch_recovers_from_future_records_on_the_next_run(self):
        t = self.tool
        self.watch()
        now = t._now()
        for name, key in (("watched", "at_epoch"), ("latest", "scanned_at_epoch")):
            path = Path(t.state_dir(self.home)) / (name + ".json")
            data = json.loads(path.read_text())
            data[key] = now + 3650 * 86400
            path.write_text(json.dumps(data))
        self.write("work/data", 200 * KB)
        with patch.object(t, "_now", return_value=now):
            self.assertEqual(self.watch()[0], 0)
        self.assertEqual(len(self.log()), 2)
        self.assertEqual((self.log()[-1]["baseline"], self.log()[-1]["moves"]), (True, {}))
        self.assertEqual(t.load_ledger(self.home)["at_epoch"], now)
        self.assertEqual(t.latest_scan(self.home)["scanned_at_epoch"], now)

    def overlapping_watches(self, seconds):
        t = self.tool
        os.environ["XDG_STATE_HOME"] = self.outside
        self.watch()
        self.write("work/data", 200 * KB)
        with patch.object(t, "_now", return_value=t._now() + 2):
            first, _ = self.scan()
        epoch = first["scanned_at_epoch"] + seconds
        second = dict(first, scanned_at_epoch=epoch, scanned_at=t.iso(epoch))

        def finish_first(*args, **kwargs):
            with patch.object(t, "scan_home", return_value=first):
                self.assertEqual(self.watch("--max-item-growth-gb", "0")[0], 3)
            return second

        newest = max(epoch, first["scanned_at_epoch"])
        with patch.object(t, "scan_home", finish_first), patch.object(t, "_now", return_value=newest):
            rc, out = self.watch("--max-item-growth-gb", "0")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(t.latest_scan(self.home)["scanned_at_epoch"], newest)
        self.assertEqual(t.load_ledger(self.home)["at_epoch"], newest)
        return out

    def test_second_watch_uses_the_record_written_during_its_walk(self):
        self.overlapping_watches(1)
        _, first, second = self.tool.read_change_log(self.home)
        self.assertEqual(second["since_epoch"], first["at_epoch"])
        self.assertEqual(second["moves"], {})

    def test_older_watch_finishing_last_does_not_save_or_alert(self):
        self.assertIn("already", self.overlapping_watches(-1))
        self.assertEqual(len(self.tool.read_change_log(self.home)), 2)

    def test_watches_started_together_save_only_once(self):
        self.assertIn("already", self.overlapping_watches(0))
        self.assertEqual(len(self.tool.read_change_log(self.home)), 2)

    def test_watch_keeps_a_newer_manual_scan(self):
        self.watch()
        self.write("work/data", 200 * KB)
        earlier, _ = self.scan()
        self.run_tool("scan", "--json")
        latest = self.tool.latest_scan(self.home)
        with patch.object(self.tool, "scan_home", return_value=earlier), \
                patch.object(self.tool, "run_origin", return_value=("cron", None, None)):
            self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.tool.latest_scan(self.home), latest)
        self.assertEqual(self.log()[-1]["moves"]["~/work"], 200 * KB)
        coverage = self.tool.load_coverage(self.home, "cron")
        self.assertIsNotNone(coverage)
        self.assertEqual(coverage["at_epoch"], earlier["scanned_at_epoch"])

    def test_scan_and_watch_save_when_file_locks_are_unavailable(self):
        self.write("Downloads/file")
        for code in (errno.ENOTSUP, errno.EOPNOTSUPP):
            for command in (("scan", "--json"), ("watch", "--no-notify")):
                with self.subTest(code=code, command=command), patch.object(
                        self.tool.fcntl, "flock", side_effect=OSError(code, "unsupported")):
                    rc, out = self.run_tool(*command)
                    self.assertEqual(rc, 0, out)
                    self.assertIsNotNone(self.tool.latest_scan(self.home))
                    if command[0] == "watch":
                        self.assertEqual(self.tool.load_ledger(self.home)["at_epoch"],
                                         self.log()[-1]["at_epoch"])

    def test_scan_and_watch_do_not_ignore_other_lock_errors(self):
        with patch.object(self.tool.fcntl, "flock", side_effect=OSError(errno.EIO, "I/O error")):
            for command in (("scan", "--json"), ("watch", "--no-notify")):
                with self.subTest(command=command):
                    with self.assertRaises(OSError) as error:
                        self.run_tool(*command)
                    self.assertEqual(error.exception.errno, errno.EIO)
                    self.assertIsNone(self.tool.latest_scan(self.home))

    def test_new_baseline_after_a_manual_scan_is_not_the_first_watch(self):
        self.watch()
        for minimum in ("0", "200"):
            self.run_tool("scan", "--json")
            os.unlink(self.tool.ledger_path(self.home))
            rc, out = self.watch("--min-free-gb", minimum)
            self.assertIn(rc, (0, 3), out)
            for text in (out, self.watch("--log", "1")[1]):
                self.assertNotIn("first run", text.lower())
                self.assertIn("this version compares from this run on", text.lower())

    def test_damaged_records_are_reported_once_and_replaced(self):
        self.write("Downloads/a")
        self.watch()
        self.watch()
        state = Path(self.tool.state_dir(self.home))
        for name, bad in (("watched", "garbage"), ("watched", ""), ("watched", "{}"),
                          ("latest", "garbage"), ("previous", "[]"), ("first-seen", "null")):
            path = state / (name + ".json")
            path.write_text(bad)
            rc, out = self.watch()
            self.assertEqual(rc, 0, out)
            self.assertEqual(out.count(path.name), 1, out)
            self.assertIsInstance(json.loads(path.read_text()), dict)
        for name, key in (("latest", "disk"), ("previous", "items"),
                          ("first-seen", "items"), ("watched", "rows")):
            path = state / (name + ".json")
            data = json.loads(path.read_text())
            del data[key]
            path.write_text(json.dumps(data))
            rc, out = self.watch() if name == "watched" else self.run_tool("scan", "--json")
            self.assertEqual(rc, 0, out)
            self.assertEqual(out.count(path.name), 1, out)
            self.assertIn(key, json.loads(path.read_text()))

    def test_damaged_settings_stop_the_command(self):
        for path, args in ((self.tool.private_path(self.home), ("watch",)),
                           (self.tool.policy_path(self.home), ("policy", "show"))):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text("garbage")
            self.assertEqual(self.run_tool(*args)[0], 2)
            os.unlink(path)

    def test_sync_complete_json_before_replacement(self):
        path = Path(self.home) / "file.json"
        path.write_text("before")

        def sync(fd):
            self.assertEqual(path.read_text(), "before")
            self.assertEqual(os.fstat(fd).st_size, len(json.dumps({"a": 1}, indent=2) + "\n"))

        with patch.object(os, "fsync", side_effect=sync) as fsync:
            self.tool._write_json(str(path), {"a": 1})
        fsync.assert_called_once()

    def test_a_quiet_run_logs_the_changes_and_says_one_line(self):
        self.write("Downloads/a.dmg", 200 * KB)
        self.watch()
        self.write("Downloads/b.dmg", 200 * KB)
        self.free = 100 * GB - 1 * GB
        rc, out = self.watch()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("\n"), 1, out)
        self.assertIn("free 100.0 GB -> 99.0 GB (-1.0 GB)", out)
        self.assertIn("1 change logged. No alert.", out)
        entry = self.log()[-1]
        self.assertFalse(entry["baseline"])
        self.assertTrue(entry["compared"])
        self.assertEqual(entry["free_change"], -1 * GB)
        [row] = entry["items"]
        self.assertEqual((row["change"], row["path"], row["kind"]), ("grew", "~/Downloads", "user"))
        self.assertGreaterEqual(row["delta"], 200 * KB)
        self.assertEqual(self.notes, [])

    def test_alert_when_free_space_is_below_the_minimum(self):
        self.watch()
        self.free = 30 * GB
        rc, out = self.watch("--max-drop-gb", "1000")
        self.assertEqual(rc, 3, out)
        self.assertIn("ALERT", out)
        self.assertIn("free space 30.0 GB is below 40.0 GB", out)
        self.assertNotIn("dropped", out)
        self.assertEqual(len(self.notes), 1)
        rc, out = self.watch("--min-free-gb", "20")
        self.assertEqual(rc, 0, out)

    def test_alert_when_free_space_drops_too_fast(self):
        self.write("Downloads/a.dmg", 200 * KB)
        self.watch()
        self.write("Movies/film.mov", 300 * KB)
        self.free = 90 * GB
        rc, out = self.watch()
        self.assertEqual(rc, 3, out)
        self.assertIn("Free 100.0 GB -> 90.0 GB (-10.0 GB)", out)
        self.assertIn("free space dropped by 10.0 GB (more than 5.0 GB)", out)
        self.assertIn("Biggest causes:", out)
        self.assertIn("~/Movies  (user, new", out)
        entry = self.log()[-1]
        self.assertTrue(entry["alert"])
        self.assertEqual(len(entry["reasons"]), 1)
        title, message = self.notes[0]
        self.assertIn("disk", title)
        self.assertIn("100.0 GB -> 90.0 GB", message)
        self.assertIn("~/Movies", message)

    def test_alert_when_one_item_grows_too_much(self):
        self.write("Library/Caches/com.example/blob", 100 * KB)
        self.watch()
        self.write("Library/Caches/com.example/blob2", 600 * KB)
        rc, out = self.watch("--max-item-growth-gb", "0.0005")  # 500 KB
        self.assertEqual(rc, 3, out)
        self.assertIn("grew by", out)
        self.assertIn("(more than 500 KB)", out)
        self.assertNotIn("below", out)
        self.assertNotIn("dropped", out)
        rc, out = self.watch("--max-item-growth-gb", "0.0005")  # nothing grew since
        self.assertEqual(rc, 0, out)

    def test_a_new_item_counts_as_growth(self):
        self.watch()
        self.write("Downloads/huge.dmg", 600 * KB)
        rc, out = self.watch("--max-item-growth-gb", "0.0005")
        self.assertEqual(rc, 3, out)
        self.assertIn("~/Downloads appeared with", out)

    def test_a_removed_item_is_logged_as_gone(self):
        self.write("Downloads/a.dmg", 300 * KB)
        self.watch()
        shutil.rmtree(os.path.join(self.home, "Downloads"))
        rc, out = self.watch()
        self.assertEqual(rc, 0, out)
        [row] = self.log()[-1]["items"]
        self.assertEqual((row["change"], row["path"], row["bytes"]), ("gone", "~/Downloads", 0))
        self.assertLess(row["delta"], 0)

    def test_the_log_keeps_the_biggest_changes_only(self):
        self.tool.WATCH_LOG_TOP = 2
        self.watch()
        for i, size in enumerate((150, 400, 250)):
            self.write(f"stuff{i}/x", size * KB)
        self.watch()
        entry = self.log()[-1]
        self.assertEqual([r["path"] for r in entry["items"]], ["~/stuff1", "~/stuff2"])
        self.assertEqual(entry["items_total"], 3)

    def test_private_folders_are_one_row_in_the_log(self):
        self.write("Developer/Acme/secret-zebra/big.bin", 300 * KB)
        self.write("Developer/Acme/quokka.pdf", 200 * KB)
        rc, out = self.run_tool("private", "add", "~/Developer/Acme")
        self.assertEqual(rc, 0, out)
        self.watch()
        self.write("Developer/Acme/secret-zebra/bigger.bin", 400 * KB)
        rc, out = self.watch("--max-item-growth-gb", "0.0001")
        self.assertEqual(rc, 3, out)
        rc, history = self.watch("--log")
        with open(os.path.join(self.home, ".local/state/disk-tool/changes.jsonl")) as f:
            raw = f.read()
        for text, where in ((out, "alert"), (history, "--log"), (raw, "change log"),
                            (repr(self.notes), "notification")):
            self.assertNotIn("zebra", text, where)
            self.assertNotIn("quokka", text, where)
        row = next(r for r in self.log()[-1]["items"] if r["path"] == "~/Developer/Acme")
        self.assertEqual(row["kind"], "private")

    def test_making_a_folder_private_scrubs_the_log(self):
        self.write("Work/one.bin", 50 * KB)
        self.watch()
        self.write("Work/secret-zebra/x.bin", 600 * KB)
        self.write("Work/node_modules/dep/index.js", 10 * KB)
        self.write("Work/package.json", 10)
        self.watch("--max-item-growth-gb", "0.0001")
        rc, out = self.run_tool("private", "add", "~/Work")
        self.assertEqual(rc, 0, out)
        with open(os.path.join(self.home, ".local/state/disk-tool/changes.jsonl")) as f:
            raw = f.read()
        self.assertNotIn("Work/", raw)
        self.assertIn("~/Work", raw)  # the folder itself, with its total, stays

    def test_log_prints_the_history_in_plain_words(self):
        rc, out = self.watch("--log")
        self.assertEqual(rc, 1)
        self.assertIn("No change log yet", out)
        self.watch()
        self.write("Downloads/a.dmg", 300 * KB)
        self.free = 80 * GB
        self.watch()
        self.watch()
        rc, out = self.watch("--log")
        self.assertEqual(rc, 0, out)
        self.assertIn("the last 3 of 3 runs, newest first", out)
        self.assertIn("(first run: baseline)", out)
        self.assertIn("free 100.0 GB -> 80.0 GB (-20.0 GB)  ALERT: free space dropped by 20.0 GB",
                      out)
        self.assertIn("new", out)
        self.assertIn("~/Downloads  (user, now", out)
        self.assertIn("nothing changed by more than", out)
        lines = [line for line in out.splitlines() if line and not line.startswith(" ")]
        self.assertIn("free 80.0 GB -> 80.0 GB", lines[1])  # newest first
        rc, out = self.watch("--log", "1")
        self.assertIn("the last 1 of 3 runs", out)
        self.assertNotIn("baseline", out)
        self.assertEqual(len(self.log()), 3)  # --log does not scan

    def test_a_failing_notifier_does_not_change_the_exit_code(self):
        def broken(title, message):
            raise RuntimeError("no notification center")
        self.tool.notify = broken
        self.free = 5 * GB
        rc, out = self.watch()
        self.assertEqual(rc, 3, out)

    def test_no_notify_skips_the_notification(self):
        self.free = 5 * GB
        rc, out = self.watch("--no-notify")
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.notes, [])

    def watch_update(self, waiting, growth, assets=12 * GB, partial=False):
        t = self.tool
        original = t.scan_home

        def scan(*args, **kwargs):
            result = original(*args, **kwargs)
            result["disk"]["volumes"] = dict(Preboot=10 * GB + growth, System=14 * GB,
                                             Update=GB, Recovery=3 * GB)
            result["outside"] = dict(scanned=True, macos_update_waiting=waiting,
                                     local_snapshots=3 if waiting else 0,
                                     locations=[dict(path="/System/Library/AssetsV2", bytes=assets,
                                                     description="", partial=partial,
                                                     not_measured=int(partial), biggest_inside=[])])
            return result

        with patch.object(t, "scan_home", scan):
            return self.watch()

    def test_update_in_low_space_and_drop_alerts(self):
        for free, waiting, growth, expected in [
                (5, True, 0, "A macOS update waits for a restart."),
                (5, False, 0, None), (100, False, 0, None),
                (80, True, 20700000000, "A macOS update that waits for a restart takes 20.7 GB."),
                (35.8, True, 20740000000, "A macOS update that waits for a restart takes 20.7 GB."),
                (26.2, True, 20880000000, "A macOS update that waits for a restart takes 20.9 GB.")]:
            self.free = round(free * GB)
            rc, out = self.watch_update(waiting, growth)
            entry = self.log()[-1]
            self.assertNotIn("ignoring damaged", out)
            self.assertIs(entry["macos_update_waiting"], waiting)
            self.assertNotIn("macos_update_waiting", entry["boxes"])
            self.assertEqual(rc, 0 if free == 100 else 3, out)
            if rc == 3:
                self.assertNotIn("Start volume", out + self.notes[-1][1])
                for text in (out.splitlines()[0], self.notes[-1][1]):
                    if expected:
                        self.assertIn(expected, text)
                    else:
                        self.assertNotIn("macOS update", text)

    def check_update_after_partial_read(self, growth, expected):
        self.assertEqual(self.watch_update(False, 0, 5 * GB, partial=True)[0], 0)
        self.free = 30 * GB
        rc, out = self.watch_update(True, growth, 15 * GB)
        self.assertEqual(rc, 3, out)
        before, after = self.log()
        path = "/System/Library/AssetsV2"
        self.assertEqual(after["boxes"][path] - before["boxes"][path], 10 * GB)
        self.assertNotIn(path, after["moves"])
        self.assertEqual(after["moves"].get("volume:Preboot", 0), growth)
        for text in (out.splitlines()[0], self.notes[-1][1]):
            self.assertIn(expected, text)
        rc, out = self.run_tool("why", "--json")
        self.assertEqual(rc, 0, out)
        update, = [r for r in json.loads(out)["took"] if r["box"] == "macos-update"]
        self.assertEqual(update["size"], growth or None)

    def test_newly_read_assets_do_not_give_an_update_a_size(self):
        self.check_update_after_partial_read(0, "A macOS update waits for a restart.")

    def test_only_recorded_preboot_growth_counts_after_a_partial_read(self):
        self.check_update_after_partial_read(8 * GB, "A macOS update that waits for a restart takes 8.0 GB.")

    def test_negative_thresholds_are_refused_before_scanning(self):
        rc, out = self.watch("--max-drop-gb", "-1")
        self.assertEqual(rc, 2)
        self.assertIn("--max-drop-gb must be 0 or more", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local/state/disk-tool")))


class NotifyTest(HomeTestCase):
    """The real notify(), with a stand-in osascript on PATH: never the real one."""

    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(dir=self.tmp.name)
        old = os.environ.get("PATH")
        self.addCleanup(self._restore_env, "PATH", old)
        os.environ["PATH"] = self.bin

    def fake_osascript(self, exit_code):
        record = os.path.join(self.tmp.name, "args")
        path = os.path.join(self.bin, "osascript")
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\nexit {exit_code}\n')
        os.chmod(path, 0o755)
        return record

    def test_missing_osascript_is_not_an_error(self):
        self.assertFalse(self.tool.notify("t", "m"))

    def test_a_failing_osascript_is_not_an_error(self):
        record = self.fake_osascript(1)
        self.assertFalse(self.tool.notify('disk "tool"', "Free 5 GB."))
        with open(record) as f:
            args = f.read()
        self.assertIn("-e", args)
        self.assertIn('display notification "Free 5 GB." with title "disk \\"tool\\""', args)

    def test_a_working_osascript_reports_success(self):
        self.fake_osascript(0)
        self.assertTrue(self.tool.notify("t", "m"))
