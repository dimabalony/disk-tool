# On a schedule

[Back to the first page](../README.md). What an alert is and what a watch keeps: [the record](record.md).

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

## How much the scheduled runs may see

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
