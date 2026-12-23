"""What survives a clean, including a scheduled or interrupted one."""

import errno
import fcntl
import json
import os
import select
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from helpers import TOOL
from test_docker_volumes import DockerTestCase, anon


class CleanLogTest(DockerTestCase):
    def setUp(self):
        super().setUp()
        self.log = Path(self.tool.state_dir(self.home), "cleans.jsonl")
        self.ok("policy", "init")

    def ok(self, *args):
        rc, out = self.run_tool(*args)
        self.assertEqual(rc, 0, out)
        return out

    def test_scheduled_clean_names_what_went(self):
        self.ok("policy", "set", "docker-volumes", "clean")
        for n, by in enumerate(("launchd", "cron")):
            os.environ["DISK_TOOL_RUN_BY"] = by
            self.an_old_cache()
            self.volume(anon(n))
            self.ok("scan")
            self.ok("clean")
            self.ok("clean", "--apply")
            self.assertNotIn(anon(n), self.load()["volumes"])
            self.assertTrue(self.log.is_file())
            out = self.ok("clean", "--log", "1")
            for word in (by, "com.example.old", anon(n), "40.0 MB"):
                self.assertIn(word, out)

    def plan_cache(self):
        self.an_old_cache()
        self.ok("scan")
        self.ok("clean")

    def events(self):
        return [json.loads(line) for line in self.log.read_bytes().splitlines()]

    def test_terminal_trash_collision_and_read_only(self):
        self.assertEqual(json.loads(self.ok("clean", "--log", "--json")), [])
        self.assertFalse(self.log.exists())
        self.write(".Trash/com.example.old/existing")
        self.plan_cache()
        for flag in (["--apply"], ["--path", "Library/Caches/com.example.old"]):
            self.assertEqual(self.run_tool("clean", "--log", *flag)[0], 2)
        self.assertFalse(self.log.exists())
        self.ok("clean", "--apply")
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)
        before = self.log.stat().st_mtime_ns
        run, = json.loads(self.ok("clean", "--log", "--json"))
        self.assertEqual(self.log.stat().st_mtime_ns, before)
        self.assertEqual(run["by"], "terminal")
        self.assertTrue(run["finished"])
        self.assertTrue(run["free_before"] and run["free_after"])
        dest = run["results"][0]["trash"]
        self.assertTrue(dest.startswith("~/.Trash/com.example.old "))
        self.assertTrue(Path(self.home, dest[2:], "blob").exists())

    def test_nothing_removed_and_docker_missing(self):
        os.environ["DISK_TOOL_DOCKER"] = self.fake + "-missing"
        self.ok("policy", "set", "docker-volumes", "clean")
        self.ok("scan")
        self.ok("clean")
        self.ok("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertIn("docker was not found", out)
        self.assertIn("No removals confirmed", out)
        self.assertNotIn("did not finish", out)

    def test_failed_removal_and_private_add(self):
        self.plan_cache()
        with patch.object(self.tool, "_rename_new", side_effect=PermissionError), \
                patch.object(self.tool, "_delete", side_effect=PermissionError("hidden error")):
            self.ok("clean", "--apply")
        self.assertIn("could not remove it", self.ok("clean", "--log"))
        self.assertNotIn("hidden error", self.log.read_text())
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertIn("com.example.old", self.log.read_text())
        self.ok("private", "add", "Library/Caches")
        self.an_old_cache()
        self.ok("scan")
        self.ok("clean")
        self.ok("clean", "--apply")
        self.assertNotIn("com.example.old", self.log.read_text())
        self.assertIn("~/Library/Caches", self.ok("clean", "--log"))
        self.ok("private", "add", "Library")
        self.assertNotIn("Library/Caches", self.log.read_text())

    def test_private_history_is_hidden_even_if_the_rewrite_fails(self):
        self.plan_cache()
        self.ok("clean", "--apply")
        with patch.object(self.tool.tempfile, "NamedTemporaryFile",
                          side_effect=OSError(errno.ENOSPC, "disk full")):
            rc, out = self.run_tool("private", "add", "Library/Caches")
        self.assertNotEqual(rc, 0)
        self.assertIn("try again", out)
        self.assertIn("com.example.old", self.log.read_text())
        for flags in ([], ["--json"]):
            self.assertNotIn("com.example.old", self.ok("clean", "--log", *flags))
        self.ok("private", "add", "Library/Caches")
        self.assertNotIn("com.example.old", self.log.read_text())

    def test_cannot_start_does_not_remove_anything(self):
        self.ok("policy", "set", "docker-volumes", "clean")
        self.volume(anon(1))
        self.plan_cache()
        self.log.mkdir()
        rc, out = self.run_tool("clean", "--apply")
        self.assertNotEqual(rc, 0)
        self.assertIn("cannot write the clean log", out)
        self.assertIn(anon(1), self.load()["volumes"])
        self.assertTrue(Path(self.home, "Library/Caches/com.example.old").exists())

    def test_full_disk_mid_line_then_space_returns(self):
        self.plan_cache()
        write = os.write
        calls = []

        def full(fd, data):
            if not isinstance(data, bytearray):
                return write(fd, data)
            calls.append(1)
            if len(calls) == 1:
                return write(fd, data[:8])
            if len(calls) == 2:
                raise OSError(errno.ENOSPC, "no space")
            return write(fd, data)

        with patch.object(os, "write", full):
            self.assertIn("Disk full", self.ok("clean", "--apply"))
        self.assertEqual([e["event"] for e in self.events()], ["start", "result", "end"])
        self.assertIn("moved to the Trash", self.ok("clean", "--log"))

    def interrupt_clean(self):
        for n in range(3):
            self.write(f"Library/Caches/com.example.{n}/file", 200000)
        self.ok("scan")
        self.ok("clean")
        # Kill a separate process after its second durable result, without unwinding.
        child = """
import os, signal, sys
from helpers import load_tool
t = load_tool()
now = t._now
t._now = lambda: now() + 40 * 86400
write = t.CleanLog.write
count = 0
def stop(self, event, items=(), **fields):
    global count
    write(self, event, items, **fields)
    count += sum(bool(r.get("removed")) for r in items)
    if count == 2:
        os.kill(os.getpid(), signal.SIGKILL)
t.CleanLog.write = stop
t.main(["clean", "--apply", "--home", sys.argv[1]])
"""
        proc = subprocess.run([sys.executable, "-c", child, self.home],
                              cwd=os.path.dirname(__file__))
        self.assertEqual(proc.returncode, -signal.SIGKILL)

    def test_killed_after_two_removals(self):
        self.interrupt_clean()
        self.assertEqual([e["event"] for e in self.events()], ["start", "result", "result"])
        out = self.ok("clean", "--log")
        self.assertIn("did not finish", out)
        self.assertEqual(out.count("moved to the Trash"), 2)
        self.assertEqual(len(list(Path(self.home, "Library/Caches").iterdir())), 1)
        remaining, = Path(self.home, "Library/Caches").iterdir()
        self.assertEqual(out.count("planned, result not known:"), 1)
        self.assertIn("planned, result not known: path ~/Library/Caches/" + remaining.name, out)

    def test_wait_for_clean_is_announced_before_lock_is_released(self):
        self.ok("scan")
        for command in ("clean", "scan"):
            with self.subTest(command=command):
                lock = os.open(self.log.parent, os.O_RDONLY)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    proc = subprocess.Popen([sys.executable, TOOL, command, "--json", "--home", self.home],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                    ready, _, _ = select.select([proc.stderr], [], [], 4)
                    waiting = proc.poll() is None
                finally:
                    os.close(lock)
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err)
                self.assertTrue(ready and waiting, "silent while waiting for the lock")
                self.assertEqual(err, "another disk-tool run is busy, waiting for it to finish\n")

    def test_newest_run_survives_even_when_larger_than_limit(self):
        self.plan_cache()
        self.ok("clean", "--apply")
        first = self.events()[0]["run_id"]
        shutil.rmtree(Path(self.home, ".Trash"))  # what waits there is kept (test_trash)
        self.tool.CLEAN_LOG_BYTES = 1
        self.plan_cache()
        self.ok("clean", "--apply")
        self.assertEqual([e["event"] for e in self.events()], ["start", "result", "end"])
        self.assertNotIn(first, self.log.read_text())
        self.assertIn("moved to the Trash", self.ok("clean", "--log"))

    def test_text_groups_only_items_left_alone(self):
        self.ok("policy", "set", "docker-volumes", "clean")
        for n in range(4):
            self.volume(anon(n), size="40MB")
        self.plan_cache()
        for n in (0, 1):
            self.volume(anon(n), used=True)
        self.state["in_use_at_rm"] = [anon(2)]
        self.save()
        self.ok("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertIn("left alone, in use or gone: 2 (80.0 MB)", out)
        for n in (0, 1):
            self.assertNotIn(anon(n), out)
        for n in (2, 3):
            self.assertIn(anon(n), out)
        self.assertIn("removal not confirmed by Docker: volume " + anon(2), out)
        run, = json.loads(self.ok("clean", "--log", "--json"))
        self.assertEqual({r["name"] for r in run["results"] if r["kind"] == "volume"},
                         {anon(n) for n in range(4)})

    def test_concurrent_applies_keep_both_runs_and_one_removal(self):
        self.plan_cache()
        os.environ["DISK_TOOL_RUN_BY"] = "cron"
        self.ok("clean")
        child = """
import sys
from helpers import load_tool
t = load_tool()
now = t._now
t._now = lambda: now() + 40 * 86400
sys.exit(t.main(["clean", "--apply", "--home", sys.argv[1]]))
"""
        procs = [subprocess.Popen([sys.executable, "-c", child, self.home],
                                  env=dict(os.environ, DISK_TOOL_RUN_BY=by),
                                  cwd=os.path.dirname(__file__), stdout=subprocess.PIPE)
                 for by in ("terminal", "cron")]
        for proc in procs:
            out, _ = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, out)
        runs = json.loads(self.ok("clean", "--log", "--json"))
        self.assertEqual({r["by"] for r in runs if r["finished"]}, {"terminal", "cron"})
        self.assertEqual(sum(bool(i.get("removed")) for r in runs for i in r["results"]), 1)

    def test_limits_and_broken_tail(self):
        self.ok("scan")
        self.ok("clean")
        self.ok("clean", "--apply")
        data = self.log.read_bytes()
        key = self.events()[0]["run_id"].encode()
        self.log.write_bytes(b"".join(data.replace(key, str(i).encode()) for i in range(202)))
        self.tool.trim_clean_log(self.home)
        self.assertEqual(len(self.events()), 400)
        self.assertEqual(len(json.loads(self.ok("clean", "--log", "--json"))), 10)
        self.tool.CLEAN_LOG_BYTES = 3 * len(data)
        self.tool.trim_clean_log(self.home)
        self.assertLessEqual(self.log.stat().st_size, self.tool.CLEAN_LOG_BYTES)
        self.assertEqual([r["run_id"] for r in json.loads(self.ok("clean", "--log", "--json"))],
                         ["199", "200", "201"])
        self.tool.CLEAN_LOG_BYTES = 5000000
        with self.log.open("ab") as f:
            f.write(b'{}\n\xff\n{"broken"')
        self.ok("clean")
        self.ok("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertIn("damaged line", out)
        self.assertEqual(out.count("terminal"), 4)

    def test_interleaved_runs_and_malformed_result(self):
        self.plan_cache()
        self.ok("clean", "--apply")
        start, item, end = self.events()
        item["items"][0]["trash"] = []
        self.log.write_text("".join(json.dumps(e) + "\n" for e in
                                    (start, dict(start, run_id="second", by="cron"), item, end)))
        out = self.ok("clean", "--log")
        self.assertIn("damaged line", out)
        self.assertIn("cron", next(line for line in out.splitlines() if "did not finish" in line))
        self.assertEqual(out.count("planned, result not known: path ~/Library/Caches/com.example.old"), 2)
        self.assertEqual(out.count("did not finish"), 1)

    def test_lost_write_stops_before_next_removal(self):
        self.write("Library/Caches/com.example.second/file", 200000)
        self.plan_cache()
        sync = os.fsync

        def fail_second(fd):
            if len(self.events()) > 1:
                raise OSError(errno.EIO, "write failed")
            sync(fd)

        with patch.object(os, "fsync", fail_second):
            rc, out = self.run_tool("clean", "--apply")
        self.assertNotEqual(rc, 0)
        self.assertIn("write failed", out)
        self.assertEqual(len(list(Path(self.home, "Library/Caches").iterdir())), 1)
        self.assertIn("did not finish", self.ok("clean", "--log"))

    def docker_plan(self):
        self.an_old_cache()
        self.volume(anon(1))
        self.volume(anon(2), size="250MB", used=True)
        self.volume("shared", used=True)
        self.state["containers"] = {anon(3): dict(
            id=anon(3), label="true", status="exited", running=False, paused=False,
            restarting=False, restart="no", finished="2020-01-01T00:00:00Z",
            name="/test-db", image="db:1", volumes=[anon(2), "shared"], env="never record")}
        self.save()
        for rule in ("docker-volumes", "docker-testcontainers"):
            self.ok("policy", "set", rule, "clean")
        self.ok("scan")
        self.ok("clean")

    def test_attached_volumes_before_and_after(self):
        self.docker_plan()
        self.ok("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertNotIn("never record", self.log.read_text())
        before, = [e for e in self.events() if e["event"] == "before"]
        for text in (anon(3), "/test-db", "db:1", anon(2), "shared"):
            self.assertIn(text, json.dumps(before))
        self.assertIn("gone with the container", out)
        self.assertIn("250.0 MB", out)
        self.assertIn("still there: attached volume shared", out)
        self.assertEqual(self.calls()[-1], ["--host", "unix:///fake.sock", "volume", "ls", "-q"])
        self.assertEqual(list(self.load()["volumes"]), ["shared"])

    def test_container_details_before_removal_are_not_a_result(self):
        self.docker_plan()
        docker = self.tool._docker

        def stop(program, args, timeout):
            if "rm" in args and "-v" in args:
                raise KeyboardInterrupt
            return docker(program, args, timeout)

        with patch.object(self.tool, "_docker", stop), self.assertRaises(KeyboardInterrupt):
            self.run_tool("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertEqual(out.count("planned, result not known:"), 1)
        self.assertIn("planned, result not known: container " + anon(3) + " /test-db", out)
        self.assertIn("not known: attached volume " + anon(2), out)
        self.assertIn("removed: volume " + anon(1), out)

    def test_failed_after_check_is_unknown(self):
        self.docker_plan()
        self.state["fail"] = {"ls": "arbitrary daemon output"}
        self.save()
        self.ok("clean", "--apply")
        out = self.ok("clean", "--log")
        self.assertNotIn("arbitrary daemon output", self.log.read_text())
        self.assertIn("not known: attached volume", out)
        self.assertNotIn("gone with the container", out)
