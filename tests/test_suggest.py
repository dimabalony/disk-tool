"""Which rules are worth switching on, how many days they need, and which are too short."""

import json
import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, ends_within, git

DAY = 86400
MB = 10 ** 6
START = 1.7e9
CACHE = "work/tool/store"


def line(day, *rows, **more):
    return {"at_epoch": START + day * DAY, "items": [
        {"path": f"~/{path}", "id": "gradle-build", "kind": "dev", "size": 0 if what == "gone" else 5,
         "what": what, "last_changed": START + touched * DAY, "last_used": None}
        for path, what, touched in rows], **more}


class Days(HomeTestCase):
    """What the record says about waiting, from made-up lines."""

    def propose(self, *lines):
        length, stats = self.tool.quiet_record(list(lines), {})
        return self.tool.propose_days(length, stats.get("gradle-build", {}))

    def things(self, count, quiet, again=0, length=60):
        """`count` things last touched on day 0; `again` of them used after `quiet` days."""
        return [line(0, *((f"a{n}/build", "first", 0) for n in range(count)), all=True),
                line(quiet, *((f"a{n}/build", "used", quiet) for n in range(again))),
                line(length)]

    def test_7_days_when_at_most_one_in_20_was_used_again(self):
        self.assertEqual(self.propose(*self.things(20, 8, 1)), (7, True))
        self.assertEqual(self.propose(*self.things(39, 8, 1)), (7, True))

    def test_14_and_30_days(self):
        self.assertEqual(self.propose(*self.things(20, 8, 2)), (14, True))
        self.assertEqual(self.propose(*self.things(20, 15, 2)), (30, True))

    def test_none_when_even_30_days_are_not_enough(self):
        self.assertEqual(self.propose(*self.things(20, 31, 2)), (None, True))

    def test_used_again_exactly_on_the_day_counts(self):
        self.assertEqual(self.propose(*self.things(20, 7, 2)), (14, True))
        self.assertEqual(self.propose(*self.things(20, 6, 2)), (7, True))

    def test_too_little_record_proposes_30(self):
        self.assertEqual(self.propose(), (30, False))
        self.assertEqual(self.propose(*self.things(19, 8)), (30, False))
        # 20 things that were quiet for long before the record began: it has seen 6 days
        self.assertEqual(self.propose(line(100, *((f"a{n}/build", "first", 0) for n in range(20))),
                                      line(106)), (30, False))

    def test_gone_after_its_quiet_days_was_not_needed(self):
        lines = self.things(20, 8)
        lines[2:2] = [line(10, *((f"a{n}/build", "gone", 0) for n in range(20))), line(41)]
        self.assertEqual(self.propose(*lines), (7, True))
        # until 30 days are over nobody knows
        gone = lines[:2] + [line(8, *((f"a{n}/build", "gone", 0) for n in range(20)))]
        for day, proposed in ((9, (30, False)), (38, (30, False)), (39, (7, True))):
            self.assertEqual(self.propose(*gone, line(day)), proposed, day)
        # another one at its place within 30 days: it was needed
        for day, days in ((20, 30), (45, 7)):
            back = line(day, *((f"a{n}/build", "new", day) for n in range(2)))
            self.assertEqual(self.propose(*sorted(lines + [back], key=lambda e: e["at_epoch"]))[0],
                             days, day)

    def test_counted_with_the_folder_around_it_is_not_gone(self):
        names = [f"a{n}/build" for n in range(20)]
        first, merged = (line(day, *((n, what, 0) for n in names))
                         for day, what in ((0, "first"), (8, "merged")))
        # back with the same dates: nothing used it
        self.assertEqual(self.propose(first, merged, line(10, *((n, "first", 0) for n in names)),
                                      line(60)), (7, True))
        # two of them were used meanwhile
        back = line(10, *((n, "first", 9 * (n in names[:2])) for n in names))
        self.assertEqual(self.tool.quiet_record([first, merged, back, line(60)], {})[1]["gradle-build"][7],
                         [20, 2])
        # never back: nobody knows more than what the last run before saw
        self.assertEqual(self.propose(first, line(1), merged, line(60)), (30, False))

    def test_what_no_run_saw_is_no_proof_of_quiet(self):
        names = [f"a{n}/build" for n in range(20)]
        first = line(0, *((n, "first", 0) for n in names), all=True)
        # two went by day 8 and were there again on day 10, which only the run on day 45 saw
        gone = line(8, *((n, "gone", 0) for n in names[:2]))
        back = line(45, *((n, "new", 10) for n in names[:2]))
        self.assertEqual(self.tool.quiet_record([first, gone, back, line(60)], {})[1]["gradle-build"][7],
                         [20, 2])
        self.assertEqual(self.propose(first, gone, back, line(60)), (14, True))
        # gone on day 40, last seen on day 0: nobody knows how long it was quiet
        gone = line(40, *((n, "gone", 0) for n in names))
        self.assertEqual(self.propose(first, gone, line(60)), (30, False))
        # and what no run could read since day 1, itself or a folder in or around it
        for place in ("", "/a{}", "/a{}/build", "/a{}/build/deep"):
            unread = sorted({"~" + place.format(n) for n in range(20)})
            self.assertEqual(self.propose(first, line(1), line(40, unread=unread),
                                          line(60, unread=unread)), (30, False), place)
        self.assertEqual(self.propose(first, line(1), line(60, unread=["~/a1/build2"])), (7, True))


