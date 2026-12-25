# Changes

## 0.2.0

The first version with a number to go by. What it can do now:

- Show what fills your Mac's disk in plain words: caches, leftovers, developer files, app data,
  your own files, and what it does not know.
- Clean what rebuilds itself and was not used for some days: first a list, then only with your yes,
  and into the Trash where it can.
- Leave alone what a running program uses and every folder with git work that is not saved
  elsewhere. There are two exceptions, left-over test repositories in the scratch folder of an
  Orca chat and repositories in a cache folder that look like plain downloads:
  [docs/privacy.md](docs/privacy.md) says exactly which.
- Watch the disk every day if you switch that on, and warn you before it is full.
- Say why the disk is full again, how one thing grew over time, and which rule would be worth it.
- Keep folders private: only their size shows, never what is in them.
- Work with Claude Code and with Codex, or without an agent.
- Tell us about a fault: `disk-tool report` prints a text without a single name from your disk.
