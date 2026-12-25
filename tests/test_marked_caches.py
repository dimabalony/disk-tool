"""A folder is a cache when the program that filled it says so (CACHEDIR.TAG)."""

import contextlib
import json
import os
import subprocess
import unittest
from unittest.mock import patch

from helpers import HAS_GIT, HomeTestCase, git, load_tool

LINE = b"Signature: 8a477f597d28d172789f06886806bc55"
MB = 10 ** 6
SPOT = "work/tool/store"


class Marked(HomeTestCase):
    def mark(self, folder, text=LINE + b"\n# made by a test\n", size=2 * MB):
        """A marked folder in a project."""
        self.write(folder + "/blob", size)
        self.write(os.path.join(os.path.dirname(folder), "build.gradle"), 10)
        path = os.path.join(self.home, folder, "CACHEDIR.TAG")
        if text is not None:
            with open(path, "wb") as f:
                f.write(text)
        return path

    def marked(self):
        return {rel for rel, r in self.scan()[1].items() if r["id"] == "marked-cache"}

    def test_the_right_first_line(self):
        self.mark(SPOT)
        self.mark("work/exact", LINE)
        self.mark(".cached/deep/store")
        self.mark("Documents/tool/store")
        items = self.scan()[1]
        self.assertEqual(self.marked(), {SPOT, "work/exact", ".cached/deep/store"})
        self.assertEqual((items[SPOT]["kind"], items["work"]["kind"]), ("cache", "unknown"))
        self.assertGreater(items[SPOT]["bytes"], 2 * MB)
        self.assertLess(items["work"]["bytes"], MB)  # its bytes count once

    def test_no_other_first_line(self):
        for n, text in enumerate((b"", LINE[:-1], LINE.lower(), b" " + LINE, b"\n" + LINE,
                                  b"\xef\xbb\xbf" + LINE, LINE[:-1] + b"6")):
            self.mark(f"work/other{n}", text)
        self.assertEqual(self.marked(), set())

    def test_the_marker_must_be_a_plain_file(self):
        real = self.mark(SPOT)
        os.symlink(real, self.mark("work/link", None))
        os.mkdir(self.mark("work/folder", None))
        pipe = self.mark("work/pipe", None)
        os.mkfifo(pipe)
        fd = os.open(pipe, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, fd)
        os.write(fd, LINE)
        self.assertEqual(self.marked(), {SPOT})

    def test_another_name_does_not_count(self):
        os.rename(self.mark(SPOT), os.path.join(self.home, SPOT, "CACHEDIR.TXT"))
        self.assertEqual(self.marked(), set())

    def test_where_it_does_not_count(self):
        self.write("work/app/build.gradle", 10)
        self.write("work/web/package.json", 10)
        self.run_tool("private", "add", "work/client")
        with open(os.path.join(self.home, "CACHEDIR.TAG"), "wb") as f:
            f.write(LINE)  # the home folder itself
        for folder in ("top", "Documents", ".hidden", "work/app/build", "work/app/build/part",
                       "work/web/node_modules/.cache/x", "work/client", "work/client/deep",
                       "Library/Caches/example/part", "Library/Application Support/x/y",
                       "Applications/deep/x", "work/Some.app/Contents/x", ".Trash/old/x",
                       ".npm/_cacache/x"):
            self.mark(folder)
        self.assertEqual(self.marked(), set())
        self.run_tool("scan")
        with open(os.path.join(self.tool.state_dir(self.home), "latest.json")) as f:
            self.assertNotIn("client/deep", f.read())

    def test_where_no_marker_is_even_read(self):
        self.write("a/build.gradle", 10)
        self.mkdir("plain/b")
        for rel in ("", "top", "Library/a/b", ".Trash/a", "Applications/a", "a/B.app/c", "plain/b"):
            self.assertIsNone(self.tool._marked_place(self.home, tuple(filter(None, rel.split("/")))), rel)
        self.assertEqual(self.tool._marked_place(self.home, ("a", "b", "c")), "a")
        self.assertEqual(self.tool._marked_place(self.home, (".hidden", "b")), "")

    def test_one_in_another_is_one(self):
        self.mark("work/outer")
        self.mark("work/outer/in/ner")
        self.assertEqual(self.marked(), {"work/outer"})

    def rule(self, **paths):
        """The policy with a rule for marked caches, and one for each of `paths`."""
        self.run_tool("policy", "init")
        with open(self.tool.policy_path(self.home), "w") as f:
            clean = {"action": "clean", "older_than_days": 30}
            json.dump(dict(self.tool.default_policy(), items={"marked-cache": clean},
                           paths={p: clean if rule == "clean" else {"action": rule}
                                  for p, rule in paths.items()}), f)

    def applied(self):
        """What a clean 40 days from now says, after a scan and a dry run."""
        self.shift_clock(40)
        for command in (["scan"], ["clean"], ["clean", "--apply"]):
            rc, out = self.run_tool(*command)
            self.assertEqual(rc, 0, out)
        return out

    def there(self, *rels):
        return [rel for rel in rels if os.path.isdir(os.path.join(self.home, rel))]

    def repository(self, rel):
        """One whose work is all saved elsewhere, as far as git can tell."""
        path = self.mkdir(rel)
        self.write(rel + "/src.txt", 10)
        git(path, "init")
        git(path, "add", "src.txt")
        git(path, "commit", "-m", "x")
        git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
        return path

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_no_repository_and_none_of_gits_own_files_is_a_cache(self):
        for rel in ("work/app", "work/caps", "work/itself", "work/outer/deep/inner"):
            self.repository(rel)
        os.rename(os.path.join(self.home, "work/caps/.git"), os.path.join(self.home, "work/caps/.GIT"))
        git(self.mkdir("work/bare"), "init", "--bare")
        git(self.mkdir("work/around/x"), "init", "--bare")
        git(os.path.join(self.home, "work/app"), "worktree", "add", "--detach",
            os.path.join(self.home, "work/linked"))
        git(os.path.join(self.home, "work/app"), "worktree", "add", "--detach",
            os.path.join(self.home, "work/holds/w"))
        git(self.mkdir("work/bare2"), "init", "--bare")
        marked = ["work/app/.git/objects", "work/caps/.GIT/objects", "work/itself", "work/outer",
                  "work/bare", "work/around", "work/linked", "work/holds", "work/bare2/objects",
                  "work/odd/.GIT/part"]
        for rel in marked:
            with open(self.write(rel + "/CACHEDIR.TAG", 0), "wb") as f:
                f.write(LINE)
        self.write("work/build.gradle", 10)  # all of it is in a project
        self.repository("code/app")
        self.mark("code/app/deep/store")
        os.unlink(os.path.join(self.home, "code/app/deep/build.gradle"))  # one by its .git alone
        self.mark("work/modules")
        self.write("work/modules/x/package.json", 10)
        self.repository("work/modules/x/node_modules/deep")
        self.mark(SPOT)
        self.assertEqual(self.marked(), {SPOT, "code/app/deep/store"})
        self.rule(**{rel: "clean" for rel in marked})
        self.applied()
        self.assertEqual(self.there(SPOT, *marked), marked)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_what_comes_into_it_right_before_the_move(self):
        self.mark("work/a", size=3 * MB)
        self.mark("work/b")
        self.mark("work/c")
        self.mark("work/d")
        self.mark("work/e")
        self.rule()
        remove_item = self.tool.remove_item

        def meanwhile(*args, **kwargs):
            if self.there("work/a"):
                self.repository("work/b/deep")
                git(self.mkdir("work/c/x"), "init", "--bare")
                self.write("work/e/w/.git", 10)  # as a worktree or a submodule has it
                self.write("work/d/app/package.json", 10)
                self.write("work/d/app/node_modules/m/index.js", 10)
            return remove_item(*args, **kwargs)

        with patch.object(self.tool, "remove_item", meanwhile):
            out = self.applied()
        self.assertEqual(self.there(*(f"work/{n}" for n in "abcde")),
                         [f"work/{n}" for n in "bcde"], out)
        self.assertIn("it holds ~/work/d/app/node_modules, which has a rule of its own", out)
        self.assertEqual(out.count("it holds a git repository or an app"), 3, out)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_what_holds_a_thing_with_another_rule_stays_whole(self):
        for name in ("kept", "asked", "modules", "worktree", "nothing"):
            self.mark(f"work/{name}")
        self.write("work/modules/app/package.json", 10)
        self.write("work/modules/app/node_modules/m/index.js")
        self.mark("work/kept/child")
        self.run_tool("scan")
        self.rule(**{"work/kept/child": "keep", "work/asked/not/in/any/scan": "ask"})
        git(self.repository("other"), "worktree", "add", "--detach",
            os.path.join(self.home, "work/worktree/w"))
        git(os.path.join(self.home, "other"), "worktree", "lock",
            os.path.join(self.home, "work/worktree/w"))
        out = self.applied() + self.run_tool("clean")[1]
        self.assertEqual(self.there(*(f"work/{n}" for n in ("kept/child", "asked", "worktree/w",
                                                            "modules/app/node_modules", "nothing"))),
                         ["work/kept/child", "work/asked", "work/worktree/w",
                          "work/modules/app/node_modules"], out)
        self.assertIn("it holds ~/work/kept/child, which has a rule of its own", out)
        self.assertIn("it holds ~/work/asked/not/in/any/scan, which has a rule of its own", out)

    def test_what_holds_a_thing_with_any_rule_of_its_own_stays_whole(self):
        for rel in (".tool/store", "work/output", "work/path", "work/idle"):
            self.mark(rel)
        # a project in a hidden folder, which is no item of its own
        self.write(".tool/store/package.json", 10)
        self.write(".tool/store/node_modules/x/index.js")
        # output that waits longer than the marked folder around it
        self.write("work/output/build.gradle", 10)
        self.write("work/output/build/o")
        self.rule(**{"work/path/deep/er": "clean"})
        self.run_tool("policy", "set", "node-modules", "keep")
        self.run_tool("policy", "set", "gradle-build", "clean", "--older-than-days", "90")
        out = self.applied() + self.run_tool("clean")[1]
        self.assertEqual(self.there(".tool/store/node_modules", "work/output/build", "work/path",
                                    "work/idle"),
                         [".tool/store/node_modules", "work/output/build", "work/path"], out)
        for held in (".tool/store/node_modules", "work/output/build", "work/path/deep/er"):
            self.assertIn(f"it holds ~/{held}, which has a rule of its own", out)

    def test_a_problem_that_is_gone_when_asked_again(self):
        self.mark(SPOT)
        self.rule()
        self.shift_clock(40)
        self.run_tool("scan")
        answers = iter(["a problem"])
        with patch.object(self.tool, "marked_problem", lambda *args: next(answers, None)):
            rows = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual([r["reason"] for r in rows["left_alone"]], ["a problem"])

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_program_in_its_project_keeps_it(self):
        """Also when the scan has no output of that project and so does not know it."""
        self.write("work/package.json", 10)
        self.repository("code")
        for rel in ("work/store", "code/part/store", ".tool/store", "idle/store"):
            self.write(rel + "/blob", 2 * MB)
            with open(self.write(rel + "/CACHEDIR.TAG", 0), "wb") as f:
                f.write(LINE)
        self.write("code/part/package.json", 10)
        self.write("idle/package.json", 10)
        # in a checkout the whole of it counts; a hidden folder without a project only itself
        self.lsof(os.path.join(self.home, "work"), os.path.join(self.home, "code/elsewhere"),
                  os.path.join(self.home, ".tool"))
        self.rule()
        out = self.applied() + self.run_tool("clean")[1]
        self.assertEqual(self.there("work/store", "code/part/store", ".tool/store", "idle/store"),
                         ["work/store", "code/part/store"], out)
        for project in ("work", "code"):
            self.assertIn(f"a running program uses its project ~/{project}\n", out)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_an_empty_git_file_is_no_checkout(self):
        self.repository("work")
        self.mark("work/inner/store")
        self.write("work/inner/.git", 0)
        self.lsof(os.path.join(self.home, "work"))
        self.rule()
        self.applied()
        self.assertEqual(self.there("work/inner/store"), ["work/inner/store"])
        self.assertIn("a running program uses its project ~/work\n", self.run_tool("clean")[1])

    def test_a_project_that_is_gone_at_the_last_look(self):
        self.rule()
        self.shift_clock(40)
        for asked in ("git_check", "files_in_use"):  # before the running programs, and meanwhile
            with self.subTest(asked=asked):
                self.mark("work/store")
                self.mark(".tool/store")
                os.unlink(os.path.join(self.home, ".tool/build.gradle"))
                self.run_tool("scan")
                self.run_tool("clean")
                real, last = getattr(self.tool, asked), self.tool.check_again

                def gone(*args):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(os.path.join(self.home, "work/build.gradle"))
                    return real(*args)

                def check_again(home, scan, row, *args, **how):
                    with patch.object(self.tool, asked, gone if row["rel"] == "work/store" else real):
                        return last(home, scan, row, *args, **how)
                with patch.object(self.tool, "check_again", check_again), patch.object(
                        self.tool, "LOOK_MAX_AGE", -1):
                    out = self.run_tool("clean", "--apply")[1]
                self.assertEqual(self.there("work/store", ".tool/store"), ["work/store"], out)
                self.assertIn("counts only in a project or a hidden folder", out)

    def at_the_last_look(self, rel, asked, change):
        """What a clean says when `change` happens while the last look at `rel` asks `asked`."""
        self.run_tool("scan")
        self.run_tool("clean")
        real, last = getattr(self.tool, asked), self.tool.check_again

        def meanwhile(*args):
            change()
            return real(*args)

        def check_again(home, scan, row, *args, **how):
            with patch.object(self.tool, asked, meanwhile if row["rel"] == rel else real):
                return last(home, scan, row, *args, **how)
        with patch.object(self.tool, "check_again", check_again), patch.object(
                self.tool, "LOOK_MAX_AGE", -1):
            return self.run_tool("clean", "--apply")[1]

    def test_a_mark_that_goes_while_git_is_asked(self):
        self.rule()
        self.shift_clock(40)

        def overwrite():
            with open(tag, "wb") as f:
                f.write(b"x" * len(LINE))
        for change in (lambda: os.unlink(tag), overwrite):
            with self.subTest(change=change):
                tag = self.mark("work/store")
                out = self.at_the_last_look("work/store", "git_check", change)
                self.assertEqual(self.there("work/store"), ["work/store"], out)
                self.assertIn("its CACHEDIR.TAG is gone", out)

    def test_another_project_after_the_look_at_programs(self):
        self.rule()
        self.shift_clock(40)
        self.write("work/package.json", 10)
        self.mark("work/sub/store")
        self.lsof(os.path.join(self.home, "work"))  # not in work/sub, which is a project too
        out = self.at_the_last_look("work/sub/store", "files_in_use", lambda: os.unlink(
            os.path.join(self.home, "work/sub/build.gradle")))
        self.assertEqual(self.there("work/sub/store"), ["work/sub/store"], out)
        self.assertIn("its project changed while the clean ran", out)

    def test_not_in_a_library_with_other_capitals(self):
        for top in ("library", "APPLICATIONS"):
            self.mark(f"{top}/tool/store")
            self.write(f"{top}/web/package.json", 10)
            self.write(f"{top}/web/node_modules/m/index.js")
        items = self.scan()[1]
        self.assertEqual({r["id"] for r in items.values()} & {"marked-cache", "node-modules"}, set())

    def test_a_rule_for_all_caches_does_not_reach_it(self):
        self.mark(SPOT, size=6 * MB)
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "cache", "clean", "--older-than-days", "30")
        self.applied()
        self.assertEqual(self.there(SPOT), [SPOT])
        self.tool.SUGGEST_MIN_BYTES = 5 * MB
        self.assertIn("policy set marked-cache clean", self.run_tool("suggest")[1])

    def test_only_in_projects_and_hidden_folders_and_never_with_an_app(self):
        apps = ["work/Foo.APP/Contents", "work/outer"]
        self.write("work/outer/bin/Test.App/Contents/blob")
        own = [f"{top}/tax" for top in (
            "Documents", "Desktop", "Downloads", "Movies", "Music", "Pictures", "Public", "Dropbox",
            "OneDrive - Example", "Google Drive", "Library/Mobile Documents")]
        for rel in own + apps:
            self.mark(rel)
        self.mark("plain/no/project")
        os.unlink(os.path.join(self.home, "plain/no/build.gradle"))
        self.mark(SPOT)
        self.mark(".hidden/tool")
        self.assertEqual(self.marked(), {SPOT, ".hidden/tool"})
        self.rule()
        self.applied()
        self.assertEqual(self.there(SPOT, ".hidden/tool", "plain/no/project", *own, *apps),
                         ["plain/no/project", *own, *apps])

    def test_ask_until_there_is_a_rule(self):
        self.mark(SPOT)
        self.run_tool("policy", "init")
        self.shift_clock(100)
        self.assertEqual(self.plan(), [])
        self.assertIn(SPOT, self.run_tool("undecided")[1])
        self.run_tool("policy", "set", "marked-cache", "clean")
        self.assertEqual(self.plan(), [SPOT])
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(os.path.join(self.home, SPOT)))
        self.assertTrue(os.path.exists(os.path.join(self.home, "work")))

    def plan(self):
        self.run_tool("scan")
        return [r["rel"] for r in json.loads(self.run_tool("clean", "--json")[1])["remove"]]

    def test_a_marker_that_goes(self):
        marker = self.mark(SPOT)
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "marked-cache", "clean")
        self.shift_clock(100)
        self.assertEqual(self.plan(), [SPOT])
        changed = os.lstat(os.path.dirname(marker)).st_mtime
        os.unlink(marker)
        os.utime(os.path.dirname(marker), (changed, changed))
        rc, out = self.run_tool("clean", "--apply")
        self.assertIn("its CACHEDIR.TAG is gone", out)
        self.assertTrue(os.path.exists(os.path.join(self.home, SPOT, "blob")))
        self.assertIn("its CACHEDIR.TAG is gone", self.run_tool("clean")[1])
        self.assertEqual(self.marked(), set())

    def test_a_marker_that_is_another_file_now(self):
        marker = self.mark(SPOT)
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "marked-cache", "clean")
        self.shift_clock(100)
        self.assertEqual(self.plan(), [SPOT])
        with open(marker, "wb") as f:
            f.write(b"x" * 60)
        self.run_tool("clean", "--apply")
        self.assertTrue(os.path.exists(os.path.join(self.home, SPOT, "blob")))


