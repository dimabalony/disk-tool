"""Shared test helpers: load the one-file tool as a module and build temporary home folders."""

import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import signal
import subprocess
import tempfile
import time
import types
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "bin", "disk-tool")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("disk_tool", TOOL)
    spec = importlib.util.spec_from_loader("disk_tool", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    for name in ("CRONTAB", "LAUNCHCTL", "CODESIGN", "CC", "LSOF"):
        setattr(module, name, "/nonexistent/" + name.lower())  # never the real programs
    module.DOCKER_PLACES = ()  # never the real docker: tests set DISK_TOOL_DOCKER to a fake
    return module


@contextlib.contextmanager
def ends_within(seconds):
    """Fail instead of waiting for ever, as on a pipe that nobody writes to."""
    def late(*_):
        raise AssertionError(f"still waiting after {seconds} seconds")
    before = signal.signal(signal.SIGALRM, late)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, before)


class HomeTestCase(unittest.TestCase):
    """Each test gets a fresh, empty home folder and a fresh copy of the tool."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup)
        self.home = os.path.realpath(os.path.join(self.tmp.name, "home"))
        os.makedirs(self.home)
        self.outside = os.path.realpath(os.path.join(self.tmp.name, "outside"))
        os.makedirs(self.outside)
        gitconfig = os.path.join(self.tmp.name, "gitconfig")
        open(gitconfig, "w").close()
        env = {"XDG_CONFIG_HOME": None, "XDG_STATE_HOME": None, "DISK_TOOL_HOME": None,
               "DISK_TOOL_RUN_BY": "terminal", "DISK_TOOL_CRONTAB": None,
               "DISK_TOOL_LAUNCHCTL": None, "DISK_TOOL_CODESIGN": None, "DISK_TOOL_CC": None,
               "DISK_TOOL_DOCKER": "/nonexistent/docker",
               "DISK_TOOL_LAUNCH_AGENTS": None, "DISK_TOOL_APPLICATIONS": None,
               "GIT_CONFIG_GLOBAL": gitconfig, "GIT_CONFIG_NOSYSTEM": "1"}
        for key, value in env.items():
            old = os.environ.get(key)
            self.addCleanup(self._restore_env, key, old)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tool = load_tool()
        self.lsof()  # answers, and nothing uses the home folder
        self.tool._volume_used = lambda home: (None, {})  # keep live swap changes out of test scans

    @staticmethod
    def _restore_env(key, old):
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old

    def _cleanup(self):
        for root, dirs, _files in os.walk(self.tmp.name):
            for d in dirs:
                try:
                    os.chmod(os.path.join(root, d), 0o700)
                except OSError:
                    pass
        self.tmp.cleanup()

    # building the home folder
    def write(self, rel, size=64 * 1024):
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"\0" * size)
        return path

    def mkdir(self, rel):
        path = os.path.join(self.home, rel)
        os.makedirs(path, exist_ok=True)
        return path

    def shift_clock(self, days):
        real = self.tool._now
        self.tool._now = lambda: real() + days * 86400

    def touch_future(self, rel, days):
        """Set mtimes under rel to `days` days from the real now (for a shifted clock)."""
        t = time.time() + days * 86400
        top = os.path.join(self.home, rel)
        for root, dirs, files in os.walk(top):
            for name in dirs + files:
                os.utime(os.path.join(root, name), (t, t))
        os.utime(top, (t, t))

    def read_on(self, rel, day):
        """As if the file was read `day` days from the real now, and macOS noted it."""
        path = os.path.join(self.home, rel)
        os.utime(path, (time.time() + day * 86400, os.lstat(path).st_mtime))

    def close(self, path):
        """Let nobody look at `path`, while the folder around it lists it as before."""
        subprocess.run(["/bin/chmod", "+a", "everyone deny readattr", path], check=True)
        self.addCleanup(subprocess.run, ["/bin/chmod", "-N", path])

    def lsof(self, *folders, own=True, code=0):
        """A fake lsof: this process and one more program per folder."""
        path = os.path.join(self.tmp.name, "lsof")
        lines = [f"p{n}\nfcwd\nn{folder}" for n, folder in enumerate(folders, 1)]
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho x >> \"$0.calls\"\n")
            f.write("echo \"p$PPID\"; echo fcwd; echo n/\n" if own else "")
            f.write("cat <<'EOF'\n" + "\n".join(lines) + f"\nEOF\nexit {code}\n")
        os.chmod(path, 0o755)
        self.tool.LSOF = path

    def out_of_time_after(self, name):
        """Once the first call of the tool's function `name` has answered, every time limit is
        over. Returns a list that gets one entry per call."""
        real, calls, clock = getattr(self.tool, name), [], types.SimpleNamespace(**vars(time))
        clock.monotonic = lambda: time.monotonic() + (10 ** 6 if calls else 0)

        def called(*args, **kwargs):
            answer = real(*args, **kwargs)
            calls.append(args)
            return answer

        for attr, value in (("time", clock), (name, called)):
            patcher = patch.object(self.tool, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return calls

    def slow_git(self):
        """A git that takes 30 seconds for every answer, for as long as the `with` lasts."""
        folder = tempfile.mkdtemp(dir=self.tmp.name)
        with open(os.path.join(folder, "git"), "w") as f:
            f.write("#!/bin/sh\nexec /bin/sleep 30\n")
        os.chmod(f.name, 0o755)
        return patch.dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"])

    def slow_walk(self):
        """A look through the folders of a repository that takes a third of a second for each."""
        real = os.walk

        def slow(top, *args, **kwargs):
            for step in real(top, *args, **kwargs):
                time.sleep(0.3)
                yield step
        return patch.object(os, "walk", slow)

    def waits(self):
        """A list that gets, for each folder that does not answer, how long the scan waited
        for it: what a busy Mac does not change, unlike the time a scan takes."""
        waits, walk = [], self.tool.walk

        def watched(*args, on_no_answer, **kwargs):
            def told(rel, ctx, why, waited):
                waits.append(waited)
                on_no_answer(rel, ctx, why, waited)
            return walk(*args, on_no_answer=told, **kwargs)

        self.tool.walk = watched
        return waits

    # running the tool in-process
    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = self.tool.main(list(argv) + ["--home", self.home])
            except SystemExit as exc:
                rc = exc.code
        return rc, out.getvalue() + err.getvalue()

    def scan(self, time_limit=60):
        result = self.tool.scan_home(self.home, time_limit)
        return result, {r["rel"]: r for r in result["items"]}


def git(cwd, *argv):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
           "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false"] + list(argv)
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def plain_git(case):
    """The person's own git settings, such as a hook for every commit, stay out of a test that is no
    HomeTestCase. Returns the variables that do this."""
    env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    patcher = patch.dict(os.environ, env)
    patcher.start()
    case.addCleanup(patcher.stop)
    return env


HAS_GIT = shutil.which("git") is not None and subprocess.run(
    ["git", "--version"], capture_output=True).returncode == 0
