"""A folder is a cache when the program that filled it says so (CACHEDIR.TAG)."""

import json
import os
import subprocess
import unittest

from helpers import HomeTestCase, load_tool

LINE = b"Signature: 8a477f597d28d172789f06886806bc55"
MB = 10 ** 6
SPOT = "work/tool/store"


class Marked(HomeTestCase):
    def mark(self, folder, text=LINE + b"\n# made by a test\n", size=2 * MB):
        self.write(folder + "/blob", size)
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
        self.assertEqual(self.marked(), {SPOT, "work/exact", ".cached/deep/store",
                                         "Documents/tool/store"})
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
        for rel in ("", "top", "Library/a/b", ".Trash/a", "Applications/a", "a/B.app/c"):
            self.assertFalse(self.tool._may_be_marked(tuple(filter(None, rel.split("/")))), rel)
        self.assertTrue(self.tool._may_be_marked(("a", "b")))

    def test_one_in_another_is_one(self):
        self.mark("work/outer")
        self.mark("work/outer/in/ner")
        self.assertEqual(self.marked(), {"work/outer"})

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
