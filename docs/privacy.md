# What it reads, what it never does, and private folders

[Back to the first page](../README.md)

## What it never does

- Open or read your files. It looks at sizes and dates only, except a project's
  `gradle/libs.versions.toml` (for the Kotlin version), the first 43 bytes of a file named
  `CACHEDIR.TAG` (does it mark a cache?), a `.git` file (the pointer
  a git worktree or submodule has), the `gitdir` file a worktree's repository keeps for
  it, git's own logs of a project in a cache, a `cacert.pem` or `roots.pem` in an installed Python
  package and the package's list (`RECORD`: did the package bring it?), and what `git` itself
  reads when `clean` or `suggest` checks a git project. None of that counts as a use of the file:
  the tool asks macOS not to move the read dates. `git` moves a few all the same, so the tool
  keeps in `git-reads.json` which files (as a code, not by name) and their read date before. Any
  other read counts as a use.
- Use the network or send anything anywhere. No telemetry.
- Remove your own files (*user*) or anything it does not recognise (*unknown*).
- Look inside another account's folder, or remove anything outside your home folder.
- Follow a link out of your home folder, or touch a git project with uncommitted or
  unpushed work, or with ignored files that do not come back by themselves. The
  exceptions: test repositories below `pytest-of-*` in an Orca chat's scratch folder, and in a
  cache the commits of a repository that counts as a download (git's own logs show that nobody
  worked in it, or it holds no files, has a remote and no branch that git shows as not pushed).
  A copy made with `git clone --bare` or `--mirror` shows none unless somebody changed its
  settings, so a commit that is only there goes with it. A stash keeps a repository in both
  cases.
- Run `docker system prune`, `docker volume prune` or anything with `--force`. With the
  `docker-volumes` rule on, it reads through the `docker` command and removes only listed
  volumes with `docker volume rm`, never on a Docker on another computer. The separate
  `docker-testcontainers` rule uses `docker rm -v` only for listed local test containers.
- Delete from the Trash what it did not put there, unless you turn on `trash` or name the
  item.
- Run by itself unless you turn on `schedule`. Your agent shows you the plan (`schedule on`)
  and runs the `--yes` form only after you say yes to that plan. Full Disk Access is
  always yours to give.

## Folders macOS keeps closed

Folders macOS keeps private (Mail, Messages, some app data) show as *not measured*, never as
empty. macOS may ask whether your terminal may open some of them; answer or ignore it. A
folder macOS holds for more than 20 seconds is skipped, and a whole scan stops after 10
minutes (an hour when a schedule started it) with what it has and names what it did not
reach, so it never hangs.

## Private folders

If a folder holds work whose contents must not show up anywhere, such as an employer's
checkout or client files, mark it private (your agent asks on the first run):

```sh
~/.local/share/disk-tool/bin/disk-tool private add ~/Developer/Acme
```

The report then shows that folder as one line, its path and total size. Nothing inside it
is listed, matched, saved with the scan, shown while scanning, or ever cleaned, and
marking it also removes details inside it from earlier scans, both logs and the record. `private list` shows
them and `private remove` undoes one. They live in `~/.config/disk-tool/private.json`.

## Uninstall

```sh
~/.local/share/disk-tool/install.sh --uninstall
```

It removes the skill links for Claude Code and Codex, your policy, the saved scans, both logs, the record and the tool itself. If the
tool runs on a schedule, first run `~/.local/share/disk-tool/bin/disk-tool schedule off
--yes`; the uninstaller stops and says so while its crontab lines, the app or its launchd
agents are there, or when it cannot read your crontab. It also removes nothing, and says what is
there, when you have work of your own in the tool's folder: a change, a stash, or a commit that is
on no remote.

## Telling us about a fault

`disk-tool report` prints a short text without a single name from your disk. It sends nothing;
you read it and paste it into a [fault report](https://github.com/dimabalony/disk-tool/issues/new?template=fault.yml).
What can be in it is a fixed list, and everything else stays out:

- the version and commit of the tool, the versions of macOS and Python, the processor;
- the size of the disk and the free space, rounded to 1 GB;
- how long the last scan took, whether it was complete, and for each kind the count and the size;
- how many folders were not measured, and why;
- whether a schedule is on and which way (cron or launchd), and the exit code of its last runs;
- the last crash: the kind of error, the command, how many days ago, and the lines of this
  tool's own file it went through. Never the text of the error: that can name a folder.

If the report itself fails, it prints one line instead: the version, the kind of error and the line
of the tool.
