import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, git


class PolicyTest(HomeTestCase):
    def policy(self):
        with open(os.path.join(self.home, ".config/disk-tool/policy.json")) as f:
            return json.load(f)

    def test_init_writes_safe_defaults(self):
        rc, out = self.run_tool("policy", "init")
        self.assertEqual(rc, 0, out)
        policy = self.policy()
        self.assertEqual(policy["kinds"]["user"], {"action": "keep"})
        for kind in ("cache", "temp", "dev", "apps", "unknown"):
            self.assertEqual(policy["kinds"][kind], {"action": "ask"}, kind)
        self.assertEqual(policy["items"]["xcode-derived-data"],
                         {"action": "clean", "older_than_days": 30})
        for item_id, rule in policy["items"].items():
            entry = self.tool.ENTRIES[item_id]
            self.assertEqual((entry.kind, entry.returns), ("cache", "auto"), item_id)
        self.assertNotIn("xdg-cache", policy["items"])  # ~/.cache/* stays ask
        rc, out = self.run_tool("policy", "init")
        self.assertEqual(rc, 1)
        self.assertIn("already exists", out)

    def test_user_and_unknown_can_never_be_clean(self):
        self.run_tool("policy", "init")
        for target in ("user", "unknown", "documents", "downloads", "device-backups",
                       "docker-desktop"):
            rc, out = self.run_tool("policy", "set", target, "clean")
            self.assertEqual(rc, 2, target)
        self.assertEqual(self.policy()["kinds"]["user"], {"action": "keep"})
        rc, out = self.run_tool("policy", "set", "dev", "clean", "--older-than-days", "7")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.policy()["kinds"]["dev"], {"action": "clean", "older_than_days": 7})
        rc, out = self.run_tool("policy", "set", "nonsense-id", "keep")
        self.assertEqual(rc, 2)

    def test_hand_edited_policy_is_checked(self):
        self.run_tool("policy", "init")
        policy = self.policy()
        policy["kinds"]["unknown"] = {"action": "clean", "older_than_days": 1}
        with open(os.path.join(self.home, ".config/disk-tool/policy.json"), "w") as f:
            json.dump(policy, f)
        self.run_tool("scan")
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 2)
        self.assertIn("can never be clean", out)

    def test_show_lists_rules_and_catalog(self):
        rc, out = self.run_tool("policy", "show", "--all")
        self.assertEqual(rc, 0)
        self.assertIn("not saved yet", out)
        self.assertIn("xcode-derived-data", out)
        self.assertIn("never removed by this tool", out)


class CleanTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(40)  # everything written now looks 40 days old

    def exists(self, rel):
        return os.path.lexists(os.path.join(self.home, rel))

    def test_dry_run_then_apply(self):
        self.write("Library/Caches/com.example.old/blob", 300 * 1024)
        self.write("Library/Caches/com.example.fresh/blob")
        self.touch_future("Library/Caches/com.example.fresh", 39)
        self.write("Documents/keep-me.txt")
        self.run_tool("policy", "init")
        self.run_tool("scan")

        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 1)
        self.assertIn("without --apply first", out)
        self.assertTrue(self.exists("Library/Caches/com.example.old"))

        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertIn("Dry run: nothing is removed", out)
        self.assertIn("~/Library/Caches/com.example.old", out)
        self.assertNotIn("com.example.fresh", out)
        self.assertIn("changed recently", out)
        self.assertTrue(self.exists("Library/Caches/com.example.old"))

        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn("moved to the Trash", out)
        self.assertFalse(self.exists("Library/Caches/com.example.old"))
        self.assertTrue(self.exists(".Trash/com.example.old/blob"))
        self.assertTrue(self.exists("Library/Caches/com.example.fresh"))
        self.assertTrue(self.exists("Documents/keep-me.txt"))

        rc, out = self.run_tool("clean", "--apply")  # the dry run is used up
        self.assertEqual(rc, 1)

    def printed_command(self, out):
        """What the dry run says to run, as the words after the tool's name."""
        line, = [line for line in out.splitlines() if line.startswith("To remove exactly the ")]
        return shlex.split(line.partition(": disk-tool ")[2])

    def test_the_yes_belongs_to_one_list(self):
        self.write("Library/Caches/com.example.one/blob", 300 * 1024)
        self.write("Library/Logs/two/blob", 300 * 1024)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        shown = self.printed_command(self.run_tool("clean")[1])
        self.assertEqual(shown[:3], ["clean", "--apply", "--plan"])
        self.assertRegex(shown[3], r"\A[0-9a-f]{12}\Z")
        self.run_tool("policy", "set", "~/Library/Logs/two", "clean")  # another session
        rc, out = self.run_tool("clean")
        self.assertIn("Logs/two", out)
        newer = self.printed_command(out)
        with patch.object(self.tool, "build_plan") as asked:
            rc, out = self.run_tool(*shown)
        self.assertEqual(rc, 2, out)
        self.assertIn("not the newest list", out)
        self.assertIn("Nothing removed", out)
        self.assertFalse(asked.called)
        self.assertTrue(self.exists("Library/Caches/com.example.one"))
        self.assertTrue(self.exists("Library/Logs/two"))
        rc, out = self.run_tool(*newer)  # that list is still there
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.exists("Library/Caches/com.example.one"))
        self.assertFalse(self.exists("Library/Logs/two"))
        self.assertEqual(self.run_tool(*newer)[0], 1)  # used up

    def test_the_same_list_once_more_is_still_the_one_you_said_yes_to(self):
        self.write("Library/Caches/com.example.one/blob", 300 * 1024)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        shown = self.printed_command(self.run_tool("clean")[1])
        self.shift_clock(0.01)
        self.assertEqual(json.loads(self.run_tool("clean", "--json")[1])["plan"], shown[3])
        self.assertEqual(self.run_tool(*shown)[0], 0)
        self.assertFalse(self.exists("Library/Caches/com.example.one"))

    def test_another_thing_at_the_same_path_is_another_list(self):
        path = self.write("Library/Caches/com.example.one/blob", 300 * 1024)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        shown = self.printed_command(self.run_tool("clean")[1])
        os.rename(os.path.dirname(path), self.outside + "/kept")
        self.write("Library/Caches/com.example.one/blob", 300 * 1024)
        self.run_tool("scan")
        self.assertNotEqual(self.printed_command(self.run_tool("clean")[1]), shown)

    def test_the_printed_command_names_what_the_dry_run_was_given(self):
        self.write("Library/Caches/one and two/blob", 300 * 1024)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        shown = self.printed_command(self.run_tool("clean", "--path", "~/Library/Caches/one and two")[1])
        self.assertEqual(shown[:5], ["clean", "--path", "~/Library/Caches/one and two", "--apply",
                                     "--plan"])
        self.assertEqual(shown[6:], ["--home", self.home])
        self.assertEqual(self.run_tool(*shown[:6])[0], 0)
        self.assertFalse(self.exists("Library/Caches/one and two"))

    def test_a_scheduled_clean_applies_only_its_own_dry_run(self):
        self.write("Library/Caches/com.example.one/blob", 300 * 1024)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        os.environ["DISK_TOOL_RUN_BY"] = "cron"  # HomeTestCase puts it back
        self.assertEqual(self.run_tool("clean")[0], 0)
        os.environ["DISK_TOOL_RUN_BY"] = "terminal"  # a dry run in a terminal meanwhile
        self.write("Library/Caches/com.example.two/blob", 300 * 1024)
        self.run_tool("scan")
        rc, out = self.run_tool("clean")
        self.assertIn("com.example.two", out)
        os.environ["DISK_TOOL_RUN_BY"] = "cron"
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.exists("Library/Caches/com.example.one"))
        self.assertTrue(self.exists("Library/Caches/com.example.two"))
        os.environ["DISK_TOOL_RUN_BY"] = "terminal"
        rc, out = self.run_tool("clean", "--apply")  # the terminal's own dry run
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.exists("Library/Caches/com.example.two"))

    def test_apply_removes_only_what_the_dry_run_showed(self):
        self.write("Library/Caches/com.example.one/blob")
        self.run_tool("policy", "init")
        self.run_tool("scan")
        self.run_tool("clean")
        self.write("Library/Caches/com.example.two/blob")
        self.run_tool("scan")
        rc, out = self.run_tool("clean", "--apply")
        self.assertIn("was not in the dry run you checked", out)
        self.assertFalse(self.exists("Library/Caches/com.example.one"))
        self.assertTrue(self.exists("Library/Caches/com.example.two"))

    def test_apply_refuses_a_dry_run_that_is_too_old_or_from_the_future(self):
        blob = self.write("Library/Caches/com.example.old/blob", 200 * 1024)
        self.shift_clock(40)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        now = self.tool._now
        for made, runs in ((-86500, False), (120, False), (30, True)):  # seconds from now
            self.tool._now = lambda: now() + made
            self.run_tool("clean")
            self.tool._now = now
            rc, out = self.run_tool("clean", "--apply")
            self.assertEqual((rc == 0, "without --apply first" in out), (runs, not runs), out)
            self.assertEqual(os.path.exists(blob), not runs)

    def test_trash_items_are_deleted_not_moved(self):
        self.write(".Trash/old.dmg")
        self.run_tool("scan")
        rc, out = self.run_tool("clean", "--path", ".Trash/old.dmg")
        self.assertIn("Would remove 1 item", out)
        self.assertIn("--path .Trash/old.dmg --apply", out)
        rc, out = self.run_tool("clean", "--path", ".Trash/old.dmg", "--apply")
        self.assertIn("deleted", out)
        self.assertEqual(os.listdir(os.path.join(self.home, ".Trash")), [])

    def test_never_removes_user_unknown_protected_or_keep(self):
        self.write("Documents/letter.txt")
        self.write("Developer/thing/file")
        self.write("Library/Containers/com.docker.docker/Data/vms/0/Docker.raw")
        self.write("Library/Application Support/MobileSync/Backup/0000/x")
        self.write("Library/Logs/App/log.txt")
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "logs", "keep")
        self.run_tool("scan")
        cases = {
            "Documents": "your own files",
            "Developer": "not in the catalog",
            "Library/Containers/com.docker.docker": "never removed by this tool",
            "Library/Application Support/MobileSync": "which your policy does not clean",
            "Library/Logs/App": "your policy says keep",
        }
        for rel, reason in cases.items():
            rc, out = self.run_tool("clean", "--path", rel)
            self.assertIn(reason, out, rel)
            self.assertIn("Nothing to remove", out, rel)
        rc, out = self.run_tool("clean", "--path", "Developer/thing")
        self.assertEqual(rc, 2)
        self.assertIn("not an item from the last scan", out)

    def test_path_checks(self):
        check = self.tool.check_path
        self.mkdir("Library/Caches/real")
        os.symlink(self.outside, os.path.join(self.home, "Library/Caches/out"))
        os.symlink(os.path.join(self.home, "Library/Caches/real"),
                   os.path.join(self.home, "Library/Caches/in"))
        os.symlink(os.path.join(self.home, "Library/Caches"), os.path.join(self.home, "lnk"))
        self.assertIsNone(check(self.home, os.path.join(self.home, "Library/Caches/real")))
        self.assertEqual(check(self.home, self.outside), "outside your home folder")
        self.assertEqual(check(self.home, self.home), "outside your home folder")
        self.assertIn("top-level", check(self.home, os.path.join(self.home, "Library")))
        self.assertEqual(check(self.home, os.path.join(self.home, "Library/Caches/out")),
                         "a link pointing outside your home folder")
        self.assertEqual(check(self.home, os.path.join(self.home, "Library/Caches/in")),
                         "a link, not the folder itself")
        self.assertEqual(check(self.home, os.path.join(self.home, "lnk/real")),
                         "reached through a link")


