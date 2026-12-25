"""The opt-in rule for unused, unnamed Docker volumes and the shared Docker fake.

Every test talks to a fake `docker` (DISK_TOOL_DOCKER), never the real one. The fake keeps
its volumes and containers in a JSON file, logs every call, and can fail or hang.
"""

import json
import os
import subprocess
import sys
import textwrap
import time

from helpers import HomeTestCase

MB = 1000 * 1000
DAY = 86400

FAKE = textwrap.dedent('''\
    #!{python}
    import json, sys, time
    STATE = {state!r}
    with open(STATE) as f:
        state = json.load(f)
    argv = sys.argv[1:]
    with open(STATE + ".calls", "a") as f:
        f.write(json.dumps(argv) + "\\n")
    if argv[:2] == ["--host", "unix:///fake.sock"]:
        argv = argv[2:]
    key = {{("volume", "ls"): "ls", ("system", "df"): "df", ("volume", "inspect"): "inspect",
           ("volume", "rm"): "rm", ("context", "inspect"): "context",
           ("rm", "-v"): "remove"}}.get(tuple(argv[:2]), argv[0])
    if key in state.get("hang", []):
        time.sleep(60)
    if key in state.get("fail", {{}}):
        sys.stderr.write(state["fail"][key] + "\\n")
        sys.exit(1)
    vols = state["volumes"]
    containers = state.get("containers", {{}})
    if key == "context":
        print(state.get("host", "unix:///fake.sock"))
    elif key == "ps":
        # Include even stale matches to exercise the independent inspect checks.
        for cid in containers:
            print(cid)
    elif argv[0] == "inspect":
        for cid in argv[argv.index("--format") + 2:]:
            if cid in containers:
                print(json.dumps(containers[cid]))
            else:
                sys.stderr.write("Error: No such container: " + cid + "\\n")
                sys.exit(1)
    elif key == "remove":
        cid, = argv[2:]
        if cid in state.get("busy", []):
            sys.exit(1)
        for name in containers[cid].get("volumes", []):
            if name in vols and vols[name]["anonymous"] and not vols[name].get("shared"):
                del vols[name]
        del containers[cid]
        with open(STATE, "w") as f:
            json.dump(state, f)
        print(cid)
    elif key == "ls":
        dangling = "dangling=true" in argv
        for name, v in vols.items():
            if not dangling or not v.get("used"):
                print(name)
    elif key == "df":
        print(json.dumps({{"Images": [], "Containers": [], "BuildCache": [],
                          "Volumes": [{{"Name": n, "Size": v["size"],
                                       "Links": "1" if v.get("used") else "0"}}
                                      for n, v in vols.items()]}}))
    elif key == "inspect":
        found = [{{"Name": n, "CreatedAt": vols[n]["created"], "Driver": "local",
                   "Labels": ({{"com.docker.volume.anonymous": ""}} if vols[n]["anonymous"]
                              else {{"com.example.owner": "tests"}})}}
                 for n in argv[2:] if n in vols]
        print(json.dumps(found, indent=4))
        missing = [n for n in argv[2:] if n not in vols]
        for n in missing:
            sys.stderr.write("Error response from daemon: get " + n + ": no such volume\\n")
        sys.exit(1 if missing else 0)
    elif key == "rm":
        code = 0
        for n in argv[2:]:
            if n.startswith("-"):
                sys.stderr.write("the fake refuses flags\\n")
                sys.exit(2)
            v = vols.get(n)
            if v is None:
                sys.stderr.write("Error response from daemon: get " + n + ": no such volume\\n")
                code = 1
            elif v.get("used") or n in state.get("in_use_at_rm", []):
                sys.stderr.write("Error response from daemon: remove " + n
                                 + ": volume is in use - [abc]\\n")
                code = 1
            else:
                del vols[n]
                print(n)
        with open(STATE, "w") as f:
            json.dump(state, f)
        sys.exit(code)
    else:
        sys.stderr.write("the fake does not know: " + " ".join(argv) + "\\n")
        sys.exit(2)
''')


def anon(n):
    """A name like the ones Docker gives a volume nobody named: 64 hex characters."""
    return f"{n:064x}"


