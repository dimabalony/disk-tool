# Instructions for AI agents

## If the user asked you to set this up

Requirements: macOS, `git`, and `python3` 3.9 or newer (it comes with the Xcode Command
Line Tools). Nothing else is installed.

If `git` or `python3` says that the Command Line Tools are missing, the Mac opens a window that
offers them. Tell the user: "Click Install in that window and wait until it says it is done."
Then go on with the step that failed. If no window came, `xcode-select --install` opens it.
If you run in a sandbox without network or without writing to the home folder, ask the user to
allow these commands.

1. Get the code into its fixed place:

   ```sh
   git clone https://github.com/dimabalony/disk-tool ~/.local/share/disk-tool
   ```

   If that folder already exists, update it instead (below).
2. Run the installer. It checks the tool runs, links the skill into `~/.claude/skills/disk-tool`
   (Claude Code) and `~/.agents/skills/disk-tool` (Codex), also when only one of the two is
   there, and prints each step. It is safe to run again. If it leaves something of the
   user's own alone in one of the two places, tell them; the rest works.

   ```sh
   ~/.local/share/disk-tool/install.sh
   ```
3. Do the first walk-through now. Skills load when a session starts, so read
   `~/.local/share/disk-tool/skills/disk-tool/SKILL.md` and follow it from step 1.

Do not put anything on a schedule during setup. The skill says how to offer it: show the plan
(`schedule on`), and run the `--yes` form only after the user says yes to that plan.

## If the user asked you to update it

```sh
git -C ~/.local/share/disk-tool pull --ff-only
~/.local/share/disk-tool/install.sh
```

Run both, also when the first says "Already up to date". Then tell the user what is new for them
from `~/.local/share/disk-tool/CHANGELOG.md`. Their rules, scans and schedule stay. If the pull
stops because files were changed there, show the user what `git status` says; do not discard it.

## If the user asked you to remove it

```sh
~/.local/share/disk-tool/install.sh --uninstall
```

It removes both skill links, the policy (`~/.config/disk-tool`), the saved scans
(`~/.local/state/disk-tool`) and the tool folder, and prints each. Items an earlier clean
moved to the Trash stay there. If it stops, tell the user what it says; do not remove
anything by hand or discard what it found.

## If you are changing the code

- `bin/disk-tool` is one Python file, standard library only, Python 3.9 compatible.
  The catalog (`CATALOG`, `PROJECT_FOLDERS`) is a plain table at the top.
- What users read is `README.md` (one page), `docs/` (the rest) and `CHANGELOG.md`; a new release
  is a new `VERSION` and an entry there. Keep a page true when the code changes.
- The name lives in `NAME` in `bin/disk-tool` and `NAME` in `install.sh`; the rest is text.
- Never run `scan` or `clean` against a real home folder while developing; pass
  `--home <temporary folder>`.
- Tests never run the real `crontab`, `launchctl`, `codesign` or `cc`, and never write to the
  real `~/Library/LaunchAgents` or `~/Applications`: `tests/test_schedule.py` uses fakes.
- Tests: `python3 -m unittest discover -s tests -v` (they build temporary home folders).
- `tests/first-run.sh` is for a machine that is thrown away afterwards: it installs the tool in the
  real home folder, scans it and removes the tool again. It refuses to run where the tool is.
