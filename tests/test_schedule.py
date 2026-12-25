"""schedule: the tool writes its own crontab lines, only with --yes, and never touches
other lines. Every test uses fake programs (crontab, launchctl,
codesign, cc) and temporary folders; the real ones are never run."""

import hashlib
import json
import os
import plistlib
import shlex
import shutil
import stat
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from helpers import TOOL, HomeTestCase

ENV = "DISK_TOOL_CRONTAB"
HAND_LINE = "0 10 * * * /Users/someone/.local/share/disk-tool/bin/disk-tool watch >/dev/null 2>&1"
OTHER = ["MAILTO=\"\"", "# my own jobs", "*/5 * * * * /usr/local/bin/backup --quiet",
         "", "30 2 * * 1 echo disk-tool watch is not this line"]

FAKE = """#!/bin/sh
echo "$*" >> {calls}
case "$1" in
  -l) if [ -f {file} ]; then cat {file}; else echo "crontab: no crontab for test" >&2; exit 1; fi ;;
  -) cat > {file} ;;
  *) echo "unexpected: $*" >&2; exit 64 ;;
esac
"""

# launchd as one file per loaded label
FAKE_LAUNCHCTL = """#!/bin/sh
echo "launchctl $*" >> {log}
case "$1" in
  print) [ -f {dir}/"${{2##*/}}" ] || exit 113 ;;
  bootstrap) name=$(basename "$3" .plist)
    [ ! -f {dir}/"$name" ] || exit 5
    : > {dir}/"$name" ;;
  bootout) rm {dir}/"${{2##*/}}" ;;
  *) exit 64 ;;
esac
"""
FAKE_CODESIGN = """#!/bin/sh
echo "codesign $*" >> {log}
"""
FAKE_CC = """#!/bin/sh
echo "cc $*" >> {log}
[ "$2" = "-o" ] && echo built > "$3" && chmod +x "$3"
"""
FAIL = """#!/bin/sh
echo "no luck" >&2
exit 1
"""


class ScheduleBytesTest(HomeTestCase):
    def test_updating_the_tool_keeps_existing_schedules_and_app(self):
        # Fixed paths so only changes to the generated files affect the fingerprints.
        t, home = self.tool, "/example/home"
        t.__file__ = "/example/bin/disk-tool"
        args = SimpleNamespace(home_given=False)
        files = [t.launcher_source(home, args).encode(), plistlib.dumps(t.app_info())]
        for job in (("watch", 0, 10, None), ("clean", 0, 11, 0)):
            files.append(t.agent_plist(home, *job) + t.cron_line(home, args, [], *job).encode())
        self.assertEqual([hashlib.sha256(data).hexdigest() for data in files], [
            "d84298b83f868f419650db1ff828e98173f27a1292916e06440f17193d2c3ff0",
            "a6222a289343acd91c98e8ce521fabc547b9a808a477ef7b88ee14771102532f",
            "d72c9459a6beccf8d7218365c05b89a6bcbb48a4d1c1e2a57a8bc0ea9efe8403",
            "4fb52c78b9516aa3c0e21407448d277d632e7f9fba8e0c874982ae93925b7807",
        ])