class DockerTestCase(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.shift_clock(40)  # files written now look 40 days old to the tool
        self.state_path = os.path.join(self.tmp.name, "docker-state.json")
        self.fake = os.path.join(self.tmp.name, "bin", "docker")
        os.makedirs(os.path.dirname(self.fake))
        with open(self.fake, "w") as f:
            f.write(FAKE.format(python=sys.executable, state=self.state_path))
        os.chmod(self.fake, 0o755)
        self.state = {"volumes": {}}
        self.save()
        os.environ["DISK_TOOL_DOCKER"] = self.fake  # HomeTestCase puts it back
        self.addCleanup(self._restore_env, "DOCKER_HOST", os.environ.pop("DOCKER_HOST", None))

    # the fake's state
    def save(self):
        with open(self.state_path, "w") as f:
            json.dump(self.state, f)

    def load(self):
        with open(self.state_path) as f:
            self.state = json.load(f)
        return self.state

    def volume(self, name, days_ago=10, size="40MB", used=False, anonymous=None):
        """anonymous: Docker's mark for a volume nobody named (the label
        com.docker.volume.anonymous); by default on exactly for 64-hex names."""
        self.load()
        made = time.gmtime(self.tool._now() - days_ago * DAY)  # days before the tool's now
        if anonymous is None:
            anonymous = len(name) == 64 and all(c in "0123456789abcdef" for c in name)
        self.state["volumes"][name] = {"created": time.strftime("%Y-%m-%dT%H:%M:%SZ", made),
                                       "size": size, "used": used, "anonymous": anonymous}
        self.save()

    def calls(self):
        try:
            with open(self.state_path + ".calls") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def plan(self):
        with open(os.path.join(self.home, ".local/state/disk-tool/clean-plan.json")) as f:
            return json.load(f)

    def an_old_cache(self):
        """A cache the default policy cleans, to see the rest of the clean go on."""
        self.write("Library/Caches/com.example.old/blob", 300 * 1024)


class DockerVolumesTest(DockerTestCase):
    def turn_on(self, *more):
        self.run_tool("policy", "init")
        rc, out = self.run_tool("policy", "set", "docker-volumes", "clean", *more)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.run_tool("scan")[0], 0)

    def calls(self):
        """Without the socket of this Mac, which each call but the question for it must name."""
        calls = []
        for argv in super().calls():
            if argv[:2] != ["context", "inspect"]:
                self.assertEqual(argv[:2], ["--host", "unix:///fake.sock"], argv)
                argv = argv[2:]
            calls.append(argv)
        return calls

    # ------------------------------------------------------------------ the tests

    def test_off_by_default_and_not_through_its_kind(self):
        self.volume(anon(1))
        self.run_tool("policy", "init")
        self.run_tool("scan")
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Docker volume", out)
        self.assertEqual(self.calls(), [])  # docker is not even asked
        self.assertNotIn("docker_volumes", self.plan())
        rc, out = self.run_tool("policy", "set", "dev", "clean", "--older-than-days", "1")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls(), [])  # a kind rule never turns it on

    def test_policy_set_turns_it_on_with_seven_days(self):
        self.run_tool("policy", "init")
        rc, out = self.run_tool("policy", "set", "docker-volumes", "clean")
        self.assertEqual(rc, 0, out)
        self.assertIn("docker-volumes: clean when unused 7 days", out)
        with open(os.path.join(self.home, ".config/disk-tool/policy.json")) as f:
            policy = json.load(f)
        self.assertEqual(policy["items"]["docker-volumes"],
                         {"action": "clean", "older_than_days": 7})
        rc, out = self.run_tool("policy", "set", "docker-volumes", "clean",
                                "--older-than-days", "3")
        self.assertIn("clean when unused 3 days", out)
        rc, out = self.run_tool("policy", "show")
        self.assertIn("docker-volumes", out)
        self.assertNotIn("~/(docker volumes)", out)

    def test_each_condition_excludes_a_volume(self):
        self.volume(anon(1), days_ago=10, size="40MB")  # the only candidate
        self.volume("pgdata", days_ago=30, size="40MB")  # named
        self.volume(anon(0xabc).upper(), days_ago=30, size="40MB")  # not Docker's own name
        self.volume(anon(3)[:63], days_ago=30, size="40MB")  # 63 characters: named
        self.volume(anon(4), days_ago=30, size="40MB", used=True)  # a container refers to it
        self.volume(anon(5), days_ago=2, size="40MB")  # too new
        self.volume(anon(6), days_ago=30, size="150MB")  # too big
        self.volume(anon(7), days_ago=30, size="100MB")  # 100 MB is not under 100 MB
        self.volume(anon(8), days_ago=30, size="N/A")  # size not known
        self.turn_on()
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.plan()["docker_volumes"], {anon(1): 40 * MB})
        self.assertIn("1 unused Docker volume ", out)
        self.assertIn("40.0 MB", out)
        self.assertIn("3 named", out)
        self.assertIn("2 of 100 MB or more (250.0 MB)", out)
        self.assertIn("1 newer than 7 days (40.0 MB)", out)
        self.assertIn("1 of unknown size or age", out)
        self.assertNotIn("pgdata", out)  # counts and sizes only, never names
        self.assertIn("Named volumes and volumes of 100 MB or more are never removed", out)
        # the dry run only reads
        for argv in self.calls():
            self.assertIn(argv[:2], (["context", "inspect"], ["volume", "ls"], ["system", "df"],
                                     ["volume", "inspect"]))

    def test_a_hex_name_someone_chose_is_never_removed(self):
        self.volume(anon(1))
        self.volume(anon(2), days_ago=30, anonymous=False)  # named by someone: no mark
        self.turn_on()
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.plan()["docker_volumes"]), {anon(1)})
        self.assertIn("1 named (40.0 MB)", out)
        # the mark is checked again right before removal
        self.volume(anon(1), anonymous=False)
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.load()["volumes"]), {anon(1), anon(2)})
        self.assertFalse([a for a in self.calls() if a[:2] == ["volume", "rm"]])
        self.assertIn("1 not marked by Docker as unnamed", out)

    def test_a_volume_that_grew_since_the_dry_run_stays(self):
        self.volume(anon(1))
        self.volume(anon(2))
        self.volume(anon(3))
        self.turn_on()
        self.run_tool("clean")
        self.assertEqual(len(self.plan()["docker_volumes"]), 3)
        self.volume(anon(2), size="150MB")  # a short-lived container wrote into it
        self.volume(anon(3), size="N/A")
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.load()["volumes"]), {anon(2), anon(3)})
        self.assertIn("1 of 100 MB or more now", out)
        self.assertIn("1 of unknown size or age now", out)
        self.assertRegex(out, r"docker volume rm +40.0 MB  1 unused Docker volume\n")

    def test_a_stricter_rule_after_the_dry_run_keeps_newer_volumes(self):
        self.volume(anon(1), days_ago=10)
        self.volume(anon(2), days_ago=20)
        self.turn_on()
        self.run_tool("clean")
        self.assertEqual(len(self.plan()["docker_volumes"]), 2)
        self.run_tool("policy", "set", "docker-volumes", "clean", "--older-than-days", "15")
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.load()["volumes"]), {anon(1)})
        self.assertIn("1 newer than 15 days, the rule now", out)

    def test_the_days_come_from_the_rule(self):
        self.volume(anon(1), days_ago=10)
        self.volume(anon(2), days_ago=20)
        self.turn_on("--older-than-days", "15")
        rc, out = self.run_tool("clean")
        self.assertEqual(set(self.plan()["docker_volumes"]), {anon(2)})
        self.assertIn("1 newer than 15 days", out)

    def test_apply_removes_exactly_the_dry_run_names(self):
        self.volume(anon(1))
        self.volume(anon(2), size="12.5MB")
        self.volume("keepme", days_ago=40)
        self.an_old_cache()
        self.turn_on()
        rc, out = self.run_tool("clean")
        self.assertEqual(rc, 0, out)
        self.assertIn("Would remove 2 items", out)
        self.assertIn("docker volume rm", out)
        self.volume(anon(3))  # appears after the dry run: not in the list you checked
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        left = set(self.load()["volumes"])
        self.assertEqual(left, {"keepme", anon(3)})
        removed = [n for argv in self.calls() if argv[:2] == ["volume", "rm"]
                   for n in argv[2:]]
        self.assertEqual(sorted(removed), sorted([anon(1), anon(2)]))
        self.assertIn("2 unused Docker volumes", out)
        self.assertIn("52.5 MB", out)
        self.assertIn("inside Docker's disk image", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library/Caches/com.example.old")))

    def test_a_volume_used_since_the_dry_run_stays(self):
        self.volume(anon(1))
        self.volume(anon(2))
        self.volume(anon(3))
        self.turn_on()
        self.run_tool("clean")
        self.assertEqual(set(self.plan()["docker_volumes"]), {anon(1), anon(2), anon(3)})
        self.volume(anon(2), used=True)  # a container refers to it now
        self.load()
        self.state["in_use_at_rm"] = [anon(3)]  # taken between the check and the rm
        self.save()
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(set(self.load()["volumes"]), {anon(2), anon(3)})
        removed = [n for argv in self.calls() if argv[:2] == ["volume", "rm"]
                   for n in argv[2:]]
        self.assertNotIn(anon(2), removed)  # checked again before the rm
        self.assertRegex(out, r"docker volume rm +40.0 MB  1 unused Docker volume\n")
        self.assertIn("1 in use or gone since the dry run", out)
        self.assertIn("1 docker refused", out)

    def test_turning_the_rule_off_after_the_dry_run_removes_nothing(self):
        self.volume(anon(1))
        self.turn_on()
        self.run_tool("clean")
        self.run_tool("policy", "set", "docker-volumes", "keep")
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn(anon(1), self.load()["volumes"])
        self.assertFalse([a for a in self.calls() if a[:2] == ["volume", "rm"]])

    def test_never_prune_never_force(self):
        for n in range(1, 120):  # more than one batch
            self.volume(anon(n))
        self.turn_on()
        self.run_tool("clean")
        rc, out = self.run_tool("clean", "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.load()["volumes"], {})
        rms = [argv for argv in self.calls() if argv[:2] == ["volume", "rm"]]
        self.assertGreater(len(rms), 1)
        for argv in self.calls():
            self.assertNotIn("prune", argv)
            self.assertNotIn("-f", argv)
            self.assertNotIn("--force", argv)
            self.assertFalse(any(a.startswith("-f") for a in argv), argv)
        self.assertIn("119 unused Docker volumes", out)

    def test_clean_with_path_does_not_ask_docker(self):
        self.volume(anon(1))
        self.write("Library/Caches/com.example.x/blob", 300 * 1024)
        self.turn_on()
        rc, out = self.run_tool("clean", "--path", "Library/Caches/com.example.x")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("docker_volumes", self.plan())

    def assert_skipped_and_the_rest_goes_on(self, words, *argv):
        rc, out = self.run_tool("clean", *argv)
        self.assertEqual(rc, 0, out)
        self.assertIn("com.example.old", out)
        lines = [line for line in out.splitlines() if line.startswith("Docker volumes: skipped")]
        self.assertEqual(len(lines), 1, out)
        self.assertIn(words, lines[0])
        return out

    def test_no_docker_skips_the_rule(self):
        self.an_old_cache()
        self.turn_on()
        os.environ["DISK_TOOL_DOCKER"] = os.path.join(self.tmp.name, "no-such-docker")
        self.assert_skipped_and_the_rest_goes_on("docker was not found")
        self.assertNotIn("docker_volumes", self.plan())

    def test_a_docker_on_another_computer_is_left_alone(self):
        def elsewhere(host=None, variable=None):
            self.load()
            self.state["host"] = host or "unix:///fake.sock"
            self.save()
            os.environ.pop("DOCKER_HOST", None)  # setUp puts it back
            if variable:
                os.environ["DOCKER_HOST"] = variable
        self.volume(anon(1))
        self.an_old_cache()
        self.turn_on()
        remote = ({"host": "ssh://me@example.invalid"}, {"host": "tcp://example.invalid:2375"},
                  {"variable": "tcp://example.invalid:2375"})
        for where in remote:
            elsewhere(**where)
            self.assert_skipped_and_the_rest_goes_on("only local Docker")
            self.assertNotIn("docker_volumes", self.plan())
        self.assertEqual({tuple(argv[:2]) for argv in self.calls()}, {("context", "inspect")})
        for where in remote:  # changed between the list and the yes
            elsewhere()
            self.assertEqual(self.run_tool("clean")[0], 0)
            self.assertIn("docker_volumes", self.plan())
            before = len(self.calls())
            elsewhere(**where)
            rc, out = self.run_tool("clean", "--apply")
            self.assertEqual(rc, 0, out)
            self.assertIn("Docker volumes: skipped, only local Docker", out)
            self.assertEqual([argv[:2] for argv in self.calls()[before:]], [["context", "inspect"]])
        self.assertIn(anon(1), self.load()["volumes"])

    def test_docker_not_running_skips_the_rule(self):
        self.an_old_cache()
        self.state["fail"] = {"ls": "Cannot connect to the Docker daemon at "
                                    "unix:///var/run/docker.sock. Is the docker daemon running?"}
        self.save()
        self.turn_on()
        out = self.assert_skipped_and_the_rest_goes_on("Docker is not running")
        self.assertIn("Would remove 1 item", out)

    def test_docker_failing_on_sizes_skips_the_rule(self):
        self.volume(anon(1))
        self.an_old_cache()
        self.state["fail"] = {"df": "something broke"}
        self.save()
        self.turn_on()
        self.assert_skipped_and_the_rest_goes_on("something broke")

    def test_docker_hanging_skips_the_rule(self):
        self.volume(anon(1))
        self.an_old_cache()
        self.state["hang"] = ["df"]
        self.save()
        self.turn_on()
        self.tool.DOCKER_TIMEOUT = self.tool.DOCKER_SLOW_TIMEOUT = 1
        started = time.monotonic()
        self.assert_skipped_and_the_rest_goes_on("did not answer within 1 s")
        self.assertLess(time.monotonic() - started, 30)
        ps = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True)
        self.assertNotIn(self.fake, ps.stdout)  # the hanging docker was stopped

    def test_docker_gone_at_apply_skips_the_rule_and_files_still_go(self):
        self.volume(anon(1))
        self.an_old_cache()
        self.turn_on()
        self.run_tool("clean")
        self.state = self.load()
        self.state["hang"] = ["ls"]
        self.save()
        self.tool.DOCKER_TIMEOUT = self.tool.DOCKER_SLOW_TIMEOUT = 1
        out = self.assert_skipped_and_the_rest_goes_on("did not answer", "--apply")
        self.assertIn("moved to the Trash", out)
        self.assertIn(anon(1), self.load()["volumes"])

    def test_sizes_and_dates_as_docker_prints_them(self):
        size = self.tool.docker_size
        self.assertEqual(size("48.01MB"), 48010000)
        self.assertEqual(size("0B"), 0)
        self.assertEqual(size("321B"), 321)
        self.assertEqual(size("1.5kB"), 1500)
        self.assertEqual(size("4.178GB"), 4178000000)
        for unknown in ("N/A", "", None, "-1", "12 parsecs"):
            self.assertIsNone(size(unknown), unknown)
        when = self.tool.docker_time
        self.assertEqual(when("2026-11-26T10:33:42Z"), 1795689222)
        self.assertEqual(when("2026-11-26T12:33:42+02:00"), 1795689222)
        self.assertEqual(when("2026-11-26T10:33:42.123456789Z"), 1795689222)
        for unknown in ("", None, "yesterday", "2026-11-26"):
            self.assertIsNone(when(unknown), unknown)

    def test_explain_says_what_it_never_touches(self):
        rc, out = self.run_tool("explain")
        self.assertIn("docker-volumes", out)
        self.assertIn("named volumes", out.lower())
        self.assertIn("100 MB", out)
        self.assertIn("It never uses the network and sends nothing anywhere.\n", out)
