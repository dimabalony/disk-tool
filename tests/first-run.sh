#!/bin/sh
# The first ten minutes of a new user, word for word as README.md says, on a Mac that has never
# seen the tool: install, scan, clean one made-up cache, look at the rest, remove the tool.
# It uses the REAL home folder, so it is only for a machine that is thrown away afterwards.
set -u

NAME=disk-tool
SOURCE=$(cd "$(dirname "$0")/.." && pwd -P)
DEST="$HOME/.local/share/$NAME"
CONFIG="$HOME/.config/$NAME"
STATE="$HOME/.local/state/$NAME"
CLAUDE_LINK="$HOME/.claude/skills/$NAME"
AGENTS_LINK="$HOME/.agents/skills/$NAME"
TOOL="$DEST/bin/$NAME"
CACHE="$HOME/Library/Caches/$NAME-first-run"
TRASHED="$HOME/.Trash/$NAME-first-run"

if [ "${CI:-}" != true ]; then
  echo "This installs $NAME in your real home folder, scans it and removes $NAME again." >&2
  echo "It is for a test machine only. Set CI=true if this is one." >&2
  exit 2
fi
for path in "$DEST" "$CONFIG" "$STATE" "$CLAUDE_LINK" "$AGENTS_LINK" "$CACHE" "$TRASHED"; do
  if [ -e "$path" ] || [ -L "$path" ]; then
    echo "$path is there already, so this is no first run. Nothing done." >&2
    exit 2
  fi
done
unset XDG_CONFIG_HOME XDG_STATE_HOME  # the page speaks of the usual places

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
OUT="$WORK/out"

fail() {  # fail <step> <why>: what the last command said, and the end
  echo "FAILED: $1 ($2)"
  echo "--- what it said:"
  cat "$OUT"
  exit 1
}

# step <name> <highest exit code that is an answer> <command...>
step() {
  name=$1 most=$2
  shift 2
  began=$(date +%s)
  "$@" >"$OUT" 2>&1
  code=$?
  [ "$code" -le "$most" ] || fail "$name" "exit code $code"
  if grep -q '^Traceback' "$OUT"; then fail "$name" "a traceback"; fi
  echo "ok: $name ($(($(date +%s) - began)) s)"
}

# says <name> <text>: the last step said this
says() {
  grep -qF -- "$2" "$OUT" || fail "$1" "it did not say: $2"
}

scheduled() {  # everything a schedule could change
  "${DISK_TOOL_CRONTAB:-crontab}" -l 2>&1
  ls -l "$HOME/Library/LaunchAgents" "$HOME/Applications" 2>&1
}

both_links() {
  for link in "$CLAUDE_LINK" "$AGENTS_LINK"; do
    [ -L "$link" ] && cmp "$link/SKILL.md" "$SOURCE/skills/$NAME/SKILL.md" || return 1
  done
}

scan_with() {  # scan_with <python>: the answer goes to a file, messages to the log
  "$1" "$TOOL" scan --json --time-limit 300 >"$WORK/scan.json"
}

whole_scan() {  # the answer is JSON and has measured something
  /usr/bin/python3 -I -c '
import json, sys
scan = json.load(open(sys.argv[1]))
print("complete:", scan["complete"], scan["incomplete_reason"] or "", scan["seconds"], "s")
sys.exit(scan["measured_bytes"] <= 0)' "$WORK/scan.json"
}

trashed() {
  [ ! -e "$CACHE" ] && [ -f "$TRASHED/blob" ]
}

nothing_left() {
  for path in "$DEST" "$CONFIG" "$STATE" "$CLAUDE_LINK" "$AGENTS_LINK"; do
    if [ -e "$path" ] || [ -L "$path" ]; then
      echo "still there: $path"
      return 1
    fi
  done
}

echo "macOS $(sw_vers -productVersion), $(uname -m)"
echo "Apple's $(/usr/bin/python3 --version), python3 here is $(python3 --version)"

# a cache nobody has touched for years
mkdir -p "$CACHE" && dd if=/dev/zero of="$CACHE/blob" bs=1048576 count=5 2>/dev/null &&
  touch -t 202001010000 "$CACHE/blob" "$CACHE" || exit 1

# CI has its commit on no branch, and a new user clones a branch
git clone -q "$SOURCE" "$WORK/source" && git -C "$WORK/source" checkout -q -B main || exit 1

step "clone" 0 git clone "$WORK/source" "$DEST"
step "the same commit" 0 test "$(git -C "$DEST" rev-parse HEAD)" = "$(git -C "$SOURCE" rev-parse HEAD)"
step "install.sh" 0 "$DEST/install.sh"
step "both links lead to the skill" 0 both_links
step "explain" 0 "$TOOL" explain
says "explain" "Last scan: never"
for python in /usr/bin/python3 python3; do
  step "scan with $("$python" --version)" 0 scan_with "$python"
  step "the scan is whole JSON" 0 whole_scan
  cat "$OUT"
done
step "policy init" 0 "$TOOL" policy init
step "clean (dry run)" 0 "$TOOL" clean
step "clean --path (dry run)" 0 "$TOOL" clean --path "$CACHE"
says "clean --path (dry run)" "$NAME-first-run"
plan=$(sed -n 's/^To remove exactly.* --plan //p' "$OUT")
step "clean --path --apply --plan" 0 "$TOOL" clean --path "$CACHE" --apply --plan "$plan"
step "the cache is in the Trash" 0 trashed
step "why" 1 "$TOOL" why
step "undecided" 0 "$TOOL" undecided
step "suggest" 0 "$TOOL" suggest
step "history" 1 "$TOOL" history cache
scheduled >"$WORK/before"
step "schedule on (the plan)" 0 "$TOOL" schedule on
says "schedule on (the plan)" "Nothing changed."
scheduled >"$WORK/after"
step "the plan changed nothing" 0 cmp "$WORK/before" "$WORK/after"
step "report" 0 "$TOOL" report
cat "$OUT"
step "install.sh --uninstall" 0 "$DEST/install.sh" --uninstall
step "nothing of ours is left" 0 nothing_left
step "the cache is still in the Trash" 0 trashed
echo "all steps passed"
