#!/bin/sh
# Sets the tool up from its checkout in ~/.local/share/<name>, or removes it again.
#   install:    ~/.local/share/disk-tool/install.sh
#   uninstall:  ~/.local/share/disk-tool/install.sh --uninstall
# Safe to run again. Prints everything it does. Needs nothing but macOS and python3.
set -eu

NAME=disk-tool
DEST="$HOME/.local/share/$NAME"
TARGET="$DEST/skills/$NAME"
CLAUDE_LINK="$HOME/.claude/skills/$NAME"  # where Claude Code looks
AGENTS_LINK="$HOME/.agents/skills/$NAME"  # where Codex looks
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/$NAME"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/$NAME"

# a link this script made, also when the home folder had another path then
ours() {
  [ -L "$1" ] || return 1
  case "$(readlink "$1")" in
    "$TARGET" | */.local/share/"$NAME"/skills/"$NAME") return 0 ;;
  esac
  return 1
}

HERE=$(cd "$(dirname "$0")" && pwd -P)
DEST_REAL=$(cd "$DEST" 2>/dev/null && pwd -P || echo "$DEST")

if [ "$HERE" != "$DEST_REAL" ]; then
  echo "This copy is in $HERE, but it must live in $DEST."
  echo "Clone it there first:  git clone <repository link> $DEST"
  echo "then run:              $DEST/install.sh${1:+ $1}"
  exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
  # Looks at files and the crontab only. The agents would go on starting a tool that is
  # gone. An app with that name counts only when its bundle id is this tool's; any other
  # one is left alone.
  BUNDLE_ID="io.github.dimabalony.$NAME"
  APP="$HOME/Applications/Disk Tool.app"
  if [ -L "$APP" ] ||
     [ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' \
          "$APP/Contents/Info.plist" 2>/dev/null)" != "$BUNDLE_ID" ]; then
    if [ -e "$APP" ] || [ -L "$APP" ]; then
      echo "left $APP alone: $NAME did not make it"
    fi
    APP=
  fi
  for item in "$APP" "$HOME/Library/LaunchAgents/$BUNDLE_ID.watch.plist" \
              "$HOME/Library/LaunchAgents/$BUNDLE_ID.clean.plist"; do
    if [ -n "$item" ] && { [ -e "$item" ] || [ -L "$item" ]; }; then
      echo "$item is still there, so $NAME runs on a schedule. Turn that off first:" >&2
      echo "  $DEST/bin/$NAME schedule off --yes" >&2
      echo "Nothing removed." >&2
      exit 1
    fi
  done
  # cron, the default: a line of this tool's (its tag, or one added by hand) would go on
  # starting a tool that is gone. The crontab is only read.
  CRONTAB="${DISK_TOOL_CRONTAB:-/usr/bin/crontab}"
  if TABLE=$("$CRONTAB" -l 2>&1); then
    # tagged, or the tool itself as the command after the five time fields (as the tool's
    # own _HAND_LINE): words inside another command's arguments do not count
    S='[[:space:]]' W='[^[:space:]]'
    if printf '%s\n' "$TABLE" | grep -v "^$S*#" | grep -Eq \
       -e "# $NAME schedule$S*\$" \
       -e "^$S*($W+$S+){5}($W*/)?bin/$NAME$S+(watch|scan|clean)([^[:alnum:]_]|\$)"; then
      echo "Your crontab still runs $NAME, so it runs on a schedule. Turn that off first:" >&2
      echo "  $DEST/bin/$NAME schedule off --yes" >&2
      echo "Nothing removed." >&2
      exit 1
    fi
  else
    case "$TABLE" in
      *"no crontab"*) ;;
      *) echo "Could not read your crontab ($TABLE), so it is not known whether $NAME" >&2
         echo "runs on a schedule. If it does, turn that off first:" >&2
         echo "  $DEST/bin/$NAME schedule off --yes" >&2
         echo "Nothing removed." >&2
         exit 1 ;;
    esac
  fi
  # the checkout goes with all that is in it: work of the person's own must be somewhere else
  if [ -e "$DEST/.git" ]; then
    asked() { GIT_OPTIONAL_LOCKS=0 git -C "$DEST" --git-dir=.git --work-tree=. "$@"; }
    if CHANGES=$(asked status --porcelain --untracked-files=normal) &&
       COMMITS=$(asked log --no-color --no-show-signature --format='%h %s' \
                 --exclude=refs/stash --all --not --remotes) &&
       STASHES=$(asked stash list --no-color --no-show-signature); then
      if [ -n "$CHANGES$COMMITS$STASHES" ]; then
        echo "$DEST holds work that would be lost:" >&2
        show() { [ -z "$2" ] || printf '%s\n' "$1" "$2" | sed '2,$s/^/  /' >&2; }
        show "changed files:" "$CHANGES"
        show "commits on no remote:" "$COMMITS"
        show "stashes:" "$STASHES"
        echo "Save it somewhere else or undo it, then run this again." >&2
        echo "Nothing removed." >&2
        exit 1
      fi
    else
      echo "git could not read $DEST, so it is not known whether it holds work of yours." >&2
      echo "Nothing removed." >&2
      exit 1
    fi
  fi
  for link in "$CLAUDE_LINK" "$AGENTS_LINK"; do
    if ours "$link"; then
      if rm "$link"; then
        echo "removed the skill link $link"
        above=$(dirname "$link")
        # only when they are empty
        rmdir "$above" 2>/dev/null && rmdir "$(dirname "$above")" 2>/dev/null || :
      else
        echo "Could not remove $link, so the tool, its rules and its scans stay." >&2
        echo "Make its folder writable for you (or remove the link yourself), then run this again." >&2
        exit 1
      fi
    elif [ -e "$link" ] || [ -L "$link" ]; then
      echo "left $link alone: it is not a link this script made"
    fi
  done
  for dir in "$CONFIG" "$STATE"; do
    if [ -d "$dir" ]; then
      if [ "$dir" = "$STATE" ] && [ -f "$dir/cleans.jsonl" ]; then
        echo "removing the clean log $dir/cleans.jsonl"
      fi
      rm -rf "$dir"
      echo "removed $dir"
    fi
  done
  rm -rf "$DEST"
  echo "removed $DEST"
  echo "Done. Anything clean moved to the Trash is still in the Trash."
  exit 0
