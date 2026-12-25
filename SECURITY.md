# Security

Please report a security problem privately, not in a public issue:
open **Security > Report a vulnerability** on this repository
(GitHub private vulnerability reporting).

Useful to include: the command you ran, what happened, and the text of `disk-tool report`
(versions, counts and sizes, without a name from your disk).
Leave out folder names and file names you do not want to share; sizes and the
tool's own messages are usually enough.

What counts here: the tool removing or moving something a dry run did not
list, removing anything outside the home folder, reading file contents
other than those below, sending anything over the network, showing names from inside a folder
marked private, or a name from your disk in the text of `disk-tool report`.

What the tool reads from files: a project's `gradle/libs.versions.toml`, the
first 43 bytes of a file named `CACHEDIR.TAG`, a `.git` file (a pointer), the
`gitdir` file a worktree's repository keeps for it, git's own logs of a project in a
cache, a `cacert.pem` or `roots.pem` in an installed Python package and the package's
list (`RECORD`: did the package bring it?), its own files (with the commit of its own
checkout), and what `git` reads when `clean` or `suggest` checks a git project.
Everything else is sizes and dates.
