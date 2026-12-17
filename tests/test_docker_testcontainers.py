"""Stopped Testcontainers. Only the fake Docker sees these calls."""

import json
import os
import time

from test_docker_volumes import DAY, DockerTestCase, anon

ZERO = "0001-01-01T00:00:00Z"


class TestcontainersTest(DockerTestCase):
    def setUp(self):
        super().setUp()
        now = int(self.tool._now())
        self.tool._now = lambda: now
        self.an_old_cache()
        self.run_tool("policy", "init")
        self.assertEqual(self.run_tool("scan")[0], 0)

    def ago(self, days):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.tool._now() - days * DAY))

    def container(self, n, **changes):
        row = {"id": anon(n), "label": "true", "status": "exited", "running": False,
               "paused": False, "restarting": False, "restart": "no", "created": self.ago(10),
               "started": self.ago(9), "finished": self.ago(2)}
        self.state.setdefault("containers", {})[anon(n)] = dict(row, **changes)
        self.save()

    def enable(self, *args):
        rc, out = self.run_tool("policy", "set", "docker-testcontainers", "clean", *args)
        self.assertEqual(rc, 0, out)

    def clean(self, *args):
        rc, out = self.run_tool("clean", *args)
        self.assertEqual(rc, 0, out)
        return out

    def test_only_by_explicit_rule_and_never_with_path(self):
        self.container(1)
        self.clean()
        self.run_tool("policy", "set", "dev", "clean")
        self.clean()
        self.enable()
        self.clean("--path", "Library/Caches/com.example.old")
        self.assertEqual(self.calls(), [])
        self.assertNotIn("docker_testcontainers", self.plan())
        self.clean()
        calls = self.calls()
        self.run_tool("policy", "set", "docker-testcontainers", "keep")
        self.clean("--apply")
        self.assertEqual(self.calls(), calls)

    def test_strict_cutoff_and_each_condition(self):
        self.enable()
        self.container(1)
        self.container(2, status="dead")
        self.container(3, status="created", started=ZERO, finished=ZERO)
        self.container(4, finished=self.ago(1).replace("Z", ".000000001Z"))
        self.container(5, status="created", started=ZERO, finished=ZERO, created=self.ago(1))
        for n, change in enumerate([
            {"label": "True"}, {"label": True}, {"label": None}, {"status": "running"},
            {"status": "paused"}, {"status": "restarting"}, {"status": "removing"},
            {"running": True}, {"paused": True}, {"restarting": True},
            {"restart": "always"}, {"restart": ""}, {"restart": None},
            {"finished": self.ago(1)}, {"finished": self.ago(0)}, {"finished": ZERO},
            {"finished": "2020-02-31T00:00:00Z"}, {"finished": None}, {"id": anon(99)},
        ], 6):
            self.container(n, **change)
        out = json.loads(self.clean("--json"))["docker_testcontainers"]
        self.assertEqual(out["older_than_days"], 1)
        self.assertEqual(out["left_alone"]["stopped for 1 day or less"], 4)
        self.assertEqual(out["remove"], [anon(1), anon(2), anon(3)])
        self.assertEqual(self.plan()["docker_testcontainers"], out["remove"])
        self.assertIn("label=org.testcontainers=true", self.calls()[1])
        self.assertIn("--no-trunc", self.calls()[1])
        self.assertIn("3 stopped test containers", self.clean())
        self.assertIn("docker rm -v", self.run_tool("explain")[1])

    def test_reinspect_each_planned_id_immediately_before_removal(self):
        self.enable()
        for n in range(1, 9):
            self.container(n)
        self.clean()
        self.container(2, status="running")
        self.container(3, label="false")
        self.container(4, restart="unless-stopped")
        self.container(5, finished=self.ago(0))
        self.container(9)  # never listed
        del self.state["containers"][anon(6)]
        self.state["busy"] = [anon(7)]  # started after the recheck
        self.save()
        out = self.clean("--apply")
        self.assertIn("2 stopped test containers", out)
        self.assertIn("1 refused", out)
        self.assertEqual(set(self.load()["containers"]), {anon(n) for n in (2, 3, 4, 5, 7, 9)})
        calls = self.calls()
        for i, args in enumerate(calls):
            self.assertNotIn("prune", args)
            self.assertNotIn("--force", args)
            self.assertNotIn("-f", args)
            if args[0] != "context":
                self.assertEqual(args[:2], ["--host", "unix:///fake.sock"])
            if "rm" in args:
                self.assertEqual(args[2:], ["rm", "-v", args[-1]])
                self.assertIn("inspect", calls[i - 1])
                self.assertEqual(calls[i - 1][-1], args[-1])

    def test_current_days_and_invalid_saved_ids(self):
        self.enable()
        self.container(1)
        self.container(2, finished=self.ago(5))
        self.clean()
        self.enable("--older-than-days", "3")
        plan = self.plan()
        plan["docker_testcontainers"].extend(["--force", "name", anon(2)[:12], None])
        self.tool._write_json(self.tool._plan_file(self.home), plan)
        result = json.loads(self.clean("--apply", "--json"))["docker_testcontainers"]
        self.assertEqual(result["removed"], 1)
        self.assertEqual(set(self.load()["containers"]), {anon(1)})
        for call in self.calls():
            self.assertFalse({"--force", "name", anon(2)[:12]}.intersection(call))

    def test_skip_remote_on_both_passes(self):
        self.enable()
        self.container(1)
        os.environ["DOCKER_HOST"] = "tcp://example.invalid"
        self.assertIn("local", self.clean())
        del os.environ["DOCKER_HOST"]
        self.clean()
        self.state["host"] = "ssh://example.invalid"
        self.save()
        count = len(self.calls())
        self.assertIn("local", self.clean("--apply"))
        self.assertEqual(len(self.calls()), count + 1)
        self.assertIn(anon(1), self.load()["containers"])

    def test_unavailable_docker_does_not_block_files(self):
        self.enable()
        self.tool.DOCKER_TIMEOUT = 1
        for problem in ({"fail": {"ps": "Cannot connect to the Docker daemon"}},
                        {"hang": ["ps"]}):
            self.state = dict(problem, volumes={})
            self.save()
            out = self.clean()
            self.assertIn("skipped", out)
            self.assertIn("com.example.old", out)
        os.environ["DISK_TOOL_DOCKER"] = self.fake + "-missing"
        self.assertIn("docker was not found", self.clean())

    def test_removal_timeout_is_uncertain_and_stops_the_rule(self):
        self.enable()
        self.container(1)
        self.container(2)
        self.clean()
        self.tool.DOCKER_TIMEOUT = 1
        self.state["hang"] = ["remove"]
        self.save()
        out = self.clean("--apply")
        self.assertIn("moved to the Trash", out)
        self.assertIn("may or may not", out)
        self.assertEqual(len([call for call in self.calls() if "rm" in call]), 1)