class MaybeACache(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.tool.MAYBE_CACHE_BYTES = 2 * MB

    def hints(self):
        rc, out = self.run_tool("undecided", "--json")
        self.assertEqual(rc, 0, out)
        return {r["path"][2:]: r.get("may_be_a_cache") for r in json.loads(out)["items"]}

    def test_hints_are_shown_and_never_acted_on(self):
        for folder, size in (("plain", 3), ("kept-out", 3), ("small-cache", 1), ("OldCaches", 3)):
            self.write(folder + "/blob", size * MB)
        out = os.path.join(self.home, "kept-out")
        subprocess.run(["/usr/bin/xattr", "-w", "com.apple.metadata:com_apple_backup_excludeItem",
                        "com.apple.backupd", out], check=True)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        self.assertEqual(self.hints(), {
            "plain": None, "small-cache": None, "kept-out": "its app keeps it out of backups",
            "OldCaches": "its name says so"})
        text = self.run_tool("undecided")[1]
        self.assertIn("may be a cache: its app keeps it out of backups", text)
        for target in ("unknown", "user", "~/kept-out"):
            self.assertEqual(self.run_tool("policy", "set", target, "clean")[0], 2, target)
        self.shift_clock(1000)
        self.assertEqual(json.loads(self.run_tool("clean", "--json")[1])["remove"], [])

    def test_from_100_mb(self):
        self.assertEqual(load_tool().MAYBE_CACHE_BYTES, 100 * MB)


if __name__ == "__main__":
    unittest.main()
