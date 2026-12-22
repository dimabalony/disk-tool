import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT


class InstallTest(unittest.TestCase):
    """install.sh against a temporary HOME only."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.dest = os.path.join(self.home, ".local/share/disk-tool")
        os.makedirs(self.dest)
        for name in ("bin", "skills"):
            shutil.copytree(os.path.join(ROOT, name), os.path.join(self.dest, name))
        shutil.copy(os.path.join(ROOT, "install.sh"), self.dest)
        self.crontab = os.path.join(self.home, "fake-crontab")
        self.table("crontab: no crontab for test", 1)
        self.env = {"HOME": self.home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "DISK_TOOL_CRONTAB": self.crontab}  # never the real crontab
        self.link = os.path.join(self.home, ".claude/skills/disk-tool")

    def table(self, text, code=0):
        """What the fake `crontab -l` prints, and its exit code."""
        with open(self.crontab, "w") as f:
            f.write(f"#!/bin/sh\ncat <<'END'\n{text}\nEND\nexit {code}\n")
        os.chmod(self.crontab, 0o700)

    def run_sh(self, script, *args):
        return subprocess.run(["sh", script] + list(args), env=self.env, capture_output=True,
                              text=True)

    def test_install_is_safe_to_rerun_and_uninstall_removes_everything(self):
        script = os.path.join(self.dest, "install.sh")
        first = self.run_sh(script)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("linked the skill", first.stdout)
        self.assertEqual(os.readlink(self.link), os.path.join(self.dest, "skills/disk-tool"))
        self.assertTrue(os.path.exists(os.path.join(self.link, "SKILL.md")))

        again = self.run_sh(script)
        self.assertEqual(again.returncode, 0)
        self.assertIn("already linked", again.stdout)

        os.makedirs(os.path.join(self.home, ".config/disk-tool"))
        os.makedirs(os.path.join(self.home, ".local/state/disk-tool"))
        open(os.path.join(self.home, ".local/state/disk-tool/cleans.jsonl"), "w").close()
        gone = self.run_sh(script, "--uninstall")
        self.assertIn("cleans.jsonl", gone.stdout)
        self.assertEqual(gone.returncode, 0, gone.stderr)
        for path in (self.link, self.dest, os.path.join(self.home, ".config/disk-tool"),
                     os.path.join(self.home, ".local/state/disk-tool")):
            self.assertFalse(os.path.lexists(path), path)

    def test_uninstall_stops_while_launchd_agents_are_there(self):
        agent = os.path.join(self.home, "Library/LaunchAgents",
                             "io.github.dimabalony.disk-tool.watch.plist")
        app = os.path.join(self.home, "Applications/Disk Tool.app")
        os.makedirs(os.path.dirname(agent))
        open(agent, "w").close()
        result = self.run_sh(os.path.join(self.dest, "install.sh"), "--uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertIn("schedule off --yes", result.stderr)
        self.assertTrue(os.path.isdir(self.dest))
        os.unlink(agent)
        os.makedirs(os.path.join(app, "Contents"))
        with open(os.path.join(app, "Contents/Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "io.github.dimabalony.disk-tool"}, f)
        result = self.run_sh(os.path.join(self.dest, "install.sh"), "--uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertIn("schedule off --yes", result.stderr)

    def test_uninstall_stops_while_the_crontab_runs_it(self):
        script = os.path.join(self.dest, "install.sh")
        for line in ("0 10 * * * /x/bin/disk-tool watch >/dev/null 2>&1 # disk-tool schedule",
                     "0 10 * * * ~/.local/share/disk-tool/bin/disk-tool watch",
                     "  30\t2 * * 1 bin/disk-tool clean --apply >/dev/null"):
            self.table("MAILTO=\"\"\n" + line)
            result = self.run_sh(script, "--uninstall")
            self.assertEqual(result.returncode, 1, line)
            self.assertIn("Your crontab still runs disk-tool", result.stderr)
            self.assertIn(f"{self.dest}/bin/disk-tool schedule off --yes", result.stderr)
            self.assertTrue(os.path.isdir(self.dest))
        self.table("crontab: cannot open", 1)
        result = self.run_sh(script, "--uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not read your crontab", result.stderr)
        self.assertTrue(os.path.isdir(self.dest))
        self.table("# 0 10 * * * /x/bin/disk-tool watch\n*/5 * * * * /usr/local/bin/backup\n"
                   "0 2 * * * echo 'bin/disk-tool watch'\n"  # words in an argument only
                   "0 3 * * * /x/bin/disk-tool watchers\n"
                   "0 4 * * * /x/bin/disk-tool explain watch")
        result = self.run_sh(script, "--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(self.dest))

    def test_a_foreign_app_or_agent_does_not_stop_uninstall_and_stays(self):
        info = os.path.join(self.home, "Applications/Disk Tool.app/Contents/Info.plist")
        agent = os.path.join(self.home, "Library/LaunchAgents/com.example.disk-tool.plist")
        os.makedirs(os.path.dirname(info))
        os.makedirs(os.path.dirname(agent))
        open(agent, "w").close()
        with open(info, "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "com.example.disk-tool",
                           "Replaces": "io.github.dimabalony.disk-tool"}, f)
        result = self.run_sh(os.path.join(self.dest, "install.sh"), "--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("alone: disk-tool did not make it", result.stdout)
        self.assertFalse(os.path.exists(self.dest))
        self.assertTrue(os.path.exists(info))
        self.assertTrue(os.path.exists(agent))

    def test_refuses_to_run_from_another_folder(self):
        result = self.run_sh(os.path.join(ROOT, "install.sh"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("must live in", result.stdout)
        self.assertFalse(os.path.lexists(self.link))

    def test_leaves_a_foreign_skill_folder_alone(self):
        os.makedirs(self.link)
        result = self.run_sh(os.path.join(self.dest, "install.sh"))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(os.path.isdir(self.link) and not os.path.islink(self.link))


class SkillTest(unittest.TestCase):
    def test_frontmatter(self):
        with open(os.path.join(ROOT, "skills/disk-tool/SKILL.md")) as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: disk-tool\ndescription: "))
        self.assertIn("\n---\n", text[4:])


class CommandLineTest(unittest.TestCase):
    def test_runs_as_a_program_and_honours_the_home_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.realpath(tmp)
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DISK_TOOL_HOME": home,
                   "HOME": home}
            out = subprocess.run([os.path.join(ROOT, "bin/disk-tool"), "explain"], env=env,
                                 capture_output=True, text=True, check=True).stdout
            self.assertIn(os.path.join(home, ".config/disk-tool/policy.json"), out)
            self.assertIn("Last scan: never", out)


if __name__ == "__main__":
    unittest.main()
