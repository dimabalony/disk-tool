# disk-tool *(working name)*

See what fills your Mac's disk, in plain words, and clean what rebuilds itself, only with your yes.
A small scanner plus a guide for Claude Code: no dependencies, no network, nothing running in the background unless you schedule it.

## Set it up

Paste this into Claude Code:

```text
Set up https://github.com/dimabalony/disk-tool for me and walk me through my disk.
```

Claude installs it, explains in a few lines how it works, scans, and tells you what it found:
how much space you have, what takes it, what is cache and what is not, what you could remove
now. Later, ask *"what's on my disk?"* and it leads with what changed since last time.

## How it works

1. **Scan.** It adds up the size of every folder in your home folder (sizes and dates only)
   and sorts the space into six kinds:

   | Kind | What it is | Example |
   |---|---|---|
   | cache | rebuilds by itself | `~/Library/Caches`, Xcode DerivedData, npm, pip, Homebrew downloads |
   | temp | leftovers | the Trash, logs, old simulators, old iOS debug files |
   | dev | comes back with a command | `node_modules`, `.venv`, build folders, Docker disks |
   | apps | app data and settings | `~/Library/Application Support` |
   | user | your own files | Documents, Desktop, Downloads, Pictures, Movies, Music |
   | unknown | anything else that is big | you judge these |

   On APFS, the Mac file system, copies can share space. The tool divides shared space
   among the copies and adds each copy’s own blocks. In JSON, `on_disk` is this estimate
   and `bytes` counts each copy in full. After a rewrite, macOS can lose track of how
   many copies still share a block. For files of 1 MB or more the tool then counts half
   the shared space. Smaller copies count as fully shared while macOS groups them.
   Where the disk cannot report sharing, each copy counts in full.

   It keeps the result, so the next scan can say what is new or has grown. Something the
   last scan skipped or measured only partly is shown apart, as *measured now, skipped last
   time*, and is not counted as new or grown. The other way round, something this scan
   could not read is shown as *not readable this time*, never as shrunk or gone, and
   `clean` leaves it alone until a scan reads all of it.
2. **Policy.** One small file, `~/.config/disk-tool/policy.json`, says per kind, per item
   or per path: *keep*, *ask*, or *clean when unused for N days*. The defaults clean only caches that
   rebuild themselves, after 30 days unused. Claude writes it only after you agree.
