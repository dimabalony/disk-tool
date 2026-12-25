# Changes

## 0.2.0

The first version with a number to go by. What it can do now:

- Show what fills your Mac's disk in plain words: caches, leftovers, developer files, app data,
  your own files, and what it does not know.
- Clean what rebuilds itself and was not used for some days: first a list, then only with your yes,
  and into the Trash where it can.
- Leave alone what a running program uses and every folder with git work that is not saved
  elsewhere. In a cache, a repository counts as a download when git's own logs show that nobody
  worked in it, or when it holds no files, has a remote and no branch that git shows as not
  pushed. A copy made with `git clone --bare` or `--mirror` shows none unless somebody changed
  its settings, so a commit that is only there goes with it. A stash keeps a repository in both
  cases.
- Watch the disk every day if you switch that on, and warn you before it is full.
- Say why the disk is full again, how one thing grew over time, and which rule would be worth it.
- Keep folders private: only their size shows, never what is in them.
- Work with Claude Code and with Codex, or without an agent.
- Tell us about a fault: `disk-tool report` prints a text without a single name from your disk.
