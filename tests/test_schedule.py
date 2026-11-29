"""schedule: the tool writes its own crontab lines, only with --yes, and never touches
other lines. Every test uses a fake crontab program; the real one is never run."""

import os
import shlex
import stat

from helpers import TOOL, HomeTestCase

ENV = "DISK_TOOL_CRONTAB"
HAND_LINE = "0 10 * * * /Users/dimabalony/.local/share/disk-tool/bin/disk-tool watch >/dev/null 2>&1"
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


class ScheduleTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.CRONTAB = "/nonexistent/crontab"  # even a bug can never reach the real one
        self.file = os.path.join(self.tmp.name, "crontab.txt")
        self.calls = os.path.join(self.tmp.name, "crontab-calls.txt")
        fake = os.path.join(self.tmp.name, "fake-crontab")
        with open(fake, "w") as f:
            f.write(FAKE.format(file=shlex.quote(self.file), calls=shlex.quote(self.calls)))
        os.chmod(fake, stat.S_IRWXU)
        old = os.environ.get(ENV)
        self.addCleanup(self._restore_env, ENV, old)
        os.environ[ENV] = fake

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

    def test_on_yes_installs_keeps_other_lines_and_is_idempotent(self):
        self.crontab(OTHER)
        rc, out = self.run_tool("schedule", "on", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("Done; the crontab reads back as planned.", out)
        self.assertIn("System Settings > Privacy & Security > Full Disk Access, add "
                      "/usr/sbin/cron", out)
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