class LastLookTest(HomeTestCase):
    """Each thing is looked at again right before its own move, whatever took long before it."""

    DERIVED = "Library/Developer/Xcode/DerivedData"

    def setUp(self):
        super().setUp()
        self.shift_clock(40)  # everything written now looks 40 days old
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "node-modules", "clean")
        self.run_tool("policy", "set", "gradle-build", "clean")
        self.write("Library/Caches/first/blob", 900 * 1024)  # the biggest goes first

    def project(self, name, marker="package.json", output="node_modules"):
        self.write(f"work/{name}/{marker}", 10)
        self.write(f"work/{name}/{output}/m/file")
        return f"work/{name}/{output}"

    def there(self, *rels):
        return [rel for rel in rels if os.path.isdir(os.path.join(self.home, rel))]

    def applied(self, meanwhile=lambda: None, *argv):
        """What a clean says; `meanwhile` happens right before the first move."""
        self.run_tool("scan")
        self.run_tool("clean", *argv)
        remove_item, first = self.tool.remove_item, []

        def remove(*args, **kwargs):
            if not first:
                first.append(args)
                meanwhile()
            return remove_item(*args, **kwargs)

        with patch.object(self.tool, "remove_item", remove):
            rc, out = self.run_tool("clean", "--apply", *argv)
        self.assertEqual(rc, 0, out)
        return out

    def test_what_happens_after_the_first_move_counts_for_the_rest(self):
        caches = [f"Library/Caches/{n}" for n in ("read", "changed", "replaced", "kept", "open", "idle")]
        parts = [f"{self.DERIVED}/{n}" for n in ("read-part", "open-part", "idle-part")]
        for rel in caches + parts:
            self.write(rel + "/file")
        used, edited, idle = self.project("used"), self.project("edited"), self.project("idle")
        self.run_tool("scan")

        def meanwhile():
            self.read_on("Library/Caches/read/file", 39)
            self.read_on(f"{self.DERIVED}/read-part/file", 39)
            self.read_on(used + "/m/file", 39)
            self.write("work/edited/src/index.js", 10)
            self.touch_future("work/edited/src", 39)
            self.touch_future("Library/Caches/changed", 39)
            old = os.path.join(self.home, "Library/Caches/replaced")
            times = os.lstat(old)
            os.rename(old, os.path.join(self.outside, "replaced"))
            shutil.copytree(os.path.join(self.outside, "replaced"), old)
            os.utime(old, ns=(times.st_atime_ns, times.st_mtime_ns))
            self.run_tool("policy", "set", "~/Library/Caches/kept", "keep")
            self.tool.LOOK_MAX_AGE = 0
            self.lsof(os.path.join(self.home, "Library/Caches/open"),
                      os.path.join(self.home, self.DERIVED, "open-part"))

        out = self.applied(meanwhile)
        self.assertEqual(self.there("Library/Caches/first", *caches, *parts, used, edited, idle),
                         [*caches[:-1], *parts[:-1], used, edited], out)
        for why in ("used 1 days ago (a file in it was read)", "changed 1 days ago",
                    "or your policy changed, while the clean ran", "a running program uses it",
                    "another thing with this name is there now",
                    "its project ~/work/edited was in use 1 days ago"):
            self.assertIn(why, out)

    def test_a_program_that_runs_in_a_project_keeps_its_output(self):
        """A development server reads nothing new for days and has only its folder open."""
        self.write("work/served/src/index.js", 10)
        served, other = self.project("served"), self.project("other")
        self.lsof(os.path.join(self.home, "work/served"))
        out = self.applied()
        self.assertEqual(self.there(served, other), [served], out)
        self.assertIn("a running program uses its project ~/work/served", self.run_tool("clean")[1])
        self.applied(lambda: None, "--path", served)
        self.assertEqual(self.there(served), [served])

    def test_nothing_of_a_project_goes_when_nobody_can_say_what_runs(self):
        output = self.project("app")
        self.lsof(own=False)
        self.applied()
        self.assertEqual(self.there(output, "Library/Caches/first"), [output])
        self.assertIn("could not see which files running programs use", self.run_tool("clean")[1])
        self.lsof()
        self.applied()
        self.assertEqual(self.there(output), [])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_all_output_of_one_project_goes_in_one_clean(self):
        """Moving one changes the date of the folder around it: that is no use of the project."""
        remove_item, changes = self.tool.remove_item, []

        def on_day_40(*args, **kwargs):
            moved = remove_item(*args, **kwargs)
            if changes and os.path.dirname(changes[0]) == os.path.dirname(args[1]):
                os.unlink(changes.pop())  # somebody works in the project at that very moment
            os.utime(os.path.dirname(args[1]), (time.time() + 40 * 86400,) * 2)
            return moved

        for folder in ("deep/app", "whole"):  # in the checkout, and the checkout itself
            name = folder.split("/")[0]
            git(self.mkdir(f"work/{name}"), "init")
            git(os.path.join(self.home, "work", name), "commit", "--allow-empty", "-m", "x")
            both = [self.project(folder, "build.gradle", "build"), self.project(folder)]
            with self.subTest(folder=folder), patch.object(self.tool, "remove_item", on_day_40):
                out = self.applied()
                self.assertEqual(self.there(*both), [], out)
                for rel in both:
                    self.write(rel + "/m/file")
                changes.append(self.write(f"work/{folder}/src.js", 10))
                out = self.applied()
                self.assertEqual(len(self.there(*both)), 1, out)
                self.assertIn(f"its project ~/work/{name} was in use 0 days ago", out)

    def test_our_own_move_does_not_hide_an_earlier_change(self):
        """Somebody deletes a file after the plan, before the tool first looks at the folder."""
        build = self.project("app", "build.gradle", "build")
        with open(self.write("work/app/store/CACHEDIR.TAG", 0), "wb") as f:
            f.write(self.tool.CACHE_TAG_START)
        self.write("work/app/store/blob", 800 * 1024)  # goes before the build output
        shutil.rmtree(os.path.join(self.home, "Library/Caches/first"))
        self.run_tool("policy", "set", "marked-cache", "clean")
        source, app = self.write("work/app/src.py", 10), os.path.join(self.home, "work/app")
        remove_item, names_in = self.tool.remove_item, self.tool._names_in

        def now():
            os.utime(app, (time.time() + 40 * 86400,) * 2)

        def deleted(folder):
            if os.path.exists(source):
                os.unlink(source)
                now()
            return names_in(folder)

        def moved(*args, **kwargs):
            how = remove_item(*args, **kwargs)
            now()
            return how
        with patch.object(self.tool, "remove_item", moved), patch.object(
                self.tool, "_names_in", deleted):
            out = self.applied()
        self.assertEqual(self.there("work/app/store", build), [build], out)
        self.assertIn("its project ~/work/app was in use 0 days ago", out)

    def on_day_40(self, function, times=2):
        """`function` of the tool, which changes the project folder today the first `times`."""
        real, calls = getattr(self.tool, function), []

        def called(*args, **kwargs):
            answer = real(*args, **kwargs)
            calls.append(args)
            if len(calls) <= times:
                os.unlink(self.write("work/app/lock", 10))  # there and gone: the same names
                os.utime(os.path.join(self.home, "work/app"), (time.time() + 40 * 86400,) * 2)
            return answer
        return patch.object(self.tool, function, called)

    def test_a_file_that_came_and_went_during_the_last_look_is_a_use(self):
        both = [self.project("app", "build.gradle", "build"), self.project("app")]
        shutil.rmtree(os.path.join(self.home, "Library/Caches/first"))
        with self.on_day_40("check_again", times=1), self.on_day_40("remove_item"):
            out = self.applied()
        self.assertEqual(len(self.there(*both)), 1, out)
        self.assertIn("its project ~/work/app was in use 0 days ago", out)

    def test_after_a_deletion_the_other_output_stays(self):
        """It may take minutes, and nobody knows what else happened in the folder meanwhile."""
        both = [self.project("app", "build.gradle", "build"), self.project("app")]
        shutil.rmtree(os.path.join(self.home, "Library/Caches/first"))
        with self.on_day_40("remove_item"), patch.object(
                self.tool, "_into_trash", side_effect=OSError):
            out = self.applied()
        self.assertEqual(len(self.there(*both)), 1, out)
        self.assertIn("its project ~/work/app was in use 0 days ago", out)

    def test_only_the_approved_thing_goes(self):
        """Another one that takes its place after the last look stays, whatever the Trash does."""
        rel, trash = "Library/Caches/example", os.path.join(self.home, ".Trash")
        into_trash = self.tool._into_trash

        def swap():
            os.rename(os.path.join(self.home, rel), tempfile.mkdtemp(dir=self.outside))
            self.write(rel + "/another")

        def fails(*_args):
            swap()
            raise OSError
        for case, meanwhile, move in (("the Trash works", swap, into_trash),
                                      ("it does not", swap, None),
                                      ("it fails", lambda: None, fails)):
            with self.subTest(case=case):
                self.write(rel + "/file")
                shutil.rmtree(trash, ignore_errors=True)
                if move is None:
                    self.write(".Trash", 0)  # no folder, so nothing can go in
                with patch.object(self.tool, "_into_trash", move or into_trash):
                    out = self.applied(meanwhile, "--path", rel)
                self.assertTrue(os.path.exists(os.path.join(self.home, rel, "another")), out)
                self.assertIn("it was replaced since the dry run", out)
                if move is None:
                    os.unlink(trash)
                shutil.rmtree(os.path.join(self.home, rel))

    def test_another_thing_at_the_place_the_dry_run_showed_stays(self):
        part, output = self.DERIVED + "/one", self.project("app")
        cache = "Library/Caches/example"
        for rel in (part, cache):
            self.write(rel + "/file")
        for rel, argv in ((part, ["--path", self.DERIVED]), (cache, ["--path", cache]), (output, [])):
            with self.subTest(rel=rel):
                self.run_tool("scan")
                self.run_tool("clean", *argv)
                os.rename(os.path.join(self.home, rel), tempfile.mkdtemp(dir=self.outside))
                self.write(rel + "/another")
                out = self.run_tool("clean", "--apply", *argv)[1]
                self.assertEqual(self.there(rel), [rel], out)
                self.assertIn("it was replaced since the dry run; run the dry run again", out)
                self.run_tool("clean", *argv)
                self.run_tool("clean", "--apply", *argv)
                self.assertEqual(self.there(rel), [])

    def test_a_dry_run_of_an_older_version_removes_nothing(self):
        self.run_tool("scan")
        for spoil in (lambda plan: plan.pop("identities"), lambda plan: plan.update(identities=[]),
                      lambda plan: plan["identities"].update({"Library/Caches/first": {"inode": 1}})):
            self.run_tool("clean")
            path = self.tool._plan_file(self.home)
            with open(path) as f:
                plan = json.load(f)
            spoil(plan)
            self.tool._write_json(path, plan)
            self.assertIn("run the dry run again", self.run_tool("clean", "--apply")[1])
            self.assertEqual(self.there("Library/Caches/first"), ["Library/Caches/first"])

    def test_what_a_look_saw_counts_also_when_it_was_not_whole(self):
        cache, part, log = "Library/Caches/open", self.DERIVED + "/open", "Library/Logs/app"
        output, idle = self.project("app"), self.DERIVED + "/idle"
        for rel in (cache, part, idle, log, ".tool/store"):
            self.write(rel + "/file")
        with open(self.write(".tool/store/CACHEDIR.TAG", 0), "wb") as f:
            f.write(self.tool.CACHE_TAG_START)
        for item_id in ("marked-cache", "logs"):
            self.run_tool("policy", "set", item_id, "clean")
        self.lsof(*(os.path.join(self.home, rel) for rel in (cache, part)), code=1)
        out = self.applied()
        # not seen in use: only a cache of the catalog goes, a marked one is none
        self.assertEqual(self.there(cache, part, idle, log, output, ".tool/store", "Library/Caches/first"),
                         [cache, part, log, output, ".tool/store"], out)
        self.assertIn("a running program uses it", self.run_tool("clean")[1])

    def test_a_look_that_failed_is_made_again_three_times(self):
        looks = []

        def look(answers):
            def one():
                looks.append(None)
                return answers.pop(0)
            return one

        self.tool.LOOK_MAX_AGE = -1  # each one is old at once
        failed, whole = ([], False), (["/x/home/a/file"], True)
        with patch.object(self.tool, "files_in_use", look([failed, whole, failed, failed, whole])):
            in_use = self.tool.in_use_check()
            told = [in_use("", ("home", name)) for name in ("a", "a", "a", "b", "a", "b")]
        used, unseen = self.tool.IN_USE, self.tool.LOOK_FAILED
        # what the last whole look saw still counts when the ones after it fail
        self.assertEqual(told, [unseen, used, used, unseen, used, unseen])
        self.assertEqual(len(looks), 4)
        slow = subprocess.TimeoutExpired("lsof", 60, output=b"p1\nfcwd\nn/some/where\n")
        with patch.object(self.tool.subprocess, "run", side_effect=slow):
            self.assertEqual(self.tool.files_in_use(), (["/some/where"], False))

    def late(self, asked):
        """(What a dry run would remove, what it had no time for) when `asked` takes too long."""
        for name in ("one", "two"):
            self.write(f"{self.DERIVED}/{name}/file")
        self.project("web")
        self.project("app")
        self.run_tool("scan")
        calls = self.out_of_time_after(asked)
        rows = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual(len(calls), 1)
        self.assertEqual({r["reason"] for r in rows["left_alone"]}, {self.tool.OUT_OF_TIME})
        return len(rows["remove"]), len(rows["left_alone"])

    def test_out_of_time_before_git_is_asked_about_a_thing(self):
        self.assertEqual(self.late("git_check"), (1, 4))

    def test_out_of_time_before_its_project_is_asked(self):
        self.assertEqual(self.late("project_idle"), (3, 2))

    def test_the_normal_way_still_works(self):
        idle = ["Library/Caches/example", self.DERIVED + "/one", self.project("web"),
                self.project("app", "build.gradle", "build"), "work/app/store", ".tool/store"]
        for rel in idle:
            self.write(rel + "/file")
        for rel in idle[-2:]:
            with open(self.write(rel + "/CACHEDIR.TAG", 0), "wb") as f:
                f.write(self.tool.CACHE_TAG_START)
        self.run_tool("policy", "set", "marked-cache", "clean")
        out = self.applied()
        self.assertEqual(self.there(*idle), [], out)