3. **Clean.** First a dry run: the exact list and how much it frees. Only after your yes to
   that list does it remove them, moving them to the Trash where it can. The estimate
   separates space freed now from space freed when the Trash is emptied. Shared space
   returns only when the last copy goes. For partly rewritten copies with an unknown
   count, “at least” includes only their own blocks. The clean log also shows measured
   free space.

   What *unused for N days* means:
   - For caches, developer files and project folders the days count from the later of two
     dates: when something in it last changed, and when a file in it was last read. The dry
     run says which one keeps it: “changed 3 days ago” or “used 2 days ago (a file in it was
     read)”. Listing a folder is no use of it, and neither is what this tool or its git checks
     read. **macOS does not note every read.** It notes when it starts a compiled program or
     loads a library itself. A plain read often moves the date only the first time after
     a change, and some disks note none at all. So a script that another program runs (a
     shell or Python script, a tool in `node_modules`) can be in use every day and look unread.
     The waiting days are there for that, together with the look at running programs
     below: a noted read keeps a thing, but no noted read is no proof that nobody uses it.
     For everything else (logs, the Trash, chat folders, worktrees, Docker) only changes count.
   - **What a running program uses stays**: it works in the folder, or has a file in it open. For
     build output and dependencies that is the whole project, so a development server that has run
     for days keeps its `node_modules`, and so does a terminal that is open in the project. If
     the tool cannot see all files that programs use, only caches it knows by their place
     still go; the rest stays, and it says so.
   - `--apply` asks everything again for each thing right before it moves it: its size and dates,
     that it is the very folder the dry run listed, the git checks, the running programs (that
     look is at most five seconds old), your policy.
   - Some caches are cleaned part by part: Xcode DerivedData (per project), `~/.konan`
     (per Kotlin/Native version and dependency), JetBrains caches (per IDE version),
     Swift Package Manager (per package) and Gradle versions. Each part goes when nothing
     in it changed or was read for N days; the rest stays. A Kotlin/Native version that a project's
     `gradle/libs.versions.toml` names is kept, and so is every version while a catalog
     cannot be read.
   - Build output and dependencies (`node_modules`, `.venv`, `build` and the like) go
     only when their project is idle too: no commit and no change to the project's own
     files for N days. A `git status` is not use. A file or folder that came or went is,
     so what one clean leaves of a project waits N days again after it moved the rest.
     The dry run takes the last use of a project from the last scan. `--apply` looks at the
     project again and leaves the output if it was used since, or if it cannot tell, so it may
     keep more than the dry run listed.
   - Some programs mark their cache with a file `CACHEDIR.TAG` (the
     [cache directory tagging](https://bford.info/cachedir/) rule). The tool finds such folders in your
     projects and in hidden folders of your home folder and shows them as `marked-cache`.
     They are *ask* until you set a rule for `marked-cache` or for one of them by its path; a rule
     for all of `cache` does not reach them. The mark never counts in Documents, Desktop,
     Downloads, Movies, Music, Pictures, Public or a cloud folder, in git's own files, in or around
     an app or a git repository, or in a private folder. A marked folder that holds something with
     a rule of its own (a known cache, the output of a project, a path in your policy) stays whole,
     whatever that rule says.
   - A git worktree made with `git worktree add` is *ask* until you name it
     (`policy set git-worktree clean`, 60 days unless you give `--older-than-days`).
     Then it is offered only when it is not locked, nothing in it is uncommitted, staged
     or untracked, it holds no ignored files beyond build output and marked caches (a `.env`, a key
     file or another git project keeps it, inside those too), no file is marked assume-unchanged or
     skip-worktree, its branch has a remote-tracking upstream with every commit (as far
     as this Mac knows: git does not ask the server), no other commit was made in it and left
     there, and no commit or file changed for N days. Its repository must be inside your home
     folder. `--apply` checks all of this again right before it runs `git worktree
     remove`, which removes it instead of moving it to the Trash; the branch stays.
   - **Git work inside a folder keeps the whole folder**, whichever rule would clean it: a cache, a
     part of one, an app's data, a chat folder, or one you name. The tool asks this for the dry
     run and again right before the move, and the reason names the project and the file or commit.
     The folder stays when a git project in it has
     - changes that are not committed, or a stash;
     - commits that are not pushed (all of them, when there is no remote), are on no branch
       (detached HEAD), or were made there and are now only in `git reflog`; also in a worktree that is
       gone but that git still lists. An older version that an amend or a rebase replaced does not
       count, and neither does a commit that only a tag names, unless it was made there;
     - files git ignores that do not come back by themselves, such as a `.env`. As for a worktree,
       build output next to its project's file (`node_modules`, `build` ...), `__pycache__`, a folder
       marked with a `CACHEDIR.TAG` (`.pytest_cache`) and `.DS_Store` do not count, but a `.env` or a
       key file inside them does (not a `cacert.pem` or `roots.pem` that an installed package ships:
       public certificates). A git project in an ignored folder is asked these questions itself;
     - a worktree outside the folder that needs it, or its own files outside the folder;
     - a submodule with any of this, also one that is switched off (`git submodule deinit`), or
       with files in its folder while it is not checked out.

     A bare repository (one without files) with a commit keeps the folder too; in a cache it may go
     when it has a remote, no stash, and no branch of its own if it follows that remote. In a cache,
     commits count as downloaded when the whole `git reflog` of their project (no entry expired, no
     worktrees) tells only of a clone, checkouts, resets and fast-forwards; so does a commit made
     with git's inner commands (`commit-tree`, then `reset`), fetched from a folder that is gone
     since, or whose log somebody rewrote (`git reflog expire --rewrite`). When git cannot read a
     project, for example because another account owns it, the folder stays. What the tool cannot
     see is a project elsewhere that borrows objects from one in the folder (`git clone --shared`).
   - `clean --path <item>` is your own pick: it skips the *unused for N days* wait and
     works on an *ask* item, so a worktree needs no `git-worktree` rule then. A *keep*
     rule still holds, and so do every git check above.
   - Docker volumes are off until you turn them on with `policy set docker-volumes clean`
     (7 days unless you give `--older-than-days`). Test suites that start throwaway
     database containers can leave one unnamed volume per run, all inside Docker's disk
     image, which the tool never removes. The dry run then shows one line: how many volumes
     and how much, counting only volumes no container uses (running or stopped) that Docker
     named itself (a 64-character id and Docker's own label saying nobody named it), made
     more than N days ago, and each under 100 MB.
     This rule skips named volumes, anything of 100 MB or more and any volume whose
     size or age docker cannot say. `--apply` checks each one again (still
     unused, still labelled, still under 100 MB, older than the rule's days now) and
     removes only the dry run's list with `docker volume rm`: never `prune`, never
     `--force`. It runs the `docker` command, so it works with whatever Docker that talks
     to (Docker Desktop, Colima, ...); if docker is missing, not running or does not answer
     within a time limit, only this step is skipped and the rest of the clean goes on. The
     space is freed inside Docker's disk image; your Mac gets it back only when Docker
     shrinks the image, which may take a while.
   - A test run that stops early can leave a database container behind. Even stopped,
     it keeps its volume in use. Turn on `policy set docker-testcontainers clean` to
     list containers that finished **more than 1 day ago** (change the wait with
     `--older-than-days`). For a container that never started, the wait begins at
     creation. This rule is off by default, even if you clean the whole `dev` kind.
     It matches **any** container with the exact label `org.testcontainers=true`,
     state `exited`, `dead` or `created` and restart policy `no`, regardless of image.
     It runs only over a local Docker socket. If Docker is remote, missing, stopped
     or slow, the rest of the clean goes on. The dry run shows ids without counting
     their space. `--apply` checks each listed id again right before `docker rm -v`.
     This deletes the container and its own anonymous volumes **of any size**, even
     with `docker-volumes` off. Named volumes stay. Neither rule runs with `--path`.
   - **Scratch folders of Orca chats** are off until `policy set orca-chat-scratch clean`
     (7 days unless you give `--older-than-days`). Orca, an app that runs coding agents,
     keeps one folder per chat in `~/Library/Application Support/orca/chat-scratch` and
     removes it only with the chat. Each goes to the Trash on its own when nothing in it
     changed for the days. It stays while a running program uses it (works in it, or has a
     file in it open), and while there is git work in it, as in every other folder (above).
     One thing is different here: repositories below a `pytest-of-*` folder are left over from
     test runs and do not count, whatever is in them. If the tool cannot see which files
     programs use, it leaves all chat folders. One that cannot be moved to the Trash stays
     too.
   - **What the tool moved to the Trash** takes up space until the Trash is emptied. With
     `policy set moved-to-trash clean` a later clean **deletes it for good**, 7 days after
     the move (`--older-than-days` changes that). The dry run lists these apart, under
     "Would delete for good from the Trash". See [below](#the-second-step-deletes-for-good).

Folders macOS keeps private (Mail, Messages, some app data) show as *not measured*, never as
empty. macOS may ask whether your terminal may open some of them; answer or ignore it. A
folder macOS holds for more than 20 seconds is skipped, and a whole scan stops after 10
minutes (an hour when a schedule started it) with what it has and names what it did not
reach, so it never hangs.

Outside your home folder it measures /Applications, /Library, /Users/Shared, /private/var,
/opt, /usr/local and /System/Library/AssetsV2 (simulator systems, voices and updates).
It names other accounts without looking inside them and counts local Time Machine snapshots.
Nothing outside your home folder is ever offered for cleaning. If macOS blocks access,
you can give your terminal app Full Disk Access in System Settings › Privacy & Security.

## Never surprised by a full disk

`watch` is made to run on a schedule. `schedule` sets that up, so you never edit a
crontab or a launchd file by hand:

```sh
~/.local/share/disk-tool/bin/disk-tool schedule on          # the plan: changes nothing
~/.local/share/disk-tool/bin/disk-tool schedule on --yes    # install it
```

By default that is a daily `watch` at 10:00 (`--watch-at HH:MM`), from your crontab.
`--clean daily` adds a clean every day at 11:00 (`--clean-at HH:MM`), `--clean weekly` one a
week (`--clean-day sun..sat`, Sunday by default). With `weekly` a thing can wait up to a week
longer than its rule says. A scheduled clean is a scan, then the dry run, then
`clean --apply` of exactly that list, each only if the step before worked. It needs a saved
policy. Changing how often it cleans keeps the app described below and its access.

`schedule show` lists what is scheduled, `schedule off --yes` removes it. The plan ends with
the command that does it, with `--yes --plan <id>`: that command does only the plan you saw,
and if the schedule changed in between it changes nothing and shows the new plan.

Scheduled runs use the same rules and saved scans as the terminal you ran `schedule on` in.
If `XDG_CONFIG_HOME` or `XDG_STATE_HOME` moves them, the crontab lines or the launchd
agents name those folders (crontab lines also when the crontab sets the variable itself);
run `schedule on --yes` again after you change either. The launcher passes on nothing else
that is set around it.

Changing the schedule is all or nothing as far as it can be: if a step fails, or the
crontab does not read back as written, it puts the crontab, the agents and the app back to
how they were (keeping crontab lines something else added meanwhile) and says so. If putting
back fails too, for example when launchd refuses to load the old agent again, it says
"Could not put everything back" and what is left; `disk-tool schedule show` then says what
is scheduled. Only one change runs at a time, and the old schedule goes off before the new
one goes on, so the two never both run.

There are two ways to run it. Turning one on removes the other, so nothing runs twice.

- `--via cron` (the default) writes lines into your crontab (they end with
  `# disk-tool schedule`) and replaces a line you once added by hand for this tool; every
  other line stays as it was. A run missed while the Mac slept is skipped.
- `--via launchd` (**new, being verified**) is the way to give access to this tool only. It
  builds a small app, `~/Applications/Disk Tool.app`, and one or two launchd agents in
  `~/Library/LaunchAgents` that start it. The app is compiled on your Mac with `cc` (part of
  the Command Line Tools); its source is inside it, in `Contents/Resources/launcher.c`. It
  can start only the watch and the clean. A run missed while the Mac slept happens
  when it wakes.

### How much the scheduled runs may see

macOS keeps Desktop, Documents, Downloads, Pictures and parts of Library closed to
scheduled programs until you allow it. You choose, under System Settings > Privacy &
Security > Full Disk Access:

1. **No extra access.** It works, sees less, and says what it missed.
2. **Access for the tool's own app** (`--via launchd`; recommended for full coverage, but
   new and being verified): add `~/Applications/Disk Tool.app`. Only this tool gets the access, not cron and not your
   other scripts.
3. **cron with Full Disk Access:** add `/usr/sbin/cron`. The widest choice: every line in
   every crontab on this Mac gets the access too.

Choice 2 has limits. The app starts the tool's own file in `~/.local/share/disk-tool`, so a
program that already runs as you could change that file, or replace the app before you add
it, and borrow the access. The app is
signed only on your Mac, so macOS knows it by its exact build: changing the times or updating
the tool normally keeps the access, but if `schedule on` says it builds the app again, remove
the old entry and add the app again. How macOS passes the access on to the Python program the
app starts is not documented by Apple in full, so check that it worked:

```sh
launchctl kickstart gui/$(id -u)/io.github.dimabalony.disk-tool.watch   # run it now
~/.local/share/disk-tool/bin/disk-tool schedule check                   # once the scan is done
```

`schedule check` answers *full coverage: yes / no / not known*, for the schedule that is on
now: until it has finished a run, the answer is *not known*, and older runs show as history.
*No* means macOS kept a guarded folder, or something in it, closed, or more folders than in
the last terminal scan. *Yes* means nothing stayed closed, or the run could list the folder
that opens only with Full Disk Access (`~/Library/Application Support/com.apple.TCC`; it looks
at names only). Two equal numbers alone are *not known*: they can be different folders. The
saved numbers hold counts and eight fixed folder names, never other paths.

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
snapshot count and up to 20 large item changes.

If a folder stays partly readable, the tool can compare the same parts each day.
Changes it could not see count when it can read the folder again. A first reading
cannot say when the files arrived. Changes during a catalog update or a change of
privacy settings can also go unexplained. A manual `scan` compares with the latest
scan and skips that comparison once if the catalog or private folders changed.

### One thing over time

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

## Alerts and undecided things

A watch alerts when free space is below 40 GB, dropped by more than 5 GB since
the last watch, or one item grew by more than 3 GB
(`--min-free-gb`, `--max-drop-gb`, `--max-item-growth-gb` change these). An alert prints
free space and what grew most in seven days, shows a macOS notification (`--no-notify` turns it
off) and exits with code 3. A completed run without an alert exits with 0.
If the private folder list changes during a scan or watch, the tool saves nothing
and exits with 1. Run the command again with the new list. A run that could
measure nothing (the home folder did not answer) saves nothing, adds no line and exits with 2.
`watch --log [N]` prints the last N runs in plain words. Private folders appear there as
their path and total only.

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

## The second step deletes for good

With `moved-to-trash` on, cleaning has two steps: a clean moves a thing to the Trash, and
the first clean after 7 days there deletes it. Until then you can take it back out. After
that it is gone. It needs a clean to run: by hand,
or `schedule on --clean daily`.

The clean log is the only proof of what the tool moved. For each thing it holds the disk,
the inode, when the thing was made and when it was moved, read from the thing itself, and
when the clean that moved it started. The tool compares them for the dry run, for `--apply`,
and once more right before it deletes.
When a program has something in it open then, or macOS does not say what is open, the thing
stays as it is, and the next clean tries again. For the very last look the tool moves it into a
folder of its own in the Trash (`.disk-tool-checking`), where no program finds it by the path it
knows. There it looks once more for open files, then for anything written. What must stay after
all, or was there when a clean was stopped, goes back to its place in the Trash (at the latest
with the next clean) and stays until you empty it. macOS shows the tool only the files that
programs of your own account have open.
These stay for as long as that is so, and the dry run says why for each one the log names:

- anything you put in the Trash yourself, also under the same name, or took out and put back;
- anything that changed since the move, that something was written into since the clean that
  moved it started (a write that puts the old date back is not seen), or that a running
  program uses;
- a link, a private folder, anything with another disk in it or that macOS kept closed (a
  scheduled run may need Full Disk Access to look into the Trash);
- what a version before this one moved, or a clean that was stopped before it wrote it down;
- everything, while the clean log is damaged or cannot be read. The next `clean --apply`
  with the rule on removes the damaged lines, and what only they named stays.

A rule for one thing there comes first, with its own days:
`policy set ~/.Trash/name clean --older-than-days 90`, or `keep`. What the tool moved there is
still checked in the same way.

The older `trash` item is another rule: it covers everything in the Trash, by file age.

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

## Private folders

If a folder holds work whose contents must not show up anywhere, such as an employer's
checkout or client files, mark it private (Claude asks on the first run):

```sh
~/.local/share/disk-tool/bin/disk-tool private add ~/Developer/Acme
```

The report then shows that folder as one line, its path and total size. Nothing inside it
is listed, matched, saved with the scan, shown while scanning, or ever cleaned, and
marking it also removes details inside it from earlier scans, both logs and the record. `private list` shows
them and `private remove` undoes one. They live in `~/.config/disk-tool/private.json`.

## What it never does

- Open or read your files. It looks at sizes and dates only, except a project's
  `gradle/libs.versions.toml` (for the Kotlin version), the first 43 bytes of a file named
  `CACHEDIR.TAG` (does it mark a cache?), a `.git` file (the pointer
  a git worktree or submodule has), the `gitdir` file a worktree's repository keeps for
  it, and what `git` itself reads when `clean` or `suggest` checks a git project. None of
  that counts as a use of the file: the tool asks macOS not to move the read dates. `git` moves a
  few all the same, so the tool keeps in `git-reads.json` which files (as a code, not by name) and
  their read date before. Any other read counts as a use.
- Use the network or send anything anywhere. No telemetry.
- Remove your own files (*user*) or anything it does not recognise (*unknown*).
- Look inside another account's folder, or remove anything outside your home folder.
- Follow a link out of your home folder, or touch a git project with uncommitted or
  unpushed work, or with ignored files that do not come back by themselves. The one
  exception: test repositories below `pytest-of-*` in an Orca chat's scratch folder.
- Run `docker system prune`, `docker volume prune` or anything with `--force`. With the
  `docker-volumes` rule on, it reads through the `docker` command (which talks to the Docker
  it is set up for, normally the one on this Mac) and removes only listed volumes with
  `docker volume rm`. The separate `docker-testcontainers` rule uses `docker rm -v`
  only for listed local test containers.
- Delete from the Trash what it did not put there, unless you turn on `trash` or name the
  item.
- Run by itself unless you turn on `schedule`. Claude shows you the plan (`schedule on`)
  and runs the `--yes` form only after you say yes to that plan. Full Disk Access is
  always yours to give.

## Without Claude

```sh
git clone https://github.com/dimabalony/disk-tool ~/.local/share/disk-tool
~/.local/share/disk-tool/install.sh
T=~/.local/share/disk-tool/bin/disk-tool
$T explain          # how it works
$T scan             # what is on the disk, and what changed
$T policy init      # write the safe default rules (policy show / policy set to change them)
$T clean            # dry run: what the rules would remove
$T clean --apply    # remove exactly that list
$T clean --log      # what the last 10 cleans removed or left alone
$T watch            # for a schedule: scan, log what changed, alert when space runs low
$T schedule on      # the plan for a daily watch (--clean daily adds a clean); --yes installs
$T schedule check   # did the last scheduled run see everything?
$T why              # where the space went in seven days (--since 30d for a month)
$T history ~/app/build   # one thing, or one kind such as gradle-build, over time
$T suggest          # which caches and project folders are worth a rule
$T watch --log      # what changed on the disk, and when
$T undecided        # what nothing decided yet, biggest first (--since 30d: only new)
$T policy set ~/Movies/old keep   # decide one item; it leaves the undecided list
```

Requirements: macOS and `python3` 3.9 or newer (it comes with the Xcode Command Line Tools).

## Uninstall

```sh
~/.local/share/disk-tool/install.sh --uninstall
```

It removes the Claude skill link, your policy, the saved scans, both logs, the record and the tool itself. If the
tool runs on a schedule, first run `~/.local/share/disk-tool/bin/disk-tool schedule off
--yes`; the uninstaller stops and says so while its crontab lines, the app or its launchd
agents are there, or when it cannot read your crontab.

## Adding to the catalog

The catalog is a plain table at the top of `bin/disk-tool`: a path, its kind, one line
saying what it is, and whether it comes back by itself. Add a row, add a test in `tests/`,
and run `python3 -m unittest discover -s tests`.

## License

MIT
