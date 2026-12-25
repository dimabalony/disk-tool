import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest

from helpers import HAS_GIT, ROOT, git, plain_git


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
        self.env.update(plain_git(self))
        self.link = os.path.join(self.home, ".claude/skills/disk-tool")
        self.agents_link = os.path.join(self.home, ".agents/skills/disk-tool")
        self.links = (self.link, self.agents_link)
        self.target = os.path.join(self.dest, "skills/disk-tool")
        self.script = os.path.join(self.dest, "install.sh")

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
        for link in self.links:
            self.assertIn(link, first.stdout)
            self.assertEqual(os.readlink(link), self.target)
            self.assertTrue(os.path.exists(os.path.join(link, "SKILL.md")))

        again = self.run_sh(script)
        self.assertEqual(again.returncode, 0)
        self.assertEqual(again.stdout.count("already linked"), 2)

        os.makedirs(os.path.join(self.home, ".config/disk-tool"))
        os.makedirs(os.path.join(self.home, ".local/state/disk-tool"))
        open(os.path.join(self.home, ".local/state/disk-tool/cleans.jsonl"), "w").close()
        gone = self.run_sh(script, "--uninstall")
        self.assertIn("cleans.jsonl", gone.stdout)
        self.assertEqual(gone.returncode, 0, gone.stderr)
        for path in (*self.links, self.dest, os.path.join(self.home, ".config/disk-tool"),
                     os.path.join(self.home, ".local/state/disk-tool"),
                     # empty now, so gone too
                     os.path.join(self.home, ".claude"), os.path.join(self.home, ".agents")):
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

    def test_somebodys_own_folder_file_or_link_stays_and_the_other_link_is_made(self):
        own = os.path.join(self.home, "my-skills/disk-tool")
        os.makedirs(own)
        for mine, other in (self.links, self.links[::-1]):
            for make in (os.makedirs, lambda p: open(p, "w").close(),
                         lambda p: os.symlink(own, p)):
                os.makedirs(os.path.dirname(mine), exist_ok=True)
                make(mine)
                before = os.lstat(mine)
                result = self.run_sh(self.script)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"{mine} is not a link this script made; left it alone",
                              result.stderr)
                self.assertEqual(os.readlink(other), self.target)
                self.assertEqual(os.lstat(mine), before)
                os.unlink(other)
                (os.rmdir if os.path.isdir(mine) and not os.path.islink(mine)
                 else os.unlink)(mine)

    def test_a_file_in_the_way_of_one_does_not_stop_the_other(self):
        for blocked, link in ((".claude", self.agents_link), (".agents", self.link)):
            path = os.path.join(self.home, blocked)
            open(path, "w").close()
            result = self.run_sh(self.script)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn(f"could not link {path}/skills/disk-tool", result.stderr)
            self.assertEqual(os.readlink(link), self.target)
            shutil.rmtree(os.path.dirname(os.path.dirname(link)))
            os.unlink(path)

    def test_renews_its_own_link_from_another_place(self):
        for link in self.links:
            os.makedirs(os.path.dirname(link))
            os.symlink("/Volumes/old/.local/share/disk-tool/skills/disk-tool", link)
        result = self.run_sh(self.script)
        self.assertEqual(result.returncode, 0, result.stderr)
        for link in self.links:
            self.assertEqual(os.readlink(link), self.target)

    def test_one_skill_folder_for_both(self):
        os.makedirs(os.path.join(self.home, ".claude/skills/other"))
        os.makedirs(os.path.join(self.home, ".agents"))
        shared = os.path.join(self.home, ".agents/skills")
        os.symlink(os.path.join(self.home, ".claude/skills"), shared)
        result = self.run_sh(self.script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.agents_link, "SKILL.md")))
        result = self.run_sh(self.script, "--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.lexists(self.link))
        self.assertTrue(os.path.islink(shared))
        self.assertTrue(os.path.isdir(os.path.join(self.home, ".claude/skills/other")))

    def test_a_link_that_cannot_be_removed_stops_the_uninstall(self):
        state = os.path.join(self.home, ".local/state/disk-tool")
        os.makedirs(state)
        for link in self.links:
            with self.subTest(link=link):
                self.assertEqual(self.run_sh(self.script).returncode, 0)
                folder = os.path.dirname(link)
                os.chmod(folder, 0o500)
                try:
                    result = self.run_sh(self.script, "--uninstall")
                finally:
                    os.chmod(folder, 0o700)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"Could not remove {link}", result.stderr)
                self.assertIn("run this again", result.stderr)
                self.assertNotIn("Done", result.stdout)
                for path in (link, state, self.dest):
                    self.assertTrue(os.path.lexists(path), path)
        result = self.run_sh(self.script, "--uninstall")  # as it says
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in (*self.links, state, self.dest):
            self.assertFalse(os.path.lexists(path), path)

    def checkout(self):
        """Make the tool's folder what `git clone` leaves: a clone of a remote that has it all."""
        remote = os.path.join(self.home, "remote.git")
        git(self.home, "init", "--bare", remote)
        shutil.copy(os.path.join(ROOT, ".gitignore"), self.dest)
        for argv in (["init"], ["add", "."], ["commit", "-m", "the tool"],
                     ["remote", "add", "origin", remote], ["push", "-u", "origin", "main"]):
            git(self.dest, *argv)

    def assert_nothing_removed(self, *said):
        before = sorted(os.listdir(self.dest))
        result = self.run_sh(self.script, "--uninstall")
        self.assertEqual(result.returncode, 1, result.stdout)
        for words in (*said, "Nothing removed."):
            self.assertIn(words, result.stderr)
        self.assertEqual(result.stdout, "")
        for link in self.links:
            self.assertTrue(os.path.islink(link))
        self.assertEqual(sorted(os.listdir(self.dest)), before)
        return result.stderr

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_work_in_the_checkout_stops_the_uninstall(self):
        self.checkout()
        self.assertEqual(self.run_sh(self.script).returncode, 0)
        skill = os.path.join(self.target, "SKILL.md")
        with open(skill, "a") as f:
            f.write("mine\n")
        self.assert_nothing_removed("M skills/disk-tool/SKILL.md")
        git(self.dest, "stash")
        said = self.assert_nothing_removed("stashes:", "stash@{0}")
        for empty in ("changed files", "commits on no remote"):
            self.assertNotIn(empty, said)
        git(self.dest, "stash", "drop")
        own = os.path.join(self.dest, "notes.txt")
        open(own, "w").close()
        git(self.dest, "config", "status.showUntrackedFiles", "no")
        self.assert_nothing_removed("?? notes.txt")
        git(self.dest, "checkout", "-b", "mine")
        git(self.dest, "add", ".")
        git(self.dest, "commit", "-m", "my own rule")
        git(self.dest, "checkout", "main")
        self.assert_nothing_removed("my own rule")
        git(self.dest, "checkout", "--detach", "mine")
        git(self.dest, "branch", "-D", "mine")
        self.assert_nothing_removed("my own rule")
        git(self.dest, "push", "origin", "HEAD:refs/heads/mine")  # saved now
        os.makedirs(os.path.join(self.dest, "bin/__pycache__"), exist_ok=True)
        for rel in ("bin/__pycache__/x.pyc", ".DS_Store"):  # what comes by itself
            open(os.path.join(self.dest, rel), "w").close()
        self.env["GIT_DIR"] = os.path.join(self.home, "remote.git")  # of something else
        result = self.run_sh(self.script, "--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.exists(self.dest))

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_a_checkout_git_cannot_read_stops_the_uninstall(self):
        self.checkout()
        self.assertEqual(self.run_sh(self.script).returncode, 0)
        os.unlink(os.path.join(self.dest, ".git/HEAD"))
        self.assert_nothing_removed("not known whether")

    def test_uninstall_leaves_what_is_not_ours(self):
        self.assertEqual(self.run_sh(self.script).returncode, 0)
        os.unlink(self.link)
        own = os.path.join(self.home, "my-skills/disk-tool")
        os.symlink(own, self.link)  # somebody's own link, to nothing at the moment
        notes = os.path.join(self.home, ".agents/skills/notes")
        open(notes, "w").close()
        result = self.run_sh(self.script, "--uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"left {self.link} alone", result.stdout)
        self.assertEqual(os.readlink(self.link), own)
        self.assertFalse(os.path.lexists(self.agents_link))
        self.assertTrue(os.path.exists(notes))
        self.assertFalse(os.path.exists(self.dest))


class SkillTest(unittest.TestCase):
    def test_frontmatter(self):
        with open(os.path.join(ROOT, "skills/disk-tool/SKILL.md")) as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: disk-tool\ndescription: "))
        self.assertIn("\n---\n", text[4:])

    def test_the_skill_is_for_every_agent(self):
        with open(os.path.join(ROOT, "skills/disk-tool/SKILL.md")) as f:
            self.assertNotRegex(f.read(), "(?i)claude|codex")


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