fi

if [ -n "${1:-}" ]; then
  echo "usage: $0 [--uninstall]" >&2
  exit 2
fi

[ "$(uname -s)" = Darwin ] || echo "note: made for macOS; on $(uname -s) the catalog fits less well"

if ! command -v python3 >/dev/null 2>&1 ||
   ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  echo "needs python3 3.9 or newer. It comes with Apple's Command Line Tools: if a window" >&2
  echo "asks to install them, click Install, wait until it is done and run this again." >&2
  echo "No window? Run: xcode-select --install" >&2
  exit 1
fi

chmod +x "$DEST/bin/$NAME"
"$DEST/bin/$NAME" --version >/dev/null
echo "checked $DEST/bin/$NAME runs ($(python3 --version 2>&1))"

problem=0
for link in "$CLAUDE_LINK" "$AGENTS_LINK"; do
  if [ -L "$link" ] && [ "$(readlink "$link")" = "$TARGET" ]; then
    echo "skill already linked: $link"
  elif ours "$link"; then
    if ln -sfn "$TARGET" "$link"; then
      echo "relinked the skill: $link -> $TARGET"
    else
      echo "could not link $link" >&2
      problem=1
    fi
  elif [ -e "$link" ] || [ -L "$link" ]; then
    echo "$link is not a link this script made; left it alone." >&2
    echo "Move it away and run this again to have the skill there." >&2
    problem=1
  elif mkdir -p "$(dirname "$link")" && ln -s "$TARGET" "$link"; then
    echo "linked the skill: $link -> $TARGET"
  else
    echo "could not link $link" >&2
    problem=1
  fi
done

echo
echo "Installed. Nothing runs in the background. Next: ask your agent \"what's on my disk?\""
echo "(a new session of Claude Code or Codex picks up the skill; or run $DEST/bin/$NAME explain)"
if [ "$problem" != 0 ]; then
  echo "One place for the skill is missing: see above." >&2
fi
exit "$problem"