class ScheduleCase(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.file = os.path.join(self.tmp.name, "crontab.txt")
        self.calls = os.path.join(self.tmp.name, "crontab-calls.txt")
        fake = os.path.join(self.tmp.name, "fake-crontab")
        with open(fake, "w") as f:
            f.write(FAKE.format(file=shlex.quote(self.file), calls=shlex.quote(self.calls)))
        os.chmod(fake, stat.S_IRWXU)
        os.environ[ENV] = fake  # HomeTestCase puts the old values back
        self.bin = self.tmp.name
        self.agents = os.path.join(self.tmp.name, "agents")
        self.apps = os.path.join(self.tmp.name, "apps")
        self.loaded = os.path.join(self.tmp.name, "loaded")
        self.log_file = os.path.join(self.tmp.name, "calls.txt")
        os.makedirs(self.loaded)
        os.environ["DISK_TOOL_LAUNCH_AGENTS"] = self.agents
        os.environ["DISK_TOOL_APPLICATIONS"] = self.apps
        self.fake("launchctl", FAKE_LAUNCHCTL)
        self.fake("codesign", FAKE_CODESIGN)
        self.fake("cc", FAKE_CC)

    def fake(self, name, text):
        path = os.path.join(self.bin, "fake-" + name)
        with open(path, "w") as f:
            f.write(text.format(dir=shlex.quote(self.loaded), log=shlex.quote(self.log_file)))
        os.chmod(path, stat.S_IRWXU)
        os.environ["DISK_TOOL_" + name.upper()] = path

    def program_calls(self):
        """Calls of the fakes, without the read-only ones."""
        if not os.path.exists(self.log_file):
            return []
        with open(self.log_file) as f:
            return [line.strip() for line in f
                    if "print" not in line.split()[:2] and "--verify" not in line]

    def crontab(self, lines=None):
        if lines is not None:
            with open(self.file, "w") as f:
                f.write("".join(line + "\n" for line in lines))
        if not os.path.exists(self.file):
            return None
        with open(self.file) as f:
            return f.read().splitlines()

    def writes(self):
        if not os.path.exists(self.calls):
            return 0
        with open(self.calls) as f:
            return sum(1 for line in f if line.strip() == "-")

    def ours(self):
        return [line for line in self.crontab() or [] if line.endswith(self.tool.SCHEDULE_TAG)]


class CronTest(ScheduleCase):
    def test_a_line_in_another_encoding_stays_as_it_is(self):
        line = b"0 1 * * * /backup/caf\xe9\n"
        with open(self.file, "wb") as f:
            f.write(line)
        for command, count in (("on", 2), ("off", 1)):
            rc, out = self.run_tool("schedule", command, "--yes")
            self.assertEqual(rc, 0, out)
            with open(self.file, "rb") as f:
                lines = f.read().splitlines(keepends=True)
            self.assertEqual((lines[0], len(lines)), (line, count))

    def test_a_fingerprint_of_a_line_in_another_encoding(self):
        with open(self.file, "wb") as f:
            f.write(b"0 1 * * * /caf\xe9/bin/disk-tool watch\n")
        self.assertRegex(self.tool.schedule_config(self.home, "cron"), r"\A[0-9a-f]{64}\Z")

    def test_show_reads_only(self):
        rc, out = self.run_tool("schedule", "show")
        self.assertEqual(rc, 0, out)
        self.assertIn("Nothing scheduled by disk-tool", out)
        self.assertEqual(self.writes(), 0)
        self.assertIsNone(self.crontab())

    def test_on_without_yes_prints_the_plan_and_changes_nothing(self):
        self.crontab(OTHER)
        rc, out = self.run_tool("schedule", "on")
        self.assertEqual(rc, 0, out)
        self.assertIn("every day at 10:00: `disk-tool watch`", out)
        self.assertIn(f"0 10 * * * {shlex.quote(os.path.realpath(TOOL))} watch", out)
        self.assertIn("Nothing changed. To do it: disk-tool schedule on --home", out)
        self.assertIn("add /usr/sbin/cron", out)
        self.assertEqual(self.writes(), 0)
        self.assertEqual(self.crontab(), OTHER)

    def test_a_scheduled_run_may_take_an_hour(self):
        self.run_tool("policy", "init")
        self.assertIn("each look at the disk stops after 60 min at most",
                      self.run_tool("schedule", "on", "--clean", "daily")[1])
        self.run_tool("scan")
        limits = []

        def stop(*args, **_more):
            limits.append(next(a for a in args if type(a) in (int, float)))
            raise self.tool.PolicyError("seen")
        for by, limit in (("terminal", 600), ("cron", 3600), ("launchd", 3600)):
            with patch.dict(os.environ, {"DISK_TOOL_RUN_BY": by}):
                self.run_tool("clean")  # a list for --apply
            with patch.object(self.tool, "scan_home", stop), \
                    patch.object(self.tool, "build_plan", stop), \
                    patch.dict(os.environ, {"DISK_TOOL_RUN_BY": by}):
                for args in (("scan",), ("watch",), ("clean",), ("clean", "--apply")):
                    self.run_tool(*args)
                    self.run_tool(*args, "--time-limit", "7")
            self.assertEqual(limits, [limit, 7] * 4, by)
            limits.clear()

    def test_on_yes_installs_keeps_other_lines_and_is_idempotent(self):
        self.crontab(OTHER)
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("Done; the crontab reads back as planned.", out)
        self.assertIn("System Settings > Privacy & Security > Full Disk Access, add "
                      "/usr/sbin/cron", out)
        self.assertIn("gives it to every line in every crontab", out)
        lines = self.crontab()
        self.assertEqual(lines[:len(OTHER)], OTHER)  # untouched, in order
        [line] = self.ours()
        self.assertTrue(line.startswith(f"0 10 * * * {shlex.quote(os.path.realpath(TOOL))} "
                                        "watch --home "), line)
        self.assertIn(">/dev/null 2>&1 # disk-tool schedule", line)
        rc, out = self.run_tool("schedule", "on", "--yes")  # again: nothing to do
        self.assertIn("Already so; nothing to change.", out)
        self.assertEqual(self.writes(), 1)
        rc, out = self.run_tool("schedule", "on", "--watch-at", "07:30", "--yes")
        self.assertEqual(rc, 0, out)
        [line] = self.ours()
        self.assertTrue(line.startswith("30 7 * * * "), line)
        self.assertEqual(self.crontab()[:len(OTHER)], OTHER)
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("every day at 07:30: watch", out)
        self.assertIn(f"({len(OTHER)} other lines there are not disk-tool's)", out)

    def test_weekly_clean_needs_a_policy_and_chains_its_steps(self):
        rc, out = self.run_tool("schedule", "on", "--clean", "weekly", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("no policy is saved", out)
        self.assertEqual(self.writes(), 0)
        self.run_tool("policy", "init")
        rc, out = self.run_tool("schedule", "on", "--clean", "weekly", "--clean-day", "sat",
                                "--clean-at", "23:05", "--yes")
        self.assertEqual(rc, 0, out)
        watch, clean = self.ours()
        tool = shlex.quote(os.path.realpath(TOOL))
        home = shlex.quote(self.home)
        self.assertEqual(clean, f"5 23 * * 6 {tool} scan --home {home} >/dev/null 2>&1 && "
                                f"{tool} clean --home {home} >/dev/null 2>&1 && "
                                f"{tool} clean --apply --home {home} >/dev/null 2>&1 "
                                "# disk-tool schedule")
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("every Saturday at 23:05: scan, clean dry run, clean --apply", out)
        rc, out = self.run_tool("schedule", "on")  # rerun without --clean: says it goes
        self.assertIn("no scheduled clean (removes the one there now)", out)
        self.assertIn("removes: " + clean, out)

    def test_a_daily_clean(self):
        self.crontab(OTHER)
        self.run_tool("policy", "init")
        self.run_tool("schedule", "on", "--clean", "weekly", "--yes")
        weekly = self.ours()
        rc, out = self.run_tool("schedule", "on", "--clean", "daily")
        self.assertEqual(rc, 0, out)
        self.assertIn("every day at 11:00: scan, then the clean dry run", out)
        self.assertNotIn("no scheduled clean", out)
        rc, out = self.run_tool("schedule", "on", "--clean", "daily", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("every day at 11:00: scan, clean dry run, clean --apply", out)
        watch, clean = self.ours()  # the weekly line is replaced, not kept next to it
        self.assertEqual(watch, weekly[0])
        self.assertEqual(clean, weekly[1].replace("0 11 * * 0 ", "0 11 * * * ", 1))
        self.assertEqual(self.crontab()[:len(OTHER)], OTHER)
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("every day at 11:00: scan, clean dry run, clean --apply", out)
        self.run_tool("schedule", "on", "--clean", "daily", "--clean-at", "23:05", "--yes")
        self.assertTrue(self.ours()[1].startswith("5 23 * * * "))

    def test_a_daily_clean_needs_a_policy_and_takes_no_day(self):
        rc, out = self.run_tool("schedule", "on", "--clean", "daily", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("no policy is saved", out)
        self.run_tool("policy", "init")
        for via in ("cron", "launchd"):
            for day in ("sat", "sun"):  # also the day that is the default for weekly
                rc, out = self.run_tool("schedule", "on", "--via", via, "--clean", "daily",
                                        "--clean-day", day, "--yes")
                self.assertEqual(rc, 2, out)
                self.assertEqual(out, "disk-tool: --clean daily runs every day, so it takes "
                                      "no --clean-day.\n")
        self.assertEqual(self.writes(), 0)
        self.assertEqual(self.program_calls(), [])

    def test_off_removes_only_its_own_lines(self):
        self.crontab(OTHER)
        self.run_tool("schedule", "on", "--yes")
        rc, out = self.run_tool("schedule", "off")
        self.assertIn("Nothing changed. To do it: disk-tool schedule off", out)
        self.assertEqual(len(self.ours()), 1)
        rc, out = self.run_tool("schedule", "off", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.crontab(), OTHER)
        rc, out = self.run_tool("schedule", "off", "--yes")
        self.assertIn("nothing to change", out)

    def test_a_line_added_by_hand_is_replaced_not_doubled(self):
        self.crontab(OTHER[:3] + [HAND_LINE])
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("(added by hand; `schedule on` replaces it)", out)
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("removes: " + HAND_LINE, out)
        lines = self.crontab()
        self.assertNotIn(HAND_LINE, lines)
        self.assertEqual(lines[:3], OTHER[:3])
        self.assertEqual(len([line for line in lines if " watch" in line]), 1)
        self.crontab(OTHER[:3] + ["# " + HAND_LINE])  # commented out: not ours
        self.run_tool("schedule", "off", "--yes")
        self.assertEqual(self.crontab(), OTHER[:3] + ["# " + HAND_LINE])

    def test_the_printed_command_does_only_the_plan_that_was_shown(self):
        self.crontab(OTHER)
        rc, out = self.run_tool("schedule", "on")
        command = out.split("To do it: disk-tool ")[1].splitlines()[0]
        argv = shlex.split(command)
        self.assertEqual(argv[-3:-1], ["--yes", "--plan"])
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")  # meanwhile
        self.assertEqual(rc, 0, out)
        rc, out = self.run_tool(*argv)
        self.assertEqual(rc, 1, out)
        self.assertIn("This is not the plan you confirmed", out)
        self.assertEqual(self.crontab(), OTHER)  # the launchd schedule was not removed
        self.assertEqual(len(os.listdir(self.loaded)), 1)
        command = out.split("To do it: disk-tool ")[1].splitlines()[0]
        self.assertEqual(command.count("--plan"), 1)
        rc, out = self.run_tool(*shlex.split(command))  # the plan shown just now
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.ours()), 1)
        self.assertEqual(os.listdir(self.loaded), [])

    def test_bad_times_are_refused_before_anything_changes(self):
        for value in ("25:00", "7", "10:60", "ten"):
            rc, out = self.run_tool("schedule", "on", "--watch-at", value, "--yes")
            self.assertEqual(rc, 2, value)
            self.assertIn("is not a time", out)
        self.assertEqual(self.writes(), 0)

    def test_without_the_fake_it_refuses_another_home(self):
        os.environ.pop(ENV)
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("does not take --home", out)
        self.assertFalse(os.path.exists(self.calls))


class LaunchdTest(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.app = os.path.join(self.apps, "Disk Tool.app")
        self.launcher = os.path.join(self.app, "Contents/MacOS/disk-tool-launcher")

    def plist(self, job):
        with open(self.tool.agent_path(self.home, job), "rb") as f:
            return plistlib.load(f)

    def on(self, *more):
        rc, out = self.run_tool("schedule", "on", *(more if "--via" in more else
                                                  ("--via", "launchd") + more), "--yes")
        self.assertEqual(rc, 0, out)
        return out

    def test_the_plan_changes_nothing(self):
        rc, out = self.run_tool("schedule", "on", "--via", "launchd")
        self.assertEqual(rc, 0, out)
        path = self.tool.agent_path(self.home, "watch")
        for text in ("Plan for launchd:", f"builds: {self.app}", f"writes {path}",
                     f"launchctl bootstrap gui/{os.getuid()} {shlex.quote(path)}",
                     "every day at 10:00", "Nothing changed. To do it: disk-tool schedule on",
                     f"press +, choose {self.app}",
                     "a program that already runs as you"):
            self.assertIn(text, out)
        self.assertEqual(self.program_calls(), [])
        self.assertFalse(os.path.exists(self.apps))
        self.assertFalse(os.path.exists(self.agents))
        self.assertEqual(self.writes(), 0)

    def test_without_via_it_is_cron_and_builds_nothing(self):
        self.crontab(OTHER)
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.crontab()[:len(OTHER)], OTHER)
        self.assertEqual(len(self.ours()), 1)
        self.assertEqual(self.program_calls(), [])
        self.assertFalse(os.path.exists(self.apps))
        self.assertFalse(os.path.exists(self.agents))

    def test_yes_builds_loads_and_is_idempotent(self):
        self.run_tool("policy", "init")
        out = self.on("--clean", "weekly", "--clean-day", "sat", "--clean-at", "23:05")
        self.assertIn("Done; launchd has the agents.", out)
        self.assertIn("schedule check", out)
        watch, clean = self.plist("watch"), self.plist("clean")
        self.assertEqual(watch["ProgramArguments"], [self.launcher, "watch"])
        self.assertEqual(watch["StartCalendarInterval"], {"Hour": 10, "Minute": 0})
        self.assertEqual(clean["ProgramArguments"], [self.launcher, "clean"])
        self.assertEqual(clean["StartCalendarInterval"],
                         {"Hour": 23, "Minute": 5, "Weekday": 6})
        self.assertNotIn("RunAtLoad", watch)
        with open(os.path.join(self.app, "Contents/Info.plist"), "rb") as f:
            info = plistlib.load(f)
        self.assertEqual(info["CFBundleIdentifier"], watch["AssociatedBundleIdentifiers"])
        self.assertEqual(info["CFBundleExecutable"], os.path.basename(self.launcher))
        self.assertEqual(sorted(os.listdir(self.loaded)),
                         ["io.github.dimabalony.disk-tool.clean",
                          "io.github.dimabalony.disk-tool.watch"])
        self.assertEqual(os.listdir(self.apps), ["Disk Tool.app"])  # no build folder left
        self.assertEqual(self.writes(), 0)
        before = self.program_calls()
        self.assertTrue(any("--options runtime" in c for c in before), before)
        out = self.on("--clean", "weekly", "--clean-day", "sat", "--clean-at", "23:05")
        self.assertIn("Already so; nothing to change.", out)
        self.assertEqual(self.program_calls(), before)
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("every day at 10:00: watch", out)
        self.assertIn("every Saturday at 23:05: scan, clean dry run, clean --apply", out)
        self.assertNotIn("NOT loaded", out)

    def test_a_new_time_keeps_the_app_so_its_access_stays(self):
        self.on()
        self.tool.VERSION = "9.9"
        out = self.on("--watch-at", "07:30")
        self.assertIn("(unchanged, so its Full Disk Access stays)", out)
        self.assertEqual(sum(c.startswith("cc ") for c in self.program_calls()), 1)
        self.assertEqual(self.plist("watch")["StartCalendarInterval"], {"Hour": 7, "Minute": 30})

    def test_a_changed_app_is_rebuilt_and_says_to_add_it_again(self):
        self.on()
        with open(os.path.join(self.app, "Contents/Resources/launcher.c"), "a") as f:
            f.write("/* changed */")
        out = self.on()
        self.assertIn("builds again", out)
        self.assertIn("remove it (-) and add it again", out)

    def test_the_launcher_runs_only_fixed_steps_in_order(self):
        args = self.tool.argparse.Namespace(home_given=False)
        source = self.tool.launcher_source(self.home, args)
        self.assertNotIn("@", source)
        clean = source[source.index("clean_steps[][8]"):].split("};")[0]
        self.assertLess(clean.index('"scan", NULL'), clean.index('"clean", NULL'))
        self.assertLess(clean.index('"clean", NULL'), clean.index('"clean", "--apply", NULL'))
        self.assertIn("code == 0; i++", source)  # each only if the one before worked
        self.assertNotIn("execv", source)  # it must stay the responsible process
        self.assertEqual(self.tool._c_string('a"b\\\n'), '"a\\042b\\134\\012"')

    def app_files(self):
        """Every folder and file of the app: which one it is, when written, its bytes."""
        found = {}
        for root, dirs, files in os.walk(self.app):
            for path in [root] + [os.path.join(root, name) for name in files]:
                st = os.stat(path)
                found[path] = (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_mode,
                               None if path == root else self.tool._read_bytes(path))
        return found

    def test_another_rhythm_of_the_clean_keeps_the_very_same_app(self):
        self.run_tool("policy", "init")
        self.on("--clean", "weekly")
        app, watch = self.app_files(), self.plist("watch")
        self.assertEqual(len(app), 7)  # 4 folders, 3 files
        for more, at, words in (
                (["daily"], {"Hour": 11, "Minute": 0}, "every day at 11:00"),
                (["daily", "--clean-at", "12:30"], {"Hour": 12, "Minute": 30},
                 "every day at 12:30"),
                (["weekly"], {"Hour": 11, "Minute": 0, "Weekday": 0}, "every Sunday at 11:00")):
            before = len(self.program_calls())
            rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--clean", *more)
            self.assertIn(f"keeps: {self.app} (unchanged, so its Full Disk Access stays)", out)
            self.assertIn(words + ": scan, then the clean dry run", out)
            out = self.on("--clean", *more)
            self.assertNotIn("new build", out)
            self.assertEqual(self.app_files(), app)
            self.assertEqual(self.plist("clean")["StartCalendarInterval"], at)
            self.assertEqual(self.plist("watch"), watch)
            calls = self.program_calls()[before:]  # only the clean's agent, no cc or codesign
            self.assertEqual([c.split()[:2] for c in calls],
                             [["launchctl", "bootout"], ["launchctl", "bootstrap"]])
            self.assertTrue(all("disk-tool.clean" in c for c in calls), calls)
            rc, out = self.run_tool("schedule", "show")
            self.assertIn(words + ": scan, clean dry run, clean --apply", out)

    def test_weekly_clean_needs_a_policy(self):
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--clean", "weekly",
                                "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("no policy is saved", out)
        self.assertEqual(self.program_calls(), [])

    def test_switching_never_leaves_both(self):
        self.crontab(OTHER + [HAND_LINE])
        out = self.on()
        self.assertIn("removes: " + HAND_LINE, out)
        self.assertEqual(self.crontab(), OTHER)
        self.assertEqual(len(os.listdir(self.loaded)), 1)
        out = self.on("--via", "cron")
        self.assertEqual(os.listdir(self.loaded), [])
        self.assertEqual(os.listdir(self.agents), [])
        self.assertFalse(os.path.exists(self.app))
        self.assertEqual(len(self.ours()), 1)
        self.assertEqual(self.crontab()[:len(OTHER)], OTHER)
        self.assertIn("still listed under", out)

    def test_dropping_the_clean_removes_its_agent(self):
        self.run_tool("policy", "init")
        self.on("--clean", "weekly")
        out = self.on()
        self.assertIn("no scheduled clean (removes the one there now)", out)
        self.assertEqual(os.listdir(self.loaded), ["io.github.dimabalony.disk-tool.watch"])
        self.assertEqual(len(os.listdir(self.agents)), 1)

    def test_off_removes_only_its_own(self):
        self.crontab(OTHER)
        self.on()
        for path in (os.path.join(self.agents, "com.example.other.plist"),
                     os.path.join(self.loaded, "com.example.other"),
                     os.path.join(self.apps, "Other.app")):
            open(path, "w").close()
        rc, out = self.run_tool("schedule", "off")
        self.assertIn("Nothing changed. To do it", out)
        self.assertTrue(os.path.exists(self.app))
        rc, out = self.run_tool("schedule", "off", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(os.listdir(self.agents), ["com.example.other.plist"])
        self.assertEqual(os.listdir(self.loaded), ["com.example.other"])
        self.assertEqual(os.listdir(self.apps), ["Other.app"])
        self.assertEqual(self.crontab(), OTHER)
        self.assertEqual(self.writes(), 0)

    def test_an_app_it_did_not_make_is_left_alone(self):
        os.makedirs(self.app)
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("move it away first", out)
        rc, out = self.run_tool("schedule", "off", "--yes")
        self.assertTrue(os.path.isdir(self.app))
        self.assertEqual(self.program_calls(), [])

    def test_a_failed_build_changes_nothing(self):
        self.crontab(OTHER + [HAND_LINE])
        for name in ("cc", "codesign"):
            self.fake("cc", FAKE_CC)
            self.fake("codesign", FAKE_CODESIGN)
            self.fake(name, FAIL)
            rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
            self.assertEqual(rc, 2, out)
            self.assertIn("no luck", out)
            self.assertEqual(os.listdir(self.apps), [])
            self.assertFalse(os.path.exists(self.agents))
            self.assertEqual(self.crontab(), OTHER + [HAND_LINE])

    def everything(self):
        """The crontab, the agents and the app, with the launcher's inode: the same build."""
        files = {}
        for top in (self.agents, self.apps):
            for root, _dirs, names in os.walk(top):
                for name in names:
                    path = os.path.join(root, name)
                    with open(path, "rb") as f:
                        files[path] = (os.stat(path).st_ino if top == self.apps else 0, f.read())
        return self.crontab(), sorted(os.listdir(self.loaded)), files

    def failing_crontab(self, how):
        """A crontab program whose first write fails ('refuse') or does not stick ('lose')."""
        once = os.path.join(self.tmp.name, "crontab-failed")
        path = os.path.join(self.tmp.name, "bad-crontab")
        lost = "echo refused >&2; exit 1" if how == "refuse" else "cat > /dev/null; exit 0"
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\nif [ \"$1\" = - ] && [ ! -f {shlex.quote(once)} ]; then\n"
                    f"  : > {shlex.quote(once)}; {lost}\nfi\n"
                    f"exec {shlex.quote(os.environ[ENV])} \"$@\"\n")
        os.chmod(path, stat.S_IRWXU)
        if os.path.exists(once):
            os.unlink(once)
        return path

    def test_a_failed_switch_puts_everything_back(self):
        good = os.environ[ENV]
        for start, target in (("cron", "launchd"), ("launchd", "cron")):
            self.crontab(OTHER)
            self.on("--via", start)
            before = self.everything()
            for how in ("refuse", "lose"):
                os.environ[ENV] = good
                os.environ[ENV] = self.failing_crontab(how)
                rc, out = self.run_tool("schedule", "on", "--via", target, "--yes")
                self.assertEqual(rc, 2, out)
                self.assertIn("Everything is as it was before", out)
                self.assertEqual(self.everything(), before, (start, how))
            os.environ[ENV] = good

    def test_agents_that_cannot_be_removed_bring_the_crontab_back(self):
        self.tool.BOOTOUT_WAIT = 0.1
        self.crontab(OTHER)
        self.on()
        before = self.everything()
        self.fake("launchctl", FAKE_LAUNCHCTL.replace('bootout) rm {dir}/"${{2##*/}}" ;;',
                                                      "bootout) exit 5 ;;"))
        for argv in (("on", "--via", "cron"), ("off",)):
            rc, out = self.run_tool("schedule", *argv, "--yes")
            self.assertEqual(rc, 2, out)
            self.assertIn("did not let go", out)
            self.assertIn("Everything is as it was before", out)
            self.assertEqual(self.everything(), before)

    def test_a_refused_new_time_keeps_the_old_agent_running(self):
        self.on()
        before = self.everything()
        once = shlex.quote(os.path.join(self.tmp.name, "boot-failed"))
        self.fake("launchctl", FAKE_LAUNCHCTL.replace(
            "  bootstrap) ", f"  bootstrap) [ -f {once} ] || {{{{ : > {once}; exit 5; }}}}; "))
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--watch-at", "07:30",
                                "--yes")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.everything(), before)

    def test_control_c_puts_everything_back_too(self):
        self.crontab(OTHER)
        self.on()
        before = self.everything()
        real = self.tool.write_crontab

        def interrupted(lines):
            self.tool.write_crontab = real
            real(lines)
            raise KeyboardInterrupt
        self.tool.write_crontab = interrupted
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("disk-tool: stopped", out)
        self.assertEqual(self.everything(), before)

    def test_a_failure_before_the_crontab_leaves_the_crontab_alone(self):
        self.crontab(OTHER)
        self.fake("cc", f"#!/bin/sh\necho '# added meanwhile' >> {shlex.quote(self.file)}\n"
                        "exit 1\n")
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.crontab(), OTHER + ["# added meanwhile"])
        self.assertEqual(self.writes(), 0)

    def test_a_crontab_changed_during_the_build_is_not_overwritten(self):
        self.crontab(OTHER + [HAND_LINE])
        self.fake("cc", FAKE_CC + f"echo '# added meanwhile' >> {shlex.quote(self.file)}\n")
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("the crontab changed", out)
        self.assertIn("Everything is as it was before", out)
        self.assertEqual(self.crontab(), OTHER + [HAND_LINE, "# added meanwhile"])
        self.assertEqual(self.writes(), 0)
        self.assertEqual(os.listdir(self.apps), [])
        self.assertEqual(os.listdir(self.loaded), [])

    def test_undoing_keeps_a_crontab_line_added_meanwhile(self):
        self.crontab(OTHER)
        self.on("--via", "cron")
        before = self.crontab()
        self.fake("launchctl", FAKE_LAUNCHCTL.replace(
            "  bootstrap) ",
            f"  bootstrap) echo '# added meanwhile' >> {shlex.quote(self.file)}; exit 5; "))
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.crontab(), before + ["# added meanwhile"])
        self.assertEqual(os.listdir(self.loaded), [])
        self.assertEqual(os.listdir(self.apps), [])

    def test_a_crontab_that_cannot_be_read_back_is_still_put_back(self):
        self.crontab(OTHER)
        self.on()
        broken = os.path.join(self.tmp.name, "unreadable-crontab")
        with open(broken, "w") as f:  # writes work; every read after the first write fails
            f.write(f"#!/bin/sh\nif [ \"$1\" = -l ] && [ -f {shlex.quote(broken + '.wrote')} ]"
                    "; then echo 'cannot read' >&2; exit 1; fi\n"
                    f"[ \"$1\" = - ] && : > {shlex.quote(broken + '.wrote')}\n"
                    f"exec {shlex.quote(os.environ[ENV])} \"$@\"\n")
        os.chmod(broken, stat.S_IRWXU)
        os.environ[ENV] = broken
        rc, out = self.run_tool("schedule", "on", "--via", "cron", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.crontab(), OTHER)  # no cron line next to the agent
        # it cannot see that the cron line went, so launchd stays off: never both
        self.assertEqual(os.listdir(self.loaded), [])
        self.assertIn("launchd was not turned back on", out)

    def test_undo_turns_launchd_back_on_only_when_cron_went_off(self):
        self.crontab(OTHER)
        self.on()
        real = os.environ[ENV]
        count = os.path.join(self.tmp.name, "crontab-writes")
        flaky = os.path.join(self.tmp.name, "flaky-crontab")
        with open(flaky, "w") as f:  # the first write goes in but reads back with one
            f.write("#!/bin/sh\n"     # line more; every later write is refused
                    f"if [ \"$1\" = - ]; then\n"
                    f"  if [ -f {shlex.quote(count)} ]; then echo refused >&2; exit 1; fi\n"
                    f"  : > {shlex.quote(count)}\n"
                    f"elif [ \"$1\" = -l ] && [ -f {shlex.quote(count)} ]; then\n"
                    f"  {shlex.quote(real)} -l; echo '# x'; exit 0\n"
                    "fi\n"
                    f"exec {shlex.quote(real)} \"$@\"\n")
        os.chmod(flaky, stat.S_IRWXU)
        os.environ[ENV] = flaky
        rc, out = self.run_tool("schedule", "on", "--via", "cron", "--yes")
        os.environ[ENV] = real
        self.assertEqual(rc, 2, out)
        self.assertIn("Could not put everything back", out)
        self.assertIn("launchd was not turned back on", out)
        self.assertEqual(len(self.ours()), 1)  # cron could not be turned off again...
        self.assertEqual(os.listdir(self.loaded), [])  # ...so launchd stays off

    def test_undo_turns_cron_back_on_only_when_launchd_went_off(self):
        self.tool.BOOTOUT_WAIT = 0.1
        self.crontab(OTHER)
        self.on("--via", "cron")
        loaded = 'bootstrap) name=$(basename "$3" .plist)'
        self.fake("launchctl", FAKE_LAUNCHCTL  # loads, but says it failed; never unloads
                  .replace(": > {dir}/\"$name\" ;;", ": > {dir}/\"$name\"; exit 5 ;;")
                  .replace('bootout) rm {dir}/"${{2##*/}}" ;;', "bootout) exit 5 ;;"))
        self.assertIn(loaded, FAKE_LAUNCHCTL)
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("Could not put everything back", out)
        self.assertIn("cron was not turned back on", out)
        self.assertEqual(os.listdir(self.loaded), ["io.github.dimabalony.disk-tool.watch"])
        self.assertEqual(self.ours(), [])  # launchd could not be turned off: cron stays off
        self.assertEqual(self.crontab(), OTHER)

    def test_a_switch_never_has_both_on_at_once(self):
        both = []
        real_write, real_load = self.tool.write_crontab, self.tool._load

        def write(lines):
            if any(line.endswith(self.tool.SCHEDULE_TAG) for line in lines) and \
                    os.listdir(self.loaded):
                both.append("cron line written while an agent is loaded")
            real_write(lines)

        def load(home, job):
            if self.ours():
                both.append(f"{job} loaded while the crontab has a line")
            real_load(home, job)
        self.tool.write_crontab, self.tool._load = write, load
        self.crontab(OTHER)
        for via in ("cron", "launchd", "cron", "launchd"):
            self.on("--via", via)
        self.assertEqual(both, [])

    def test_a_loaded_agent_without_its_file_is_not_replaced(self):
        self.on()
        os.unlink(self.tool.agent_path(self.home, "watch"))
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--watch-at", "07:30",
                                "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("loaded, but its file", out)
        self.assertEqual(os.listdir(self.loaded), ["io.github.dimabalony.disk-tool.watch"])
        self.assertFalse(os.path.exists(self.tool.agent_path(self.home, "watch")))
        rc, out = self.run_tool("schedule", "off", "--yes")  # the way out still works
        self.assertEqual(rc, 0, out)
        self.assertEqual(os.listdir(self.loaded), [])

    def test_a_stop_at_any_moment_of_the_app_swap_is_undone(self):
        self.on()
        with open(os.path.join(self.app, "Contents/Resources/launcher.c"), "a") as f:
            f.write("/* older build */")
        before = self.everything()
        real = os.rename
        self.addCleanup(setattr, self.tool.os, "rename", real)
        for stop_at in (1, 2):
            for after in (False, True):  # just before or just after the rename happened
                calls = []

                def rename(a, b):
                    calls.append(a)
                    if len(calls) == stop_at and not after:
                        raise KeyboardInterrupt
                    real(a, b)
                    if len(calls) == stop_at:
                        raise KeyboardInterrupt
                self.tool.os.rename = rename
                rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
                self.tool.os.rename = real
                self.assertEqual(rc, 2, out)
                self.assertIn("Everything is as it was before", out)
                self.assertEqual(self.everything(), before, (stop_at, after))
                self.assertEqual(os.listdir(self.apps), ["Disk Tool.app"])

    def test_a_stopped_first_build_leaves_no_app(self):
        real = os.rename
        self.addCleanup(setattr, self.tool.os, "rename", real)

        def rename(a, b):
            real(a, b)
            raise KeyboardInterrupt
        self.tool.os.rename = rename
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertEqual(os.listdir(self.apps), [])

    def test_one_change_at_a_time_and_the_plan_needs_no_lock(self):
        self.crontab(OTHER)
        with self.tool.schedule_lock(self.home):
            for argv in (("on",), ("on", "--via", "launchd"), ("off",)):
                rc, out = self.run_tool("schedule", *argv, "--yes")
                self.assertEqual(rc, 2, out)
                self.assertIn("another schedule change or a clean is running", out)
            with open(self.calls, "w"):
                pass
            self.run_tool("schedule", "on", "--yes")
            self.assertEqual(os.path.getsize(self.calls), 0)  # refused before any read
            self.assertEqual(self.run_tool("schedule", "on")[0], 0)
        self.assertEqual(self.crontab(), OTHER)
        self.assertEqual(self.program_calls(), [])
        self.on("--via", "cron")

    def test_a_damaged_agent_file_is_said(self):
        self.on()
        path = self.tool.agent_path(self.home, "watch")
        good = self.plist("watch")
        for at in ({"Hour": "ten"}, {"Hour": 10, "Minute": 99}, {"Weekday": "mon"},
                   {"Hour": True}, [{"Hour": 1}], "x"):
            with open(path, "wb") as f:
                plistlib.dump(dict(good, StartCalendarInterval=at), f)
            rc, out = self.run_tool("schedule", "show")
            self.assertEqual(rc, 0, out)
            self.assertIn("its file is missing or damaged", out, at)

    def test_a_home_set_in_the_crontab_is_overridden(self):
        self.crontab(["HOME=/elsewhere"] + OTHER)
        self.on("--via", "cron")
        [line] = self.ours()
        self.assertIn(" HOME=" + shlex.quote(self.home) + " ", line)
        self.assertEqual(self.crontab()[0], "HOME=/elsewhere")  # other lines stay
        self.crontab(OTHER)
        self.on("--via", "cron")
        self.assertNotIn("HOME=", self.ours()[0])

    def test_show_says_what_to_do_about_the_app(self):
        self.on()
        shutil.rmtree(self.app)
        rc, out = self.run_tool("schedule", "show")
        self.assertIn("The app is missing, so nothing runs: `disk-tool schedule on --via "
                      "launchd --yes` builds it again", out)
        os.makedirs(self.app)
        rc, out = self.run_tool("schedule", "show")
        self.assertIn(f"{self.app} is not the one schedule made, so nothing runs: move it "
                      "away, then", out)

    def test_a_place_set_in_the_crontab_is_overridden(self):
        self.crontab(["XDG_STATE_HOME=/elsewhere"] + OTHER)
        self.on("--via", "cron")
        [line] = self.ours()
        self.assertIn(" XDG_STATE_HOME=" + shlex.quote(os.path.join(self.home, ".local/state")),
                      line)
        self.assertNotIn("XDG_CONFIG_HOME", line)

    def test_what_cannot_be_put_back_is_said(self):
        self.on()
        self.fake("launchctl", FAKE_LAUNCHCTL.replace("  bootstrap) ", "  bootstrap) exit 5; "))
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--watch-at", "07:30",
                                "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("Could not put everything back", out)

    def test_a_scheduled_run_uses_the_same_rules_and_scans(self):
        usual = {"XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
                 "XDG_STATE_HOME": os.path.join(self.home, ".local/state")}
        self.on()
        self.assertEqual(self.plist("watch")["EnvironmentVariables"], usual)
        config = os.path.join(self.tmp.name, "my 100% config")
        os.environ["XDG_CONFIG_HOME"] = config
        out = self.on()
        self.assertIn("its Full Disk Access stays", out)  # the app does not hold the paths
        self.assertEqual(self.plist("watch")["EnvironmentVariables"],
                         dict(usual, XDG_CONFIG_HOME=config))
        self.run_tool("policy", "init")
        self.on("--via", "cron", "--clean", "weekly")
        watch, clean = self.ours()
        place = "XDG_CONFIG_HOME=" + shlex.quote(config).replace("%", "\\%") + " "
        self.assertEqual(watch.count(place), 1, watch)
        self.assertEqual(clean.count(place), 3, clean)  # every step of the chain
        self.assertNotIn("XDG_STATE_HOME", watch + clean)  # the usual place needs no mention
        os.environ["XDG_CONFIG_HOME"] = config + "\nx"
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("cannot go into a crontab", " ".join(out.split()))

    def test_a_refused_agent_is_undone_and_cron_stays(self):
        self.crontab([HAND_LINE])
        self.fake("launchctl", "#!/bin/sh\n[ \"$1\" = print ] && exit 113\n"
                               "echo \"Bootstrap failed: 5\" >&2; exit 5\n")
        rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
        self.assertEqual(rc, 2, out)
        self.assertIn("Bootstrap failed: 5", out)
        self.assertIn("Everything is as it was before", out)
        self.assertEqual(os.listdir(self.apps), [])
        self.assertEqual(os.listdir(self.agents), [])
        self.assertEqual(self.crontab(), [HAND_LINE])

    def test_every_program_must_be_a_fake_with_another_home(self):
        for name in ("LAUNCHCTL", "CODESIGN", "CC"):
            old = os.environ.pop("DISK_TOOL_" + name)
            rc, out = self.run_tool("schedule", "on", "--via", "launchd", "--yes")
            self.assertEqual(rc, 2, out)
            self.assertIn("does not take --home", " ".join(out.split()))
            os.environ["DISK_TOOL_" + name] = old


