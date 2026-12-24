"""Compare the two listings on the same files, including the facts clean relies on."""
import errno
import os
import struct
import subprocess
import unittest
from unittest.mock import patch

from helpers import HomeTestCase


class Sizes(HomeTestCase):
    def copy(self, src, dest):
        subprocess.run(["cp", "-c", src, dest], check=True)

    @unittest.skipUnless(os.uname().sysname == "Darwin", "macOS attributes")
    def test_listing(self):
        self.write("empty", 0)
        with open(self.write("sparse", 0), "wb") as f:
            f.seek(50000000)
            f.write(b"x")
        original = self.write("café\nfile", 2000000)
        subprocess.run(["ditto", "--hfsCompression", original, self.write("compressed", 0)],
                       check=True)
        self.assertLess(os.stat(self.home + "/compressed").st_blocks * 512, 2000000)
        with open(self.write("fork") + "/..namedfork/rsrc", "wb") as f:
            f.write(b"x" * 50000)
        subprocess.run(["xattr", "-w", "example.large", "x" * 60000, self.write("attr")],
                       check=True)
        self.mkdir("folder")
        os.symlink(original, self.home + "/link")
        os.link(original, self.home + "/hard")
        self.copy(original, self.home + "/copy")
        dev = os.stat(self.home).st_dev
        expected = sorted(self.tool._stat_entries(self.home, dev))
        actual = sorted(self.tool._bulk_entries(self.home))
        self.assertEqual([r[:8] for r in actual], [r[:8] for r in expected])
        with patch.object(self.tool, "_bulk_entries", side_effect=OSError(errno.ENOTSUP, "")):
            self.assertEqual(sorted(self.tool._entries(self.home, dev)), expected)

    def test_one_error(self):
        t = self.tool
        data = struct.pack("<7IiI4s", 40, 0xa0000001, 0, 0, 0, 0, errno.EACCES, 8, 4, b"bad")
        self.assertEqual(list(t._unpack_entries(data, 1))[0][:2], ("bad", "permission"))

    @unittest.skipUnless(os.uname().sysname == "Darwin", "APFS copies")
    def test_copies_and_old_scan(self):
        src = self.write("Downloads/file", 2000000)
        self.copy(src, self.mkdir("other/a/b") + "/copy")
        scan, items = self.scan()
        size = os.stat(src).st_blocks * 512
        self.assertEqual(scan["measured_bytes"], size)
        self.assertEqual(sum(scan["kinds"].values()), size)
        for row in items.values():
            self.assertEqual(row["bytes"], size)
            self.assertEqual(row["on_disk"], size // 2)
        old = dict(scan, kinds=scan["kinds"].copy(), items=[{k: v for k, v in r.items() if k != "on_disk"}
                                for r in items.values()])
        for k in old["kinds"]:
            old["kinds"][k] = sum(r["bytes"] for r in old["items"] if r["kind"] == k)
        self.tool.CHANGE_MIN_BYTES = 1
        diff = self.tool.diff_scans(old, scan)
        self.assertFalse(diff["shrunk"])
        self.assertFalse(any(diff["kinds"].values()))

    def test_share(self):
        with patch.object(self.tool, "_private_size", return_value=400000) as own:
            self.assertEqual(self.tool._share(".", "a", 4000, 2), (2000, 0))
            own.assert_not_called()
            self.assertEqual(self.tool._share(".", "a", 1000000, 2), (700000, 400000))
            own.return_value = 1000001
            self.assertEqual(self.tool._share(".", "a", 1000000, 2), (1000000, 1000000))

    def test_unknown_private_size_promises_no_space_for_one_copy(self):
        with patch.object(self.tool, "_private_size", return_value=None):
            self.assertEqual(self.tool._share(".", "a", 1000000, 2), (1000000, 0))

    def test_paper_note_and_first_seen(self):
        old = {"bytes": 3000000000}
        row = dict(old, on_disk=1200000000)
        self.assertIn("3.0 GB in Finder", self.tool._size_text(row))
        self.assertNotIn("Finder", self.tool._size_text(dict(old, on_disk=2500000000)))
        self.assertNotIn("Finder", self.tool._size_text(dict(bytes=10000000000, on_disk=9000000000)))
        entry = {}
        self.tool._remember_size(entry, "first", old)
        self.assertEqual(self.tool._growth(row, entry, "first"), 0)
        self.tool._remember_size(entry, "first", row)
        self.assertEqual(self.tool._growth(dict(row, on_disk=1500000000), entry, "first"),
                         300000000)

    @unittest.skipUnless(os.uname().sysname == "Darwin", "APFS copies")
    def test_private_and_outside(self):
        src = self.write("secret/a/file")
        self.copy(src, self.mkdir("secret/b") + "/copy")
        self.copy(src, self.mkdir("Applications") + "/other")
        size = os.stat(src).st_blocks * 512
        scan = self.tool.scan_home(self.home, 60, private=["secret"])
        row = next(r for r in scan["items"] if r["kind"] == "private")
        self.assertEqual(row["bytes"], 2 * size)
        self.assertEqual(row["on_disk"], 2 * round(size / 3))
        outside = self.tool.scan_outside(self.home, self.home, 60, 20)
        self.assertEqual(outside["on_disk"], round(size / 3))
        self.assertEqual(outside["locations"][0]["biggest_inside"][0]["on_disk"], round(size / 3))

    @unittest.skipUnless(os.uname().sysname == "Darwin", "APFS copies")
    def test_recent_copies_keep_the_clean_log_readable(self):
        import json

        self.write("Library/Caches/old/file")
        src = self.write("Library/Caches/fresh/file", 2000000)
        self.copy(src, os.path.dirname(src) + "/copy")
        self.shift_clock(40)
        self.touch_future("Library/Caches/fresh", 39.9)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        plan = json.loads(self.run_tool("clean", "--json")[1])
        self.assertIsInstance(plan["used_recently"]["bytes"], int)
        self.assertEqual(self.run_tool("clean", "--apply")[0], 0)
        self.assertNotIn("damaged", self.run_tool("clean", "--log")[1])
        self.run_tool("policy", "set", "moved-to-trash", "clean")
        self.lsof()
        self.shift_clock(10)
        self.run_tool("scan")
        self.assertTrue(json.loads(self.run_tool("clean", "--json")[1])["trash"]["delete"])

    @unittest.skipUnless(os.uname().sysname == "Darwin", "APFS copies")
    def test_whole_clean_list(self):
        import json

        a, b = ("Library/Caches/" + n for n in ("one", "two"))
        src = self.write(a + "/deep/file", 2000000)
        self.copy(src, self.mkdir(b) + "/copy")
        size = os.stat(src).st_blocks * 512
        self.shift_clock(40)
        for args in (("policy", "init"), ("policy", "set", "moved-to-trash", "clean"), ("scan",)):
            self.assertEqual(self.run_tool(*args)[0], 0)
        one = json.loads(self.run_tool("clean", "--path", a, "--json")[1])
        self.assertEqual(one["remove_bytes"], 0)
        self.assertEqual(one["remove"][0]["on_disk"], size / 2)
        both = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual(both["remove_bytes"], size)
        self.assertEqual(both["frees_now"], 0)
        self.assertEqual(both["frees_after_trash"], size)
        self.assertNotIn("_blocks", str(both))
        self.assertIn("in 7 days", self.run_tool("clean")[1])
        self.assertEqual(self.run_tool("clean", "--apply")[0], 0)
        log = json.loads(self.run_tool("clean", "--log", "--json")[1])[-1]
        self.assertEqual(log["frees_after_trash"], size)
        self.assertEqual(log["frees_now"], 0)
        self.lsof()
        due = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual(due["frees_now"], size)

    def test_hard_links_across_units(self):
        a = self.write("cache/a/file")
        os.link(a, self.mkdir("cache/b") + "/link")
        root = ("cache",)
        t = self.tool
        units = t.measure_many(self.home, [root], 60, 20, units={root: [""]})[root]["units"]
        rows = [dict(rel="/".join(key), bytes=m["bytes"]) for key, m in units.items()]
        blocks = {"/".join(key): m["shared"] for key, m in units.items()}
        self.assertEqual(t._freed(rows, blocks), os.stat(a).st_blocks * 512)
        for row in rows:
            self.assertEqual(t._freed([row], blocks), 0)

    def walk_messages(self, root=(), private=()):
        import json
        from unittest.mock import Mock

        t, out = self.tool, Mock()
        job = dict(roots=[root], match=True, private=private)
        with patch.object(t, "_Out", return_value=out), patch.object(t.signal, "signal"), \
                patch.object(t.sys, "stdin", [json.dumps(job)]):
            t.walker_main(self.home)
        return [c.args[0] for c in out.send.call_args_list]

    @unittest.skipUnless(os.uname().sysname == "Darwin", "APFS copies")
    def test_rewritten_copy(self):
        import json

        t = self.tool
        src = self.write("Downloads/file", 4000000)
        target = self.mkdir("Library/Caches/app") + "/copy"
        self.copy(src, target)
        with open(target, "r+b") as f:
            f.write(os.urandom(1000000))
            f.flush()
            os.fsync(f.fileno())
        own = t._private_size(target)
        size = os.stat(target).st_blocks * 512
        self.assertTrue(0 < own < size)
        share = own + (size - own) // 2
        self.assertEqual(t._file_share(target, os.stat(target))[0], share)
        self.shift_clock(40)
        self.run_tool("policy", "init")
        self.run_tool("policy", "set", "moved-to-trash", "clean")
        self.run_tool("scan")
        plan = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual(plan["remove"][0]["on_disk"], share)
        self.assertEqual(plan["frees_after_trash"], own)
        minimum = "at least " + t.fmt_bytes(own)
        self.assertIn("Trash frees " + minimum, self.run_tool("clean")[1])
        self.assertIn(minimum, self.run_tool("clean", "--apply")[1])
        self.assertIn(minimum, self.run_tool("clean", "--log")[1])
        self.lsof()
        self.shift_clock(10)
        self.assertIn("Estimated space freed now: " + minimum, self.run_tool("clean")[1])

    @unittest.skipUnless(os.uname().sysname == "Darwin", "macOS attributes")
    def test_heartbeat_while_listing(self):
        t = self.tool
        for i in range(120):
            self.write("big/" + str(i), 0)
        root = ("big",)
        with patch.object(t, "_buffer", t.ctypes.create_string_buffer(4096)):
            for private in ([], [root]):
                messages = self.walk_messages(root, private)
                end = next(i for i, m in enumerate(messages) if "d" in m)
                self.assertGreater(messages[:end].count({"h": 1}), 1)
                if private:
                    self.assertNotIn("e", messages[end])

    def test_vanished_marker_is_not_an_error(self):
        t = self.tool
        self.write("gradle/.git")
        self.write("gradle/" + t.VERSION_CATALOG)
        real = os.lstat

        def vanish(path, *args, **kwargs):
            if os.path.basename(path) in (".git", t.VERSION_CATALOG):
                raise FileNotFoundError(errno.ENOENT, "gone")
            return real(path, *args, **kwargs)

        with patch.object(os, "lstat", vanish):
            messages = self.walk_messages(("gradle",))
        listing = next(m for m in messages if "d" in m)
        self.assertNotIn("x", listing)
        self.assertEqual(listing["e"], [])

    @unittest.skipUnless(os.uname().sysname == "Darwin", "macOS path limit")
    def test_too_long_path_keeps_container(self):
        import json

        cache = "Library/Caches/example"
        path = self.mkdir(cache)
        name = "x" * 200
        fd = os.open(path, os.O_RDONLY)
        try:
            while len(os.fsencode(path)) <= 1024:
                os.mkdir(name, dir_fd=fd)
                child = os.open(name, os.O_RDONLY, dir_fd=fd)
                os.close(fd)
                fd = child
                path += "/" + name
        finally:
            os.close(fd)
        self.shift_clock(40)
        self.run_tool("policy", "init")
        self.run_tool("scan")
        data = json.loads(self.run_tool("clean", "--json")[1])
        self.assertEqual(data["remove"], [])
        self.assertIn(cache, [r["rel"] for r in data["left_alone"]])
        measured = self.tool.measure_many(self.home, [tuple(cache.split("/"))], 60, 20)
        self.assertTrue(measured[tuple(cache.split("/"))]["unreadable"])
