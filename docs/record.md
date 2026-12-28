# The record: what changed, when, and what to do about it

[Back to the first page](../README.md). Below, `disk-tool` is `~/.local/share/disk-tool/bin/disk-tool`.

- [Where did the space go?](#where-did-the-space-go) (`why`)
- [One thing over time](#one-thing-over-time) (`history`)
- [What is worth a rule](#what-is-worth-a-rule) (`suggest`)
- [Alerts](#alerts) (`watch`) and [undecided things](#undecided-things) (`undecided`)
- [Clean history](#clean-history) (`clean --log`)
- [The files](#the-files)

## Where did the space go?

Run `disk-tool why` for the last seven days, or `disk-tool why --since 30d` for a month.
A date such as `--since 2026-01-31` works too. It compares the nearest recorded day
with the latest one, without scanning. It shows when space went, what gave space back,
cleans and the unexplained difference. It lists the ten biggest changes each way
and adds up the rest. Use `--json` for the full list. Older log entries
cover only big changes, so more may be unexplained. `disk-tool why --all` names every
change instead of the biggest.

Each `watch` compares with the last `watch`. A manual `scan` in between does not
change that comparison. The file `~/.local/state/disk-tool/watched.json` keeps each
item’s last known size and which parts the tool could read. Each watch adds one line
to `changes.jsonl` with the changes, free space, totals across the disk, the local
snapshot count and up to 20 large item changes. The line also says whether a macOS
update is waiting for a restart (`macos_update_waiting`). A missing or null value
means the watch could not tell.

When an update is waiting, `why` groups the space it took on the start volume
(Preboot), System, Update, Recovery and in `/System/Library/AssetsV2`. The size
comes from adding up the changes recorded there since the last watch that saw
no update waiting. Files that became readable for the first time do not count
as growth. `why` shows only the growth during the period you asked about.
Without that earlier reading or any growth, it names the update without a size.
Other changes keep their own names.

Some watches at the start of the period may have no answer about updates.
If the first known answer is “waiting”, `why` counts the space that came back
from that watch to the first one that saw the update installed. Earlier changes
keep their own names. If another update then arrived, you see both.
In `why --json`, the update rows in `took` and `gave_back` have a `size` in bytes.
When it is unknown, `size` is null and the row adds zero to the total.

If a folder stays partly readable, the tool can compare the same parts each day.
Changes it could not see count when it can read the folder again. A first reading
cannot say when the files arrived. Changes during a catalog update or a change of
privacy settings can also go unexplained. A manual `scan` compares with the latest
scan and skips that comparison once if the catalog or private folders changed.

## One thing over time

Each `watch` also adds one line to `history.jsonl` in the same folder: everything of 1 MB or
more that is new, gone, or whose size, last change or last use moved. The first line names
all there is. Lines older than 400 days go, and so do lines dated later than now, which a wrong
clock left. A manual `scan` adds nothing, and what a run
could not read is neither gone nor changed. With hundreds of changes a day the file can reach
some tens of MB in a year.

```sh
disk-tool history ~/app/build              # one thing
disk-tool history gradle-build --since 30d # one kind: a catalog id, or cache, dev, ...
```

It prints the date, the size, the change and what happened: new, changed, used, gone, cleaned
by this tool, or “came back after 5 days” when something a clean removed is there again
within 30 days. `--json` gives the same for a program.

## What is worth a rule

`disk-tool suggest` lists the caches and project folders your policy says *ask* for, when a
rule would free 500 MB or more within a week:

```text
1. Gradle build output, 24 folders
   How it knows: a folder `build` next to `build.gradle` or `build.gradle.kts`. The next build makes it again.
   Frees 0 B today and 1.9 GB within 7 days if nobody uses them (2.1 GB on paper).
   After 7 quiet days 1 of 23 were used again (record of 34 days).
   Switch it on: disk-tool policy set gradle-build clean --older-than-days 7
```

It asks the same questions as the next clean would (last use, git, running programs), counts
space that copies share once, and says “at least” when a minute was not enough to measure.
When it cannot see which files programs use, it names the kinds it had to leave out for that.
The days come from the record: the shortest of 7, 14 and 30 quiet days after which
at most 1 in 20 things was used again, counted over at least 20 things and a record at least as
long as those days. With less it proposes 30 and says that this is a default. When more are
used again even after 30 days, it suggests nothing. What no run saw never counts as quiet.

After that it names what it knows but cannot suggest yet, at most five kinds of 500 MB or more
without a rule. These numbers come from the last scan alone:

```text
Known, without a rule:
  Gradle build output: 24 folders, 2.1 GB. After 30 quiet days: 12.0 MB within 7 days.
```

It never writes the policy: the last line of a suggestion is the command that does.
`disk-tool policy set gradle-build keep` ends a suggestion. Your own files, private and unknown
folders, and rules that must be named (worktrees, Docker, chat folders, the Trash) are never
suggested, except the one for marked caches. `watch` names a suggestion once, and again when it
would free twice as much.

At the end it lists rules that look too short: of at least 10 things that very rule removed in the
last 60 days, more than 1 in 5 came back within 30 days. What you picked with `--path` counts for
no rule.

## Alerts

A watch alerts when free space is below 40 GB, dropped by more than 5 GB since
the last watch, or one item grew by more than 3 GB
(`--min-free-gb`, `--max-drop-gb`, `--max-item-growth-gb` change these). An alert prints
free space and what grew most in seven days, shows a macOS notification (`--no-notify` turns it
off) and exits with code 3. A completed run without an alert exits with 0.
When free space is low or has dropped, the alert and notification name any waiting
macOS update and give its total size when known. For example, free space might
drop by 9.6 GB today while an update downloaded yesterday still takes 20.9 GB.
Installing it gives that space back.

If the private folder list changes during a scan or watch, the tool saves nothing
and exits with 1. Run the command again with the new list. A run that could
measure nothing (the home folder did not answer) saves nothing, adds no line and exits with 2.
`watch --log [N]` prints the last N runs in plain words. Private folders appear there as
their path and total only.

## Undecided things

Anything new that your policy says *ask* for is *undecided*. `undecided` lists those items
biggest first, with the date each was first seen and how much it grew since
(`--since 30d` keeps only what appeared lately). Decide one with
`policy set ~/path keep` (or `clean --older-than-days N` where the tool may clean it):
the decision is saved under `paths` in the policy file and the item leaves the list. An
item you keep still shows in a watch alert when it grows past the limit. The alert's
last line says how many items are undecided. For things of 100 MB or more it also says “may be a
cache” when the app keeps them out of backups or the name says so. That is a hint for you:
*unknown* and *user* things can never be cleaned. When the last scan could not read folders an
earlier scan measured, `undecided` says how many, since what is in them is not listed.

## Clean history

`clean --log` shows the last 10 cleans, newest last. Use `clean --log 25` for more
or add `--json` for the plans and results. It only reads. Every `clean --apply`,
including an existing scheduled job after an update, records who started it, free space
before and after, what went where, skips and failures. Items left alone are grouped
by reason. Use `--json` for the full list. No schedule change is needed.
“Did not finish” means the end was never recorded. A removal can finish just before
the tool stops, so planned items with no recorded result show as “result not known”.

For `docker rm -v`, “gone with the container” means an attached volume was absent
when checked afterwards on the same Docker socket. Another program could have
removed it. “Not known” means the tool could not confirm what happened.

The state folder holds the watch history in `changes.jsonl`, the record of every change in
`history.jsonl` and the clean log in
`~/.local/state/disk-tool/cleans.jsonl` (owner only, up to 200 runs or 5 MB).
The newest run is always kept whole, even if it alone exceeds 5 MB. Of older runs it
keeps what still waits in the Trash, so `moved-to-trash` can find it.
The tool writes before cleaning and after each item or batch. If it cannot start
the log, cleaning stops. On a full disk it warns and keeps the lines in memory,
retrying as it goes. If space never returns those lines can be lost.

## The files

Your rules are in `~/.config/disk-tool`: `policy.json` and `private.json`
([private folders](privacy.md#private-folders)). The rest is in `~/.local/state/disk-tool`:

| File | What it holds |
|---|---|
| `latest.json`, `previous.json` | the last two scans |
| `watched.json` | each item's last known size and which parts the tool could read, for the next `watch` |
| `changes.jsonl` | one line per `watch`, for `why` and `watch --log` |
| `history.jsonl` | one line per `watch` with everything that moved, for `history` and `suggest` |
| `first-seen.json` | when each item was first seen and its size then, for `undecided` |
| `cleans.jsonl` | the clean log |
| `git-reads.json` | which files `git` read, as a code, and their read date before |
| `coverage-*.json`, `schedule-changed.json` | for `schedule check`: how much the last runs could not open, and when the schedule changed |
| `last-exit-*.json` | the exit code of the last run a schedule started, one file per step |
| `last-error.json` | the last crash: when, version, command, kind of error, and the lines of this tool it went through. No text of the error, no value |

`disk-tool report` puts numbers from the last two rows and the last scan into a text for a
[fault report](privacy.md#telling-us-about-a-fault).