@unittest.skipUnless(HAS_GIT, "needs git")
class GitSafetyTest(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(40)

    def reason(self, rel):
        self.run_tool("scan")
        rc, out = self.run_tool("clean", "--path", rel, "--json")
        data = json.loads(out)
        if data["remove"]:
            return None
        return data["left_alone"][0]["reason"]

    def test_git_checkout_with_unsaved_work_is_refused(self):
        repo = os.path.dirname(self.write(".cache/sometool/checkout/README", 10))
        git(repo, "init", "-q")
        self.assertIn("uncommitted changes", self.reason(".cache/sometool"))
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        self.assertIn("not pushed", self.reason(".cache/sometool"))
        remote = os.path.join(self.outside, "remote.git")
        git(self.outside, "init", "-q", "--bare", remote)
        git(repo, "remote", "add", "origin", remote)
        git(repo, "push", "-q", "origin", "main")
        self.assertIsNone(self.reason(".cache/sometool"))

    def test_files_tracked_by_the_project_around_it_are_refused(self):
        proj = os.path.dirname(self.write("Developer/app/package.json", 10))
        self.write("Developer/app/node_modules/dep/index.js", 10)
        git(proj, "init", "-q")
        self.assertIsNone(self.reason("Developer/app/node_modules"))  # untracked: fine
        git(proj, "add", ".")
        git(proj, "commit", "-q", "-m", "commit node_modules by mistake")
        self.assertEqual(self.reason("Developer/app/node_modules"), "git tracks files in it")


if __name__ == "__main__":
    unittest.main()
