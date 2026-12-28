---
name: disk-tool
description: Walks the user through what fills their Mac's disk and cleans what rebuilds itself, only with their yes. Use when the user says "what's on my disk", "what's taking space", "my disk is full", "free up space", "clean my Mac", "clean caches", "what changed on my disk", "why is my disk full again", "set up disk-tool", or asks about a disk-tool scan, policy or clean.
---

# Disk walk-through

The tool is one script: `~/.local/share/disk-tool/bin/disk-tool` (below: `disk-tool`).
It measures sizes only, never reads file contents (except a project's
`gradle/libs.versions.toml`, the first 43 bytes of a `CACHEDIR.TAG`, a worktree's or
submodule's `.git` file, the `gitdir` file a worktree's repository keeps for it, git's own logs
of a project in a cache, a `cacert.pem` or `roots.pem` in an installed Python package and the
package's list `RECORD`, and what `git` reads during the checks of clean and suggest), never uses
the network, and removes nothing without `clean --apply`. You never remove files yourself:
no `rm`, no Finder, no other cleaners. Everything goes through the tool.
It reads the whole home folder and keeps its scans in `~/.local/state/disk-tool`. If you run in a
sandbox that does not allow this, ask the user to allow the command; do not point the tool at
another folder. What a sandbox hides would show as "macOS privacy protection".

## Where did the space go?

For “why is my disk full again?” or what changed, run `disk-tool why` first.
If a macOS update is waiting for a restart, name it first because installing it gives the space back.
It reads the watch and clean logs without scanning. The default is seven days.
Each `watch` compares with the last `watch`, even after a manual scan. Its record
in `~/.local/state/disk-tool/watched.json` keeps sizes and what could be read.
If the same part was readable twice, the tool can report changes there. A change
inside a blocked folder can show up on the day it was read again. The log cannot
date files seen for the first time or explain every change in coverage.
Use `--since 30d` or a date like `--since 2026-01-31` for another period.
`disk-tool why --all` names every change instead of the biggest. For one thing or one kind,
run `disk-tool history <path or id>` (`--since 30d`): its size over time, when it changed, was
used, was cleaned by the tool, and whether it came back.
Give free space then and now, what grew most and when, what came back and what
is unexplained. Clean results are already included. Older entries only cover big
changes. If the history answers the question, stop here. If there is too little
history, say so and start the walk-through below.

## Disk walk-through

1. Run `disk-tool explain`. If its last line is `Last scan: never`, this is the first run:
   tell the user in at most five plain lines how it works (what it measures, what it never
   does, that macOS may ask for access to some folders, that the scan takes a few
   minutes). Otherwise skip the explanation.
   On the first run, before the first scan, ask once: "Is there a folder whose contents
   must not show up, such as an employer's code or client work?" For each one they name,
   run `disk-tool private add <path>`. A scan then shows only that folder's path
   and total size. Never look inside a private folder yourself (no `ls`, `du`, `find`),
   and never guess what it holds. `disk-tool private list` shows them;
   `disk-tool private add` works any time later too.
   If `scan` or `watch` says the private folders changed during the scan, it saved
   nothing. Run that command again with the new list.
2. Run `disk-tool scan --json --time-limit 540` (it can take 10 minutes: let the
   command run that long, or run it in the background and wait for it).
   Never pass `--home`: that is for tests. macOS may show the user a prompt asking whether
   the terminal may open a folder; tell them before the scan that they can answer it or
   ignore it. A folder macOS holds for more than 20 seconds is skipped, never waited on;
   the scan also adds up a few folders outside the home folder, read-only.
3. Tell the user the result in plain words, short:
   - On a later run, lead with `changes`: free space then and now, what is new, what grew,
     what shrank. `changes.newly_measured` is what the last scan skipped or measured only
     partly (`last_time`): say it was measured now and skipped last time, never call it
     new or grown. `changes.kinds` already leaves it out.
   - Free space, and where the used space is (`disk`): home folder, the folders outside it
     (`outside` includes /Applications, /Library, /Users/Shared, /private/var, /opt,
     /usr/local and /System/Library/AssetsV2 for simulator systems, voices and updates),
     and the rest it could not measure (other accounts, which it never looks
     into, and system data the account may not read). Free space is approximate: Finder
     also counts purgeable space as free. Mention local snapshots if any.
   - Nothing outside the home folder is ever a clean candidate. If something there is big
     (Xcode in /Applications, Homebrew in /opt), say what it is and that removing it is
     the user's call, done with the app's own uninstaller or `brew`, not with this tool.
   - Use `on_disk` for sizes. Copies share space, so `bytes` in Finder can be larger.
     Where the disk cannot report sharing, each copy counts in full.
   - The biggest things, each with its kind in words: cache (comes back by itself),
     temporary, developer files, app data, your files, not in the catalog.
   - Say which space is cache and which is not.
   - `unknown` items: name the biggest with what is inside (`biggest_inside`, two levels
     deep for big folders) and how much of the folder is already counted under other
     kinds (`counted_elsewhere`, such as node_modules); the user decides about the rest.
     Do not guess what they are beyond what the path shows.
   - `not_measured`: one line, and the Full Disk Access hint once if the reason is
     `privacy` or `no-answer` (macOS held the folder, usually behind a prompt). Never
     present these as empty. A row with `part_of` makes that item only partly measured.
   - `changes.not_readable` (with `not_readable_total`): items the last scan read that
     this one could not read, or only partly. They are not shrunk or gone; say so in one
     line with the count and their size last time.
   - If `complete` is false, say why in one line from `incomplete_reason`: the time limit
     (name the areas in `not_reached`; sizes there are lower bounds) or folders macOS did
     not answer for (they are not measured).

## Policy (once, then when the user wants a change)

4. Run `disk-tool policy show`. If it says "not saved yet", propose the defaults in a few
   lines: caches that rebuild themselves are cleaned after 30 days unused; your files are
   kept; everything else is "ask". Mention any big `ask` items that look like good
   candidates. Write the policy only after the user agrees: `disk-tool policy init`, then
   `disk-tool policy set <kind-or-id> <keep|ask|clean> [--older-than-days N]` for each
   change they asked for. Never set anything in `user` or `unknown` to clean (the tool
   refuses anyway).

## Suggesting a rule

When a scan is done, or the user asks for space, run `disk-tool suggest` (it can measure for up
to a minute). It lists caches and project folders the policy says `ask` for, where a rule
would free 500 MB or more within a week. Offer **one**, the biggest: what it is, how the tool
knows, what it frees today and within 7 days, and what the days rest on. Say it plainly when
the days are only a default, and why. Say that macOS does not note
every read (such as a script that another program runs), so a thing in use can look quiet, and
that the dry run comes first.
Only after a yes to that one suggestion run the command it prints; then show the dry run
(`disk-tool clean`). A yes to one suggestion is not a yes to the next. If the user does not want
it, `disk-tool policy set <id> keep` ends it; if they only want to wait, change nothing.
Never switch on a rule because a watch line or the list names it.
“Known, without a rule” is no suggestion: say what it knows and why it waits, and offer no
rule for it.
If it ends with “Rules that look too short”, say which things keep coming back and offer the
longer wait it prints, again only with a yes.

## Undecided items

When the user is still short on space after a clean, or asks "what is new here?", run
`disk-tool undecided` (`--since 30d` for only what appeared lately; `--json` for the
fields). It lists what the policy says `ask` for and nothing decided yet, biggest first,
with the date each was first seen and how much it grew since. Walk the biggest few with
the user, one at a time: say what it is (kind, description, path), and ask keep or clean.
Record each answer at once so it sticks:
`disk-tool policy set ~/path keep`, or for what the tool may clean,
`disk-tool policy set ~/path clean --older-than-days N`. An id instead of a path decides
every item with that id. `unknown`, `user` and private folders can only be kept (the tool
refuses clean). “May be a cache” is a hint from its name, or from its app keeping it out of
backups: pass it on as that, never as a reason to remove it. A private folder shows as its path and total only; never look inside it.
If it says the last scan could not read folders an earlier scan measured (`not_readable`
in `--json`), say that the list leaves those out, so an empty list is not an all-clear.

## Cleaning

5. Run `disk-tool clean` (a dry run). Show its list, what it leaves alone and why,
   and the estimated space freed now and when the Trash is emptied. Shared space
   returns with the last copy. Some caches are cleaned part by part (Xcode DerivedData,
   `~/.konan`, JetBrains, Swift packages, Gradle versions): the list names each part,
   and the parts in use stay. Build output goes only when its project is idle too.
   Caches and developer files also stay when a file in them was read within the days; the
   list says “used N days ago (a file in it was read)”. What a running program uses stays, and
   for build output that is the whole project: a terminal open in it is enough. `--apply` checks
   each thing again right before it moves it, so it may leave some of the list: say which and why.
   Git worktrees are `ask` until the user names them: `disk-tool policy set
   git-worktree clean` (60 days by default) or one worktree by its path. `clean --path`
   skips that rule and the days (a keep rule and the git checks still hold): use it only
   for a worktree the user named. A listed worktree is removed with `git worktree
   remove`, not moved to the Trash: say so. Never remove a worktree yourself.
   Unused Docker volumes are off until the user turns them on: `disk-tool policy set
   docker-volumes clean` (7 days by default). Then the list has one line for them: volumes
   no container uses, named by Docker itself (a 64-character id), older than the days and
   each under 100 MB. This rule skips named volumes and anything of 100 MB or more. Say
   that their space is freed inside Docker's disk image, and the Mac gets it back only when
   Docker shrinks it. A "Docker volumes: skipped" line means docker was missing, not
   running, slow or on another computer; the rest of the clean is not affected. Never run `docker` yourself to
   remove volumes.
   Stopped test containers need a separate opt-in, `disk-tool policy set
   docker-testcontainers clean`. Show the listed ids and explain that the rule covers
   all local containers labelled exactly `org.testcontainers=true` with restart policy
   `no` in state `exited`, `dead` or `created`. They must have finished more than a day
   ago by default (use creation time if never started). The tool skips remote or
   unavailable Docker. Explain before asking for approval that each listed id is
   checked again before `docker rm -v`, which also deletes its anonymous volumes of
   any size, even with the volume rule off. Named volumes stay. Container space is
   outside the total. Never remove containers yourself.
   Scratch folders of idle Orca chats need `disk-tool policy set orca-chat-scratch clean`
   (7 days by default). Each chat's folder goes to the Trash on its own. One that a running
   program uses, or that holds git work not saved elsewhere, stays (test repositories
   below a `pytest-of-*` folder do not count as work). Say before turning
   it on that reports an agent left only there go too.
   What the tool moved to the Trash goes for good only with `disk-tool policy set
   moved-to-trash clean` at the first clean on or after the due date (7 calendar days
   after the move by default, at any hour). Before turning it on, say
   plainly that this second step cannot be undone. The dry run lists these under "Would
   delete for good from the Trash": show that part separately. It never covers what the
   user put in the Trash or took out and put back. A mark from macOS does not count as
   a write. "Stays in the Trash" names the reason. Never empty the Trash yourself.
6. Only after the user says yes to that list, run the command the list ends with (`disk-tool clean
   --apply --plan <id>`; in `--json`, `plan` is the id). A yes earlier in the conversation, or to a
   different list, does not count. If it says the id is not the newest list, it removed nothing:
   run `disk-tool clean` again, show the list and ask again. Never leave out `--plan`. Then report how much is free
   now, how much waits in the Trash, and when the tool deletes it, or that the user must
   empty the Trash (the output says which). Space in the Trash is not free yet.
7. "You can remove X now": for single items the policy says `ask`, suggest them by path and
   size, never `user` items. On a yes, run `disk-tool clean --path <rel>` (rel as `scan`
   shows it, repeat `--path` for several), show the dry run, and on a yes to that list run
   the command it ends with.

## Regular scans

If the user wants it to run on a schedule, offer `watch`: it scans, adds one line to a
change log (free space then and now, the biggest items that are new, grew, shrank or are
gone), and warns them before the disk is full.

1. Run `disk-tool schedule on` (no `--yes`: it only prints the plan and changes nothing).
   The default is a daily `watch` at 10:00 (`--watch-at HH:MM` for another time), from their
   crontab, while the Mac is awake. If they also want cleaning on a schedule,
   add `--clean daily` (every day at 11:00, `--clean-at` for another time) or `--clean weekly`
   (`--clean-day` too; things can then wait up to a week longer than their rule says): a scan,
   the dry run, then `clean --apply` of that list, each only if the one before worked; it
   needs a saved policy.
   `--via launchd` (new, being verified: say so) starts it through a small app of the
   tool's own instead; turning one on removes the other.
2. Show them the plan: what runs when, the files it writes, and what it removes. Explain the
   three choices for what the runs may see, in plain words:
   - no extra access: works, sees less, and the tool says what it missed;
   - `--via launchd` with Full Disk Access for `~/Applications/Disk Tool.app`: access for
     this tool only. Recommend this one to someone who wants full coverage, and say it is
     new and being verified, so step 4's check decides. Also say its limit: a program that
     already runs as them could change the tool's file and use that access too;
   - `--via cron` (the default) with Full Disk Access for `/usr/sbin/cron`: warn them that every line in
     every crontab on the Mac gets the access too.
3. Only after they say yes to that plan, run the command the plan printed (it ends with
   `--yes --plan <id>`, so it does only that plan; if the schedule changed in between it
   changes nothing and prints the new plan: show it and ask again). A yes earlier in
   the conversation, or to a different plan, does not count: if any option changes, show the
   new plan and ask again. `schedule off` works the same way: the plan, their yes, `--yes`.
4. Giving Full Disk Access is their step; never try to do it for them. Read them the step
   the command printed, then how to check it: with `--via launchd`, the `launchctl kickstart` line it printed
   runs the watch now (they run it); with cron, wait for the next run. Once that scan is
   done `disk-tool schedule check` says *full coverage: yes / no / not known*, for the
   schedule that is on now. Report that answer, never assume it; *not known* is not a yes.

`disk-tool schedule show` (reads only) says what is scheduled. If `schedule check` says no
after they gave the access, say so plainly and show what it printed. A run that could not
read folders the run before could lists them as *not readable this time*, never as shrunk or
gone.

An alert means free space is below 40 GB, dropped by more than 5 GB since the last watch,
or one item grew by more than 3 GB. Then `watch` exits with code 3 and shows a macOS
notification naming the free space and the biggest causes; its last line counts the
undecided items. An item set to keep still alerts when it grows past the limit. The
scheduled `watch` uses these default limits (`watch --min-free-gb N`, `--max-drop-gb N`,
`--max-item-growth-gb N` change them for a run by hand).

Schedule only through `disk-tool schedule`: never edit the crontab, run `launchctl` or add
login items yourself.

Alerts name what grew most in seven days. For individual runs after `why`, use
`disk-tool watch --log` (last 10 runs, `--log N` for more).

When the user asks why space came back or what the last clean removed, run
`disk-tool clean --log` (last 10 cleans, newest last, `--log N` for more). Say what
went to the Trash, and what was deleted (“deleted for good: trash item” is the second
step). “Did not finish” means the log has no end for that run. “Not confirmed” or “result not known” means the item may still be
there or may be gone. Count only confirmed removals. Use `--json` for the names
behind each group left alone.

## If something fails

- The tool stops with a traceback, or does what this page does not say: run `disk-tool report` and
  show the user its text. It holds versions, counts, sizes and the lines of the tool where it
  stopped, no names from the disk, and it sends nothing. Offer to open an issue with it at
  https://github.com/dimabalony/disk-tool/issues/new?template=fault.yml and do that only after
  their yes to that very text. Add what they asked, what happened and what they expected, without
  names of folders, files, people or projects. Never paste the traceback itself: it names their
  account. For a security problem use the private way in SECURITY.md, not an issue.
- `no policy yet`: run step 4.
- `No scan yet`: run step 2.
- Exit code 2 with a policy message: show the message; the policy file is
  `~/.config/disk-tool/policy.json` and the user may fix it by hand.
