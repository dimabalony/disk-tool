# disk-tool

See what fills your Mac's disk, in plain words, and clean what rebuilds itself, only with your yes.

One answer to *"what changed on my disk?"*, from a made-up Mac:

```text
Disk change log: the last 1 of 2 runs, newest first.

2026-12-25 13:14  free 6.9 GB -> 4.5 GB (-2.4 GB)  ALERT: free space 4.5 GB is below 40.0 GB
    grew      +1.2 GB  ~/Library/Developer/Xcode/DerivedData  (cache, now 1.5 GB)
    new     +830.0 MB  ~/Library/Developer/CoreSimulator/Devices/1A  (temp, now 830.0 MB)
    gone    -370.0 MB  ~/.Trash/old.dmg  (temp, now 0 B)
    new     +340.0 MB  ~/code/shop/node_modules  (dev, now 340.0 MB)
    grew    +330.0 MB  ~/Library/Caches/com.spotify.client  (cache, now 520.0 MB)
```

It knows which of these are caches, build files and leftovers, which of them come back by
themselves, and which are yours. Your agent tells you that in a few sentences.

## Set it up

Paste this into Claude Code or Codex:

```text
Set up https://github.com/dimabalony/disk-tool for me and walk me through my disk.
```

Your agent installs it, explains in a few lines how it works, scans for a few minutes, and
tells you how much space you have, what takes it, and what you could remove now.

Without an agent, in Terminal:

```sh
git clone https://github.com/dimabalony/disk-tool ~/.local/share/disk-tool
~/.local/share/disk-tool/install.sh
```

It needs macOS and `python3` 3.9 or newer, nothing else. Both `git` and `python3` come with Apple's Command
Line Tools: if your Mac opens a window that offers to install them, click Install, wait until it
is done, and start again.

## What it never does

- Remove anything without your yes to that exact list, or to the plan if you schedule cleaning.
- Remove your own files (documents, pictures, downloads) or anything it does not recognise.
- Use the network. It sends nothing anywhere.
- Read what is in your files: it looks at sizes and dates. The few files it does read are named
  in [SECURITY.md](SECURITY.md).
- Run by itself, unless you switch that on.

The whole list, and folders whose contents must not show up anywhere: [privacy](docs/privacy.md).

## What to ask

| You say | The command behind it |
|---|---|
| "What's on my disk?" | `disk-tool scan`; later it leads with what changed since last time |
| "Why is my disk full again?" | `disk-tool why` |
| "Free up some space." | `disk-tool clean`, which only lists; the command it prints (`clean --apply --plan <id>`) after your yes |
| "Tell me before my disk is full." | `disk-tool schedule on`, which only shows the plan; `--yes` after your yes |

`why` compares two days on which `watch` ran, so it needs a few days on a schedule first.

## What happens to a removed thing

It goes to the Trash. To take it back, open the Trash and drag it out; `disk-tool clean --log`
says where it was. Its space stays taken until you empty the Trash or a clean deletes it for good.
With `moved-to-trash` on, the first clean on or after the due date does that for what the tool
put there. By default, a thing moved on Sunday can go the next Sunday, at any hour.

Gone at once, and marked so in the list or the result: git worktrees, Docker volumes and stopped
test containers (each only after you switched it on or named it), what already is in the Trash, and
a thing that macOS cannot move there. [How cleaning works](docs/cleaning.md) says what counts as
unused, and how git work is kept safe.

## Without an agent

The tool is `~/.local/share/disk-tool/bin/disk-tool`. `disk-tool <command> --help` lists the options.

| Command | What it does |
|---|---|
| `explain` | how it works, in plain words |
| `scan` | what is on the disk, and what changed since the last scan |
| `policy init` | write the safe default rules; `policy show` and `policy set` show and change them |
| `clean` | what the rules would remove, and the command that removes exactly that list (`clean --apply --plan <id>`) |
| `clean --log` | what the last 10 cleans removed or left alone |
| `suggest` | which caches and project folders are worth a rule |
| `undecided` | what nothing decided yet, biggest first (`--since 30d`: only what is new) |
| `policy set ~/Movies/old keep` | decide one item; it leaves the undecided list |
| `why` | where the space went in seven days (`--since 30d` for a month) |
| `history ~/app/build` | one thing, or one kind such as `gradle-build`, over time |
| `watch` | scan, note what changed, alert when space runs low; made for a schedule |
| `watch --log` | what changed on the disk, and when |
| `schedule on` | the plan for a daily watch; `--clean daily` adds a clean, `--yes` installs it |
| `schedule check` | did the last scheduled run see everything? |
| `private add ~/Work` | never show what is inside a folder, only its size |
| `report` | a text about a fault, without a name from your disk |

More: [cleaning](docs/cleaning.md), [schedule](docs/schedule.md),
[the record of what changed](docs/record.md), [privacy](docs/privacy.md).

## Update, remove, tell us

- **Update:** `git -C ~/.local/share/disk-tool pull --ff-only`, then
  `~/.local/share/disk-tool/install.sh` again. What is new: [CHANGELOG.md](CHANGELOG.md).
- **Remove:** `~/.local/share/disk-tool/install.sh --uninstall`. [What it removes](docs/privacy.md#uninstall).
- **Something went wrong?** Run `~/.local/share/disk-tool/bin/disk-tool report`, read the text, and paste it into a
  [fault report](https://github.com/dimabalony/disk-tool/issues/new?template=fault.yml).
  A security problem goes [the private way](SECURITY.md).

## License

MIT