class CheckTest(ScheduleCase):
    """schedule check compares saved numbers; the scans here are temporary homes."""

    def scan_as(self, by, blocked=(), complete=True, reason="privacy"):
        """Record a scan, with `by` as the schedule that is on now and started it now."""
        if by != "terminal" and self.tool.schedule_config(self.home, by) is None:
            self.on("--via", by)
        result, _ = self.scan()
        result["complete"] = complete
        result["not_measured"] = [{"rel": rel, "reason": reason} for rel in blocked]
        config = None if by == "terminal" else self.tool.schedule_config(self.home, by)
        self.tool.save_coverage(self.home, result, by, config,
                                None if by == "terminal" else time.time())

    def on(self, *more):
        rc, out = self.run_tool("schedule", "on", *more, "--yes")
        self.assertEqual(rc, 0, out)

    def has_access(self):
        self.mkdir("Library/Application Support/com.apple.TCC")

    def check(self):
        return self.run_tool("schedule", "check")

    def test_not_known_before_a_scheduled_run(self):
        self.scan_as("terminal")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("Full coverage: not known: nothing is scheduled", out)
        self.on("--via", "launchd")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("has not finished a run yet", out)

    def test_yes_when_nothing_guarded_was_closed(self):
        self.scan_as("terminal")
        self.scan_as("launchd")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("Full coverage: yes", out)
        # a later run that saved nothing left no record, so this may not be the last one
        self.assertIn("last scheduled run that finished, by launchd", out)

    def test_equal_counts_alone_are_not_a_yes(self):
        self.scan_as("terminal", ["Library/x"])
        self.scan_as("launchd", ["Library/y"])
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("Full coverage: not known: some folders stayed closed", out)
        self.has_access()  # the folder that opens only with Full Disk Access opened
        self.scan_as("launchd", ["Library/y"])
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("it had Full Disk Access", out)

    def test_a_record_counts_only_for_the_schedule_it_came_from(self):
        self.scan_as("launchd")
        self.assertEqual(self.check()[0], 0)
        self.on("--via", "launchd", "--watch-at", "07:30")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("not known: the schedule there now has not finished a run", out)
        self.assertIn("history, by launchd", out)
        self.scan_as("launchd")
        self.assertEqual(self.check()[0], 0)
        self.on("--via", "cron")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("history, by launchd", out)

    def test_a_run_counts_for_the_schedule_it_started_under(self):
        self.on("--via", "launchd")
        os.environ["DISK_TOOL_RUN_BY"] = "launchd"
        real = self.tool.scan_home

        def slow(*a, **k):  # the schedule changes while the run is going
            os.environ["DISK_TOOL_RUN_BY"] = "terminal"
            self.on("--via", "launchd", "--watch-at", "07:30")
            return real(*a, **k)
        self.tool.scan_home = slow
        self.run_tool("scan")
        self.assertIsNotNone(self.tool.load_coverage(self.home, "launchd"))
        self.assertIn("has not finished a run yet", self.check()[1])

    def test_damaged_or_unwritable_numbers_never_stop_a_scan(self):
        os.environ["DISK_TOOL_RUN_BY"] = "launchd"
        path = self.tool.coverage_path(self.home, "launchd")
        os.makedirs(os.path.dirname(path))
        for text in ("{not json", "[]", '{"at_epoch": "x"}'):
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(self.check()[0], 1)
        os.unlink(path)
        os.makedirs(os.path.join(path, "in-the-way"))
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "999999")
        self.assertEqual(rc, self.tool.ALERT_EXIT, out)  # the alert still comes
        self.assertIn("ALERT", out)
        self.assertIn("the scan is saved, but not its numbers", out)
        self.assertEqual(len(self.tool.read_change_log(self.home)), 1)
        self.run_tool("policy", "init")
        for argv in (("scan",), ("clean",)):
            rc, out = self.run_tool(*argv)
            self.assertEqual(rc, 0, out)
        left = [n for n in os.listdir(os.path.dirname(path)) if n.startswith(".coverage-")]
        self.assertEqual(left, [])

    def test_scans_at_the_same_time_lose_no_record(self):
        result, _ = self.scan()
        errors = []

        def save(by):
            try:
                for _ in range(20):
                    self.tool.save_coverage(self.home, result, by, None)
            except Exception as exc:
                errors.append(exc)
        self.tool._access_proven = lambda home: False
        threads = [threading.Thread(target=save, args=(by,))
                   for by in ("terminal", "terminal", "cron", "cron", "launchd", "launchd")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        for by in ("terminal", "cron", "launchd"):
            self.assertIsNotNone(self.tool.load_coverage(self.home, by))

    def test_no_names_the_guarded_folders_and_the_way_out(self):
        self.scan_as("terminal")
        self.scan_as("launchd", ["Documents", "Library/Mail"])
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("Full coverage: no: it could not fully read ~/Documents, ~/Library/Mail", out)
        self.assertIn("2 more folders closed than in the last terminal scan", out)
        self.assertIn("Disk Tool.app", out)

    def test_no_when_something_inside_or_around_a_guarded_folder_was_closed(self):
        for blocked, named in (("Documents/Work/plans", "~/Documents"),
                               ("Library", "~/Library/Mail"), ("Desktop", "~/Desktop")):
            self.scan_as("launchd", [blocked])
            rc, out = self.check()
            self.assertEqual(rc, 1, blocked)
            self.assertIn(named, out)
            self.assertNotIn("plans", out)
        self.scan_as("launchd", ["Documents-old/x"])  # only the name starts the same
        self.assertIn("Full coverage: not known", self.check()[1])

    def test_no_when_more_is_closed_than_in_a_terminal(self):
        self.scan_as("terminal", ["Library/x"])
        self.scan_as("cron", ["Library/x", "Library/y"])
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("Full coverage: no: macOS kept 1 more", out)
        self.assertIn("/usr/sbin/cron", out)

    def test_a_cut_off_run_is_not_a_yes(self):
        self.scan_as("launchd", complete=False)
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("Full coverage: not known", out)

    def test_scans_record_who_ran_them_and_no_other_names(self):
        self.write("Secret/a")
        os.environ["DISK_TOOL_RUN_BY"] = "launchd"
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0")
        self.assertTrue(os.path.exists(self.tool.coverage_path(self.home, "launchd")), out)
        os.environ["DISK_TOOL_RUN_BY"] = "terminal"
        self.run_tool("scan")
        self.scan_as("launchd", ["Secret/inside"])
        for by in ("launchd", "terminal"):
            with open(self.tool.coverage_path(self.home, by)) as f:
                self.assertNotIn("Secret", f.read())

    def test_cron_is_found_among_the_parents(self):
        os.environ["DISK_TOOL_RUN_BY"] = ""
        class Done:
            stdout = (f"{os.getppid()} 40 /bin/sh\n 40 30 /usr/sbin/cron\n 30 1 /usr/sbin/cron\n")
        real = self.tool.subprocess.run
        self.addCleanup(setattr, self.tool.subprocess, "run", real)
        self.tool.subprocess.run = lambda *a, **k: Done
        self.assertEqual(self.tool.run_by(), "cron")
        Done.stdout = f"{os.getppid()} 1 /bin/zsh\n"
        self.assertEqual(self.tool.run_by(), "terminal")

    def test_a_guarded_folder_without_permission_is_not_full_coverage(self):
        self.scan_as("terminal")
        self.scan_as("launchd", ["Documents"], reason="permission")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("Full coverage: no: it could not fully read ~/Documents", out)

    def test_a_time_that_cannot_be_shown_makes_a_damaged_record(self):
        self.scan_as("launchd")
        path = self.tool.coverage_path(self.home, "launchd")
        with open(path) as f:
            record = json.load(f)
        for bad in (1e100, 10 ** 30, float("nan"), float("inf")):
            with open(path, "w") as f:
                json.dump(dict(record, at_epoch=bad), f)
            self.assertIsNone(self.tool.load_coverage(self.home, "launchd"), bad)
            rc, out = self.check()
            self.assertEqual(rc, 1, out)
            self.assertIn("has not finished a run yet", out)

    def test_an_older_scan_does_not_replace_a_newer_record(self):
        self.on()
        config = self.tool.schedule_config(self.home, "cron")
        old, _ = self.scan()
        new = dict(old, scanned_at_epoch=old["scanned_at_epoch"] + 60)
        self.tool.save_coverage(self.home, new, "cron", config, time.time())
        self.tool.save_coverage(self.home, old, "cron", "the schedule before", time.time())
        self.assertEqual(self.tool.load_coverage(self.home, "cron")["config"], config)
        self.assertEqual(self.check()[0], 0)

    def test_a_schedule_set_back_as_it_was_needs_a_new_run(self):
        self.scan_as("cron")
        self.assertEqual(self.check()[0], 0)
        self.on("--watch-at", "07:30")
        self.on()  # 10:00 again: the same lines the run above came from
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("has not finished a run yet", out)
        self.scan_as("cron")
        self.assertEqual(self.check()[0], 0)
        self.run_tool("schedule", "off", "--yes")
        self.on()
        self.assertIn("has not finished a run yet", self.check()[1])
        self.scan_as("cron")
        self.on()  # no change: the run still counts
        self.assertEqual(self.check()[0], 0)

    def test_a_run_started_before_a_change_does_not_count_for_it(self):
        self.on()
        started = time.time() - 30  # cron started it, then the schedule changed
        self.on("--watch-at", "07:30")
        result, _ = self.scan()
        self.tool.save_coverage(self.home, result, "cron",
                                self.tool.schedule_config(self.home, "cron"), started)
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("has not finished a run yet", out)
        os.environ["DISK_TOOL_RUN_BY"] = "launchd"  # but this test is not the launcher
        self.assertEqual(self.tool.run_origin(self.home), ("launchd", None, None))

    def test_the_start_is_the_launchers_or_cron_jobs(self):
        class Done:
            stdout = ""
        real = self.tool.subprocess.run
        self.addCleanup(setattr, self.tool.subprocess, "run", real)
        self.tool.subprocess.run = lambda *a, **k: Done
        me = os.getppid()
        Done.stdout = (f"{me} 40 01:05 /Users/x/Applications/Disk Tool.app/Contents/MacOS/"
                       "disk-tool-launcher\n 40 1 3-00:00:00 /sbin/launchd\n")
        self.assertAlmostEqual(self.tool.dispatched_at("launchd"), time.time() - 66, delta=2)
        Done.stdout = (f"{me} 40 00:03 /bin/sh\n 40 30 1-02:00:05 /usr/sbin/cron\n"
                       " 30 1 9-00:00:00 /usr/sbin/cron\n")
        self.assertAlmostEqual(self.tool.dispatched_at("cron"), time.time() - 93606,
                               delta=2)
        self.assertIsNone(self.tool.dispatched_at("launchd"))
        Done.stdout = f"{me} 1 00:03 /bin/zsh\n"
        self.assertIsNone(self.tool.dispatched_at("cron"))
        self.assertIsNone(self.tool._etime_seconds("soon"))
