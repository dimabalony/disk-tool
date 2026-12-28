# What it finds and what it cleans

[Back to the first page](../README.md). Below, `disk-tool` is `~/.local/share/disk-tool/bin/disk-tool`.

- [The six kinds](#the-six-kinds)
- [Outside your home folder](#outside-your-home-folder)
- [Rules](#rules)
- [A clean](#a-clean)
- [What *unused for N days* means](#what-unused-for-n-days-means)
- [Git](#git)
- [Your own pick](#your-own-pick)
- [Docker](#docker)
- [Scratch folders of Orca chats](#scratch-folders-of-orca-chats)
- [The Trash](#the-trash)
- [Adding to the catalog](#adding-to-the-catalog)

## The six kinds

A scan adds up the size of every folder in your home folder (sizes and dates only)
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

## Outside your home folder

Outside your home folder it measures /Applications, /Library, /Users/Shared, /private/var,
/opt, /usr/local and /System/Library/AssetsV2 (simulator systems, voices and updates).
It names other accounts without looking inside them and counts local snapshots.
The same list tells `scan` when a macOS update is waiting for a restart.
In `scan --json`, `outside.macos_update_waiting` is true or false, or null
when the list was unavailable. Older scans without this field leave it unknown too.
Nothing outside your home folder is ever offered for cleaning. If macOS blocks access,
you can give your terminal app Full Disk Access in System Settings › Privacy & Security.

## Rules

One small file, `~/.config/disk-tool/policy.json`, says per kind, per item
or per path: *keep*, *ask*, or *clean when unused for N days*. The defaults clean only caches that
rebuild themselves, after 30 days unused. Your agent writes it only after you agree.

## A clean

First a dry run: the exact list and how much it frees. Only after your yes to
that list does it remove them, moving them to the Trash where it can. The estimate
separates space freed now from space freed when the Trash is emptied. Shared space
returns only when the last copy goes. For partly rewritten copies with an unknown
count, “at least” includes only their own blocks. The clean log also shows measured
free space.

The list ends with the command for it, `clean --apply --plan <id>`. The id belongs to that list:
when another `clean` listed something else in between, in another window or for another agent,
the command removes nothing, says so and exits with 2. Without `--plan`, `clean --apply` takes the
newest list there is.

`--apply` asks everything again for each thing right before it moves it: its size and dates,
that it is the very folder the dry run listed, the git checks, the running programs (that
look is at most five seconds old), your policy.

## What *unused for N days* means

For caches, developer files and project folders the days count from the later of two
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

### What a running program uses

**What a running program uses stays**: it works in the folder, or has a file in it open. For
build output and dependencies that is the whole project, so a development server that has run
for days keeps its `node_modules`, and so does a terminal that is open in the project. If
the tool cannot see all files that programs use, only caches it knows by their place
still go; the rest stays, and it says so.

### Caches cleaned part by part

Some caches are cleaned part by part: Xcode DerivedData (per project), `~/.konan`
(per Kotlin/Native version and dependency), JetBrains caches (per IDE version),
Swift Package Manager (per package) and Gradle versions. Each part goes when nothing
in it changed or was read for N days; the rest stays. A Kotlin/Native version that a project's
`gradle/libs.versions.toml` names is kept, and so is every version while a catalog
cannot be read.

### Build output and dependencies

Build output and dependencies (`node_modules`, `.venv`, `build` and the like) go
only when their project is idle too: no commit and no change to the project's own
files for N days. A `git status` is not use. A file or folder that came or went is,
so what one clean leaves of a project waits N days again after it moved the rest.
The dry run takes the last use of a project from the last scan. `--apply` looks at the
project again and leaves the output if it was used since, or if it cannot tell, so it may
keep more than the dry run listed.

### Marked caches

Some programs mark their cache with a file `CACHEDIR.TAG` (the
[cache directory tagging](https://bford.info/cachedir/) rule). The tool finds such folders in your
projects and in hidden folders of your home folder and shows them as `marked-cache`.
They are *ask* until you set a rule for `marked-cache` or for one of them by its path; a rule
for all of `cache` does not reach them. The mark never counts in Documents, Desktop,
Downloads, Movies, Music, Pictures, Public or a cloud folder, in git's own files, in or around
an app or a git repository, or in a private folder. A marked folder that holds something with
a rule of its own (a known cache, the output of a project, a path in your policy) stays whole,
whatever that rule says.

## Git

### Worktrees

A git worktree made with `git worktree add` is *ask* until you name it
(`policy set git-worktree clean`, 60 days unless you give `--older-than-days`).
Then it is offered only when it is not locked, nothing in it is uncommitted, staged
or untracked, it holds no ignored files beyond build output and marked caches (a `.env`, a key
file or another git project keeps it, inside those too), no file is marked assume-unchanged or
skip-worktree, its branch has a remote-tracking upstream with every commit (as far
as this Mac knows: git does not ask the server), no other commit was made in it and left
there, and no commit or file changed for N days. Its repository must be inside your home
folder. `--apply` checks all of this again right before it runs `git worktree
remove`, which removes it instead of moving it to the Trash; the branch stays.

### Git work inside a folder

**Git work inside a folder keeps the whole folder**, whichever rule would clean it: a cache, a
part of one, an app's data, a chat folder, or one you name. There are
[two exceptions](privacy.md#what-it-never-does). The tool asks this for the dry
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
  key file inside them does. Not a `cacert.pem` or `roots.pem` as an installed Python package
  brought it, public certificates: the package's own list (`RECORD` in `site-packages`) names the
  file with the SHA-256 it has now. One that somebody put there or changed counts, and so does one
  in `node_modules`, which has no such list. A git project in an ignored folder is asked these
  questions itself;
- a worktree outside the folder that needs it, or its own files outside the folder;
- a submodule with any of this, also one that is switched off (`git submodule deinit`), or
  with files in its folder while it is not checked out.

A bare repository (one without files) with a commit keeps the folder too; in a cache it may go
when it has a remote, no stash, and no branch of its own if it follows that remote. A copy made
with `git clone --bare` or `--mirror` does not follow it unless somebody changed its settings, so
a commit that is only there goes with the folder. In a cache, commits count as downloaded when
the whole `git reflog` of their project (no entry expired, no worktrees) tells only of a clone,
checkouts, resets and fast-forwards; so does a commit made
with git's inner commands (`commit-tree`, then `reset`), fetched from a folder that is gone
since, or whose log somebody rewrote (`git reflog expire --rewrite`). When git cannot read a
project, for example because another account owns it, the folder stays. What the tool cannot
see is a project elsewhere that borrows objects from one in the folder (`git clone --shared`).

## Your own pick

`clean --path <item>` is your own pick: it skips the *unused for N days* wait and
works on an *ask* item, so a worktree needs no `git-worktree` rule then. A *keep*
rule still holds, and so do every git check above.

## Docker

### Volumes

Docker volumes are off until you turn them on with `policy set docker-volumes clean`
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
`--force`. It runs the `docker` command and only over a socket on this Mac (Docker Desktop,
Colima, ...). If your Docker is on another computer, or docker is missing, not running or does
not answer within a time limit, only this step is skipped and the rest of the clean goes on. The
space is freed inside Docker's disk image; your Mac gets it back only when Docker
shrinks the image, which may take a while.

### Test containers

A test run that stops early can leave a database container behind. Even stopped,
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

## Scratch folders of Orca chats

**Scratch folders of Orca chats** are off until `policy set orca-chat-scratch clean`
(7 days unless you give `--older-than-days`). Orca, an app that runs coding agents,
keeps one folder per chat in `~/Library/Application Support/orca/chat-scratch` and
removes it only with the chat. Each goes to the Trash on its own when nothing in it
changed for the days. It stays while a running program uses it (works in it, or has a
file in it open), and while there is git work in it, as in every other folder (above).
One thing is different here: repositories below a `pytest-of-*` folder are left over from
test runs and do not count, whatever is in them. If the tool cannot see which files
programs use, it leaves all chat folders. One that cannot be moved to the Trash stays
too.

## The Trash

**What the tool moved to the Trash** takes up space until you empty it or a clean
**deletes it for good**. With `policy set moved-to-trash clean` it is due 7 calendar
days after the move (`--older-than-days` changes that). The dry run lists these apart, under
"Would delete for good from the Trash". See [the second step](#the-second-step-deletes-for-good).

### The second step deletes for good

With `moved-to-trash` on, a clean moves a thing to the Trash and the first clean on or
after the due date deletes it. A thing moved on Sunday afternoon can go the next Sunday
morning, by the local calendar. If you travel to another time zone, the due date can
shift by a day. Until then you can take it back out. Run the clean by hand or use
`schedule on --clean daily`.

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
- anything a running program uses or that shows a write since the clean that moved it
  started. A write that puts the old date back can go unseen, as can a program swapping
  the thing with another and back in one step (`renamex_np`). A mark macOS puts on a
  thing in the Trash does not count as a write;
- a link, a private folder, anything with another disk in it or that macOS kept closed (a
  scheduled run may need Full Disk Access to look into the Trash);
- anything without a time of entry into the Trash on disk or a record of the move in the
  clean log. Versions before 0.2.0 did not record enough to prove a move;
- everything, while the clean log is damaged or cannot be read. The next `clean --apply`
  with the rule on removes the damaged lines, and what only they named stays.

A rule for one thing there comes first unless its exact original path has a `keep` rule.
You can set its own days with `policy set ~/.Trash/name clean --older-than-days 90`
or choose `keep`. What the tool moved there is still checked in the same way.

The older `trash` item is another rule: it covers everything in the Trash, by file age.

## Adding to the catalog

The catalog is a plain table at the top of `bin/disk-tool`: a path, its kind, one line
saying what it is, and whether it comes back by itself. Add a row, add a test in `tests/`,
and run `python3 -m unittest discover -s tests`.