class Projects(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.SUGGEST_MIN_BYTES = 5 * MB
        self.run_tool("policy", "init")

    def project(self, name, size=3 * MB):
        self.write(f"work/{name}/build.gradle", 10)
        return self.write(f"work/{name}/build/out", size)


class Suggest(Projects):
    def store(self, rel=CACHE, size=6 * MB):
        self.write(os.path.dirname(rel) + "/build.gradle", 10)
        with open(self.write(rel + "/CACHEDIR.TAG", 0), "wb") as f:
            f.write(b"Signature: 8a477f597d28d172789f06886806bc55\n")
        return self.write(rel + "/blob", size)

    def suggest(self, scan=True):
        if scan:
            self.run_tool("scan")
        rc, out = self.run_tool("suggest", "--json")
        self.assertEqual(rc, 0, out)
        return json.loads(out)

    def found(self, scan=True):
        return {s["id"]: s for s in self.suggest(scan)["suggestions"]}

    def test_what_it_says(self):
        self.project("a")
        self.project("b")
        self.shift_clock(40)
        s = self.found()["gradle-build"]
        self.assertEqual((s["things"], s["older_than_days"], s["days_from_record"]), (2, 30, False))
        self.assertAlmostEqual(s["frees"], 6 * MB, delta=50000)
        self.assertEqual((s["frees_today"], s["at_least"]), (s["frees"], False))
        out = self.run_tool("suggest")[1]
        for text in ("1. Gradle build output, 2 folders", "next to `build.gradle`",
                     "Frees 6.0 MB today and 6.0 MB within 7 days", "30 quiet days is a default",
                     "Switch it on: disk-tool policy set gradle-build clean --older-than-days 30"):
            self.assertIn(text, out)
        with open(self.tool.policy_path(self.home)) as f:
            self.assertNotIn("gradle-build", f.read())

    def test_today_and_within_a_week(self):
        self.project("a", 4 * MB)
        path = self.project("b", 4 * MB)
        self.shift_clock(40)
        self.read_on("work/b/build/out", 14)  # 26 days ago: ripe in 4
        s = self.found()["gradle-build"]
        self.assertAlmostEqual(s["frees"], 8 * MB, delta=50000)
        self.assertAlmostEqual(s["frees_today"], 4 * MB, delta=50000)
        self.assertEqual((s["things_then"], s["things_today"]), (2, 1))
        self.read_on("work/b/build/out", 20)
        self.assertEqual(self.found(), {})
        self.assertTrue(os.path.exists(path))

    def test_too_small(self):
        self.project("a", 4 * MB)
        self.shift_clock(40)
        self.assertEqual(self.found(), {})
        self.assertIn("Nothing to suggest", self.run_tool("suggest")[1])

    def test_a_rule_ends_it(self):
        self.project("a", 6 * MB)
        self.shift_clock(40)
        self.assertEqual(set(self.found()), {"gradle-build"})
        self.run_tool("policy", "set", "gradle-build", "keep")
        self.assertEqual(self.found(), {})
        self.run_tool("policy", "set", "gradle-build", "clean", "--older-than-days", "90")
        self.assertEqual(self.found(), {})

    def test_a_rule_ends_it_also_when_one_path_is_undecided(self):
        self.project("a", 6 * MB)
        self.run_tool("scan")
        self.run_tool("policy", "set", "gradle-build", "clean", "--older-than-days", "90")
        self.assertEqual(self.run_tool("policy", "set", "~/work/a/build", "ask")[0], 0)
        self.shift_clock(40)
        self.assertEqual(self.found(), {})

    def test_a_path_with_its_own_rule_counts_for_nothing(self):
        self.project("a", 6 * MB)
        self.project("b", 3 * MB)
        self.run_tool("scan")
        self.run_tool("policy", "set", "~/work/b/build", "clean", "--older-than-days", "7")
        self.shift_clock(40)
        self.assertAlmostEqual(self.found()["gradle-build"]["frees"], 6 * MB, delta=50000)

    def test_what_went_since_the_scan_frees_nothing(self):
        path = self.project("a", 6 * MB)
        self.shift_clock(40)
        self.run_tool("scan")
        os.unlink(path)
        self.assertEqual(self.found(scan=False), {})

    def test_never_what_the_tool_protects_or_the_user_must_opt_in_to(self):
        self.project("a", 6 * MB)
        self.shift_clock(40)
        self.assertEqual(set(self.found()), {"gradle-build"})
        entry = self.tool.ENTRIES["gradle-build"]
        for more in ({"protected": True}, {"opt_in": True}):
            with patch.dict(self.tool.ENTRIES, {entry.id: entry._replace(**more)}):
                self.assertEqual(self.found(scan=False), {}, more)

    def test_a_kept_path_is_left_out(self):
        self.project("a", 3 * MB)
        self.project("b", 3 * MB)
        self.run_tool("scan")
        rc, out = self.run_tool("policy", "set", "~/work/b/build", "keep")
        self.assertEqual(rc, 0, out)
        self.shift_clock(40)
        self.assertEqual(self.found(), {})

    def test_shared_copies_count_once(self):
        self.project("a", 4 * MB)
        self.write("work/b/build.gradle", 10)
        os.makedirs(os.path.join(self.home, "work/b/build"))
        subprocess.run(["/bin/cp", "-c", os.path.join(self.home, "work/a/build/out"),
                        os.path.join(self.home, "work/b/build/out")], check=True)
        self.shift_clock(40)
        self.assertEqual(self.found(), {})  # 8 MB on paper
        self.tool.SUGGEST_MIN_BYTES = 3 * MB
        s = self.found()["gradle-build"]
        self.assertAlmostEqual(s["frees"], 4 * MB, delta=50000)
        self.assertAlmostEqual(s["on_paper"], 8 * MB, delta=50000)

    def test_only_caches_and_project_folders(self):
        t = self.tool
        self.store()
        self.write("notes/big", 9 * MB)
        self.write("Documents/big", 9 * MB)
        for e in t.CATALOG:  # one of everything the tool knows
            if "*" not in e.pattern and not e.units:
                self.write(e.pattern + "/some/blob", 6 * MB)
        self.write("private/blob", 9 * MB)
        self.run_tool("private", "add", "private")
        with open(t.policy_path(self.home)) as f:
            policy = json.load(f)
        policy["items"] = {}
        with open(t.policy_path(self.home), "w") as f:
            json.dump(policy, f)
        self.shift_clock(400)
        found = self.found()
        self.assertIn("marked-cache", found)
        self.assertIn("npm-cache", found)
        for item_id in found:
            entry = t.ENTRIES[item_id]
            self.assertTrue(entry.kind == "cache" or item_id in t._PROJECT_IDS, item_id)
            self.assertFalse(entry.protected or entry.opt_in and entry is not t.MARKED, item_id)

    def test_it_promises_no_more_than_the_next_clean_frees(self):
        self.tool.SUGGEST_MIN_BYTES = 3 * MB
        self.project("a", 4 * MB)
        self.write("work/b/build.gradle", 10)
        os.makedirs(os.path.join(self.home, "work/b/build"))
        subprocess.run(["/bin/cp", "-c", os.path.join(self.home, "work/a/build/out"),
                        os.path.join(self.home, "work/b/build/out")], check=True)
        self.project("c", 4 * MB)
        self.shift_clock(40)
        self.assertAlmostEqual(self.found()["gradle-build"]["frees_today"], 8 * MB, delta=50000)
        # since the scan: somebody works in b, so the space it shares with a does not come back
        self.write("work/b/src/new.kt", 10)
        self.touch_future("work/b/src", 39)
        s = self.found(scan=False)["gradle-build"]
        self.assertAlmostEqual(s["frees_today"], 4 * MB, delta=50000)
        # a server runs in c
        self.lsof(os.path.join(self.home, "work/c"))
        self.assertEqual(self.found(scan=False), {})

    def test_when_nobody_can_say_what_runs_only_what_a_clean_leaves_is_left_out(self):
        self.project("a", 6 * MB)
        self.store(size=5500000)
        self.write(".npm/_cacache/blob", 7 * MB)
        self.run_tool("policy", "set", "npm-cache", "ask")
        self.write("work/web/package.json", 10)
        self.write("work/web/node_modules/m/file", 8 * MB)
        self.shift_clock(40)
        self.read_on("work/web/node_modules/m/file", 39)
        self.lsof(own=False)
        said = self.suggest()
        self.assertEqual([s["id"] for s in said["suggestions"]], ["npm-cache"])
        self.assertEqual(said["left_out"], [
            {"id": item_id, "reason": "could not see which files running programs use"}
            for item_id in ("gradle-build", "marked-cache")])
        self.assertEqual({s["id"] for s in said["without_a_rule"]},
                         {"gradle-build", "marked-cache", "node-modules"})
        with patch.object(self.tool, "too_short", return_value=[
                {"id": "x", "removed": 10, "came_back": 5, "older_than_days": 7}]):
            rc, out = self.run_tool("suggest")
        self.assertEqual(rc, 0, out)
        for text in ("npm-cache clean", "Known, without a rule", "Rules that look too short",
                     "Left out: gradle-build, marked-cache (could not see which files running "
                     "programs use)."):
            self.assertIn(text, out)
        self.run_tool("policy", "set", "npm-cache", "keep")
        self.assertIn("Nothing to suggest among the kinds it could check", self.run_tool("suggest")[1])
        self.lsof()
        self.assertEqual(self.suggest()["left_out"], [])
        self.assertNotIn("Left out", self.run_tool("suggest")[1])

    def test_a_default_says_why(self):
        self.project("a0", 6 * MB)
        self.shift_clock(40)
        self.run_tool("scan")
        for days, why in ((3, "is too short to say that fewer are enough. From 7 days on it can."),
                          (200, "does not say yet that fewer are enough.")):
            with self.subTest(days=days):
                shutil.rmtree(os.path.dirname(self.tool.history_path(self.home)))
                self.run_tool("scan")
                self.record((0, [(f"work/a{n}/build", "first", 0) for n in range(5)]), days=days)
                self.assertIn(f"   30 quiet days is a default: the record ({days} days) {why}\n",
                              self.run_tool("suggest")[1])

    def test_out_of_time_says_at_least(self):
        self.project("a", 6 * MB)
        self.project("b", 6 * MB)
        self.shift_clock(40)
        self.run_tool("scan")
        build_plan = self.tool.build_plan

        def cut(*args, **kwargs):
            plan, recent = build_plan(*args, **kwargs)
            plan[0].update(remove=False, reason=self.tool.OUT_OF_TIME)
            return plan, recent

        with patch.object(self.tool, "build_plan", cut):
            self.assertTrue(self.found(scan=False)["gradle-build"]["at_least"])
            self.assertIn("Frees at least 6.0 MB today and at least 6.0 MB", self.run_tool("suggest")[1])
        rc, out = self.run_tool("suggest", "--time-limit", "0")
        self.assertIn("Not enough time to measure: gradle-build", out)
        self.assertIn("Nothing to suggest among the kinds it could check", out)


    def record(self, *rows, days):
        """A record of so many days that ends now, with what `rows` say of (day, what, touched)."""
        start = self.tool._now() - days * DAY
        for day, things in rows + ((days, ()),):
            self.tool._append_line(self.tool.history_path(self.home), dict(
                line(day, *things), at_epoch=start + day * DAY, items=[
                    dict(r, last_changed=start + r["last_changed"] - START)
                    for r in line(day, *things)["items"]], **({"all": True} if not day else {})))

    def test_what_it_knows_is_told_on_the_first_day(self):
        self.project("a")
        self.project("b")
        self.project("small", 10)
        s, = self.suggest()["without_a_rule"]
        self.assertEqual((s["id"], s["things"], s["older_than_days"], s["days_from_record"]),
                         ("gradle-build", 3, 30, False))
        out = self.run_tool("suggest")[1]
        self.assertIn(
            "within 7 days.\nKnown, without a rule:\n"
            "  Gradle build output: 3 folders, 6.0 MB. After 30 quiet days: 0 B within 7 days.\n"
            "30 quiet days is a default: the record (0 days) is too short to say that fewer are "
            "enough. From 7 days on it can.\n", out)
        self.shift_clock(25)  # ripe in 5 days, when nobody works in b
        self.project("b")
        self.read_on("work/b/build/out", 24)
        self.run_tool("scan")
        self.assertIn("After 30 quiet days: 3.0 MB within 7 days.", self.run_tool("suggest")[1])
        for rule in (["keep"], ["clean", "--older-than-days", "90"]):
            self.run_tool("policy", "set", "gradle-build", *rule)
            self.assertEqual(self.suggest(scan=False)["without_a_rule"], [])
            self.assertNotIn("without a rule", self.run_tool("suggest")[1])

    def test_a_suggestion_is_not_told_twice(self):
        self.project("a", 6 * MB)
        self.write("work/web/package.json", 10)
        self.write("work/web/node_modules/m/file", 7 * MB)
        self.store(size=9 * MB)
        self.shift_clock(40)
        self.read_on(CACHE + "/blob", 39)
        self.lsof(os.path.join(self.home, "work/web"))
        found = self.suggest()
        self.assertEqual([s["id"] for s in found["suggestions"]], ["gradle-build"])
        self.assertEqual([(s["id"], s["at_most"]) for s in found["without_a_rule"]],
                         [("marked-cache", False), ("node-modules", True)])
        out = self.run_tool("suggest")[1]
        # the scan does not know what runs, and a closer look found less than it says
        self.assertIn("After 30 quiet days: at most 7.0 MB within 7 days.", out)
        self.assertLess(out.index("ends a suggestion"), out.index("Known, without a rule"))

    def test_at_most_five_and_nothing_that_must_be_named(self):
        t = self.tool
        for e in t.CATALOG:
            if "*" not in e.pattern and not e.units:
                self.write(e.pattern + "/some/blob", 6 * MB)
        self.write("notes/big", 9 * MB)
        self.write("Library/Caches/hidden/blob", 9 * MB)
        self.run_tool("private", "add", "Library/Caches/hidden")
        t._write_json(t.policy_path(self.home), dict(t.default_policy(), kinds={}, items={}))
        known = self.suggest()["without_a_rule"]
        self.assertEqual(len(known), 5)
        sizes = [s["size"] for s in known]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        t.SUGGEST_KNOWN = 999
        known = {s["id"]: s for s in self.suggest(scan=False)["without_a_rule"]}
        self.assertIn("npm-cache", known)
        self.assertNotIn("library-caches", known)
        for entry in map(t.ENTRIES.get, known):
            self.assertTrue(entry.kind == "cache" or entry.id in t._PROJECT_IDS, entry.id)
            self.assertFalse(entry.protected or entry.opt_in and entry is not t.MARKED, entry.id)

    def test_on_paper_only_when_that_is_much_more(self):
        self.project("a", 6 * MB)
        self.run_tool("scan")
        self.assertNotIn("on paper", self.run_tool("suggest")[1])
        self.write("work/b/build.gradle", 10)
        os.makedirs(os.path.join(self.home, "work/b/build"))
        subprocess.run(["/bin/cp", "-c", os.path.join(self.home, "work/a/build/out"),
                        os.path.join(self.home, "work/b/build/out")], check=True)
        self.run_tool("scan")
        self.assertIn("2 folders, 6.0 MB (12.0 MB on paper). After", self.run_tool("suggest")[1])

    def test_what_the_record_says_about_the_days(self):
        self.project("a0", 6 * MB)
        self.run_tool("scan")
        names = [f"work/a{n}/build" for n in range(20)]
        first = (0, [(n, "first", 0) for n in names])
        for used, days, texts in (
                (31, 32, ["6.0 MB: used again even after 30 quiet days, so no rule is suggested."]),
                (9, 10, ["quiet days is a default: the record (10 days) does not say yet that fewer"]),
                (8, 23, ["After 14 quiet days: 0 B within 7 days."])):
            with self.subTest(used=used):
                shutil.rmtree(os.path.dirname(self.tool.history_path(self.home)))
                self.run_tool("scan")
                self.record(first, (used, [(n, "used", used) for n in names[:2]]), days=days)
                out = self.run_tool("suggest")[1]
                for text in texts:
                    self.assertIn(text, out)
                self.assertEqual("is a default" in out, used == 9, out)

    def test_the_time_limit_holds_for_the_questions_too(self):
        for name in "abc":
            self.project(name, 6 * MB)
        self.shift_clock(40)
        self.run_tool("scan")
        self.out_of_time_after("git_check")
        with patch.object(self.tool, "project_idle", wraps=self.tool.project_idle) as asked:
            self.assertTrue(self.found(scan=False)["gradle-build"]["at_least"])
        self.assertEqual(asked.call_count, 1)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_slow_git_gets_no_more_than_the_time_limit(self):
        for n in range(6):  # more than git is asked about at the same time
            git(self.mkdir(f".npm/_cacache/tmp/{n}"), "init", "-q")
        self.write(".npm/_cacache/blob", 7 * MB)
        self.run_tool("policy", "set", "npm-cache", "ask")
        self.shift_clock(40)
        self.assertEqual(set(self.found()), {"npm-cache"})
        with self.slow_git(), ends_within(10):
            out = self.run_tool("suggest", "--time-limit", "1")[1]
        self.assertIn("Not enough time to measure: npm-cache", out)
        self.assertIn("Nothing to suggest among the kinds it could check", out)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_no_look_at_a_repository_begins_after_the_time_limit(self):
        for n in range(6):
            git(self.mkdir(f".npm/_cacache/tmp/{n}"), "init", "-q", "--bare")
        self.write(".npm/_cacache/blob", 7 * MB)
        self.run_tool("policy", "set", "npm-cache", "ask")
        self.shift_clock(40)
        self.assertEqual(set(self.found()), {"npm-cache"})
        with self.slow_walk(), ends_within(10):
            out = self.run_tool("suggest", "--time-limit", "1")[1]
        self.assertIn("Not enough time to measure: npm-cache", out)


class Watched(Projects):
    def watch(self):
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.assertEqual(rc, 0, out)
        return "a rule for gradle-build would free" in out

    def test_named_once_and_again_when_doubled(self):
        self.project("a", 6 * MB)
        self.watch()
        self.shift_clock(40)
        self.assertTrue(self.watch())
        logged = self.tool.read_change_log(self.home)[-1]["suggestions"]
        self.assertEqual([(s["id"], s["older_than_days"]) for s in logged], [("gradle-build", 30)])
        self.assertIn("a rule for gradle-build would free", self.run_tool("watch", "--log")[1])
        self.assertFalse(self.watch())
        self.project("b", 5 * MB)
        self.assertFalse(self.watch())
        self.project("c", 2 * MB)
        self.assertTrue(self.watch())
        self.assertFalse(self.watch())

    def test_when_nobody_can_say_what_runs(self):
        self.project("a", 6 * MB)
        self.write(".npm/_cacache/blob", 7 * MB)
        self.run_tool("policy", "set", "npm-cache", "ask")
        self.shift_clock(40)
        self.lsof(own=False)
        rc, out = self.run_tool("watch", "--no-notify", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.assertEqual(rc, 0, out)
        log = self.run_tool("watch", "--log")[1]
        for text in (out, log):
            self.assertIn("a rule for npm-cache would free", text)
            self.assertIn("No suggestion for gradle-build: could not see which files", text)
        logged = self.tool.read_change_log(self.home)[-1]["suggestions_left_out"]
        self.assertEqual([r["id"] for r in logged], ["gradle-build"])
        self.lsof()
        self.assertTrue(self.watch())

    def test_not_named_with_a_rule(self):
        self.project("a", 6 * MB)
        self.run_tool("policy", "set", "gradle-build", "keep")
        self.shift_clock(40)
        self.assertFalse(self.watch())

    def test_it_raises_no_alert_and_a_broken_one_costs_nothing(self):
        self.project("a", 6 * MB)
        self.shift_clock(40)
        told = []
        self.tool.notify = lambda *args: told.append(args)
        with patch.object(self.tool, "suggestions", side_effect=RuntimeError("broken")):
            rc, out = self.run_tool("watch", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.assertEqual(rc, 0, out)
        self.assertIn("could not look for suggestions: broken", out)
        rc, out = self.run_tool("watch", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.assertEqual((rc, told), (0, []))
        self.assertIn("a rule for gradle-build would free", out)
        # and in an alert, the notification is as before
        self.run_tool("watch", "--min-free-gb", "9999999")
        self.assertEqual(len(told), 1)
        self.assertNotIn("gradle", str(told))


class TooShort(HomeTestCase):
    def rules(self, removed, back, ago=5, days=7, rule=None, later=0, back_ago=None):
        """What `suggest` says `later` days after the last line of the record."""
        self.tool._now = lambda: START + later * DAY
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "gradle-build", "clean", "--older-than-days", str(days))
        shutil.rmtree(self.tool.state_dir(self.home), ignore_errors=True)
        rows = [{"path": f"~/work/a{n}/build", "id": "gradle-build", "size": 5, "days": 3,
                 "removed": START - ago * DAY,
                 "rule": rule or {"from": "id", "name": "gradle-build", "days": days}}
                for n in range(removed)]
        self.tool._append_line(self.tool.history_path(self.home),
                               line(0, all=True, cleaned=rows, back=[
                                   dict(r, removed=START - (ago if back_ago is None else back_ago) * DAY)
                                   for r in rows[:back]]))
        self.run_tool("scan")
        rc, out = self.run_tool("suggest", "--json")
        self.assertEqual(rc, 0, out)
        return json.loads(out)["rules_that_look_too_short"]

    def test_more_than_one_in_five_of_ten(self):
        self.assertEqual(self.rules(10, 3), [
            {"id": "gradle-build", "removed": 10, "came_back": 3, "older_than_days": 7}])
        out = self.run_tool("suggest")[1]
        self.assertIn("gradle-build (after 7 days): 3 of 10 things removed", out)
        self.assertIn("policy set gradle-build clean --older-than-days 14", out)
        self.assertEqual(self.rules(10, 2), [])
        self.assertEqual(self.rules(9, 9), [])

    def test_only_the_last_60_days(self):
        self.assertEqual(len(self.rules(10, 5, ago=60)), 1)
        self.assertEqual(self.rules(10, 5, ago=61), [])
        # counted from today, also when no watch ran for long
        self.assertEqual(self.rules(10, 5, ago=20, later=100), [])
        self.assertEqual(len(self.rules(10, 5, ago=20, later=40)), 1)

    def test_nothing_from_the_future(self):
        self.assertEqual(len(self.rules(10, 5, ago=0)), 1)
        with self.subTest("removed"):  # the clock was set back
            self.assertEqual(self.rules(10, 5, ago=-1), [])
        with self.subTest("came back"):
            self.assertEqual(self.rules(10, 5, back_ago=-1), [])

    def test_the_rule_that_removed_it_is_the_one_that_is_too_short(self):
        def rule(place, name, days=7):
            return {"from": place, "name": name, "days": days}

        # other rules removed them: one of their own each, or this one with other days
        self.assertEqual(self.rules(10, 5, rule=rule("path", "work/a1/build", 1)), [])
        self.assertEqual(self.rules(10, 5, rule=rule("id", "gradle-build", 1)), [])
        self.assertEqual(self.rules(10, 5, rule=rule("kind", "dev")), [])
        self.run_tool("policy", "set", "dev", "clean", "--older-than-days", "7")
        shown = json.loads(self.run_tool("suggest", "--json")[1])["rules_that_look_too_short"]
        self.assertEqual([r["id"] for r in shown], ["dev"])
        # one thing that a rule of its own removes again and again
        self.write("work/a 1/build.gradle", 10)
        self.write("work/a 1/build/out", 2 * MB)
        self.run_tool("scan")
        rc, out = self.run_tool("policy", "set", "~/work/a 1/build", "clean", "--older-than-days", "7")
        self.assertEqual(rc, 0, out)
        shown = self.rules(10, 5, rule=rule("path", "work/a 1/build"))
        self.assertEqual([r["id"] for r in shown], ["~/work/a 1/build"])
        self.assertIn("policy set '~/work/a 1/build' clean --older-than-days 14",
                      self.run_tool("suggest")[1])

    def test_a_clean_notes_which_rule_removed_a_thing(self):
        self.run_tool("policy", "init")
        for name in "abcd":
            self.write(f"work/{name}/build.gradle", 10)
            self.write(f"work/{name}/build/out", 2 * MB)
        self.write("Library/Caches/example/blob", 2 * MB)
        self.write("Library/Developer/Xcode/DerivedData/x/blob", 2 * MB)
        self.run_tool("scan")
        self.run_tool("watch", "--no-notify", "--min-free-gb", "0", "--max-drop-gb", "9999")
        self.run_tool("policy", "set", "gradle-build", "clean", "--older-than-days", "7")
        self.run_tool("policy", "set", "~/work/b/build", "clean", "--older-than-days", "3")
        self.run_tool("policy", "set", "cache", "clean", "--older-than-days", "9")
        self.shift_clock(40)
        self.run_tool("scan")
        for more in (["--path", "work/c/build"], []):
            self.run_tool("clean", *more)
            rc, out = self.run_tool("clean", "--apply", *more)
            self.assertEqual(rc, 0, out)
        self.run_tool("watch", "--no-notify", "--min-free-gb", "0", "--max-drop-gb", "9999")
        cleaned = {r["path"][2:]: r["rule"] and tuple(r["rule"].values())
                   for r in self.tool.read_history(self.home)[-1]["cleaned"]}
        self.assertEqual(cleaned, {
            "work/a/build": ("id", "gradle-build", 7), "work/d/build": ("id", "gradle-build", 7),
            "work/b/build": ("path", "work/b/build", 3), "work/c/build": None,
            "Library/Caches/example": ("id", "library-caches", 30),
            "Library/Developer/Xcode/DerivedData/x": ("id", "xcode-derived-data", 30)})

    def test_only_rules_that_clean(self):
        self.rules(10, 5)
        self.run_tool("policy", "set", "gradle-build", "keep")
        self.assertNotIn("too short", self.run_tool("suggest")[1])
