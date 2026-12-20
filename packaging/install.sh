#!/bin/bash
# Installs Agent Corner from this bundle with Omarchy's own plugin command. No network.
# Usage: ./install.sh [--no-enable] [--update]
set -euo pipefail

ID=mbito.agentcorner
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PLUGINS="$HOME/.config/omarchy/plugins"
enable=1 update=0

for a in "$@"; do
  case $a in
    --no-enable) enable=0 ;;
    --update) update=1 ;;
    -h|--help) sed -n 2,3p "$0" | sed 's/^# \?//'; exit 0 ;;
    *) echo "Unknown option: $a" >&2; exit 2 ;;
  esac
done

die() { echo "Not installed: $*" >&2; exit 1; }

# ---- requirements, all named in one go ----
missing=()
[[ $EUID -ne 0 ]] || die "run this as your normal user, not root"
MIN=4.6.1
if command -v omarchy >/dev/null; then
  # "4.6.1-1" on a release; a development checkout says "dev (...)" and is let through.
  have=$(omarchy version 2>/dev/null) || have=""
  if [[ $have =~ ^[0-9]+(\.[0-9]+)+ ]]; then
    have=${BASH_REMATCH[0]}
    [[ $(printf '%s\n' "$MIN" "$have" | sort -V | head -n 1) == "$MIN" ]] ||
      missing+=("Omarchy $MIN or later (this is $have; run 'omarchy update')")
  fi
else
  missing+=("Omarchy (the 'omarchy' command was not found)")
fi
command -v omarchy-shell >/dev/null || missing+=("the Omarchy shell (the 'omarchy-shell' command was not found)")
command -v git >/dev/null || missing+=("git (Omarchy's plugin command needs it)")
command -v jq >/dev/null || missing+=("jq (Omarchy's plugin command needs it)")
if command -v python3 >/dev/null; then
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || missing+=("Python 3.9 or newer")
else
  missing+=("Python 3 (the 'python3' command was not found)")
fi
command -v systemd-run >/dev/null || missing+=("systemd-run (the panel's service runs as a user unit)")
[[ -f $here/plugin/manifest.json ]] || missing+=("the plugin folder next to this script (is the bundle unpacked whole?)")
if (( ${#missing[@]} )); then
  echo "Not installed. Missing:" >&2
  printf '  - %s\n' "${missing[@]}" >&2
  exit 1
fi

ours() { [[ -f $1/manifest.json && -f $1/helper/agentcorner ]] && [[ $(jq -r '.id // empty' "$1/manifest.json" 2>/dev/null) == "$ID" ]]; }

# ---- the bar. Omarchy's plugin commands all talk to it, so it has to answer before anything is touched ----
WAIT=${AGENTCORNER_BAR_WAIT:-20}
answers() { timeout 5 omarchy-shell shell ping >/dev/null 2>&1; }
wait_for() {   # wait_for <seconds> <command...>
  local end=$((SECONDS + $1)); shift
  until "$@"; do (( SECONDS < end )) || return 1; sleep 0.3; done
}
restart_bar() {
  if command -v omarchy-restart-shell >/dev/null; then omarchy-restart-shell; else omarchy restart shell; fi
}
is_on() { omarchy plugin list --json 2>/dev/null | jq -e --arg id "$ID" 'any(.[]; .id == $id and .enabled)' >/dev/null 2>&1; }
place=()
turn_on() { omarchy plugin enable "$ID" "${place[@]}" 2>&1; }
try_turn_on() { said=$(turn_on) && is_on; }
BAR="$HOME/.config/omarchy/shell.json"
saved() { grep -qF "\"$ID\"" "$BAR" 2>/dev/null; }

if ! wait_for "$WAIT" answers; then
  (( update )) && restart_bar >/dev/null 2>&1 || true
  answers || die "Omarchy's bar is not answering. Nothing was changed. Run 'omarchy restart shell', then try again."
fi

target="$PLUGINS/$ID"
replacing=0
if [[ -e $target || -L $target ]]; then
  ours "$target" || die "$target exists and is not Agent Corner. Nothing was changed."
  (( update )) || die "Agent Corner is already installed. To replace it with this version, run: $0 --update"
  replacing=1
elif (( update )); then
  echo "Nothing to update; installing fresh."
fi

# Omarchy's plugin command installs from git, so give it a one-commit copy of the plugin folder.
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -a "$here/plugin/." "$stage/"
git -C "$stage" init -q
git -C "$stage" add -A
git -C "$stage" -c user.name=agentcorner-install -c user.email=install@localhost -c commit.gpgsign=false \
  commit -q -m "Agent Corner $(jq -r .version "$stage/manifest.json")"

if (( replacing )); then
  # Removing a plugin drops its icon from the bar, so remember where it was.
  read -r section index < <(jq -r --arg id "$ID" 'first((.bar.layout // {}) | to_entries[] | .key as $s | (.value | arrays) | to_entries[]
    | select((.value | if type == "object" then .id else . end) == $id) | "\($s) \(.key)")' "$BAR" 2>/dev/null) || true
  [[ -z ${index:-} ]] || place=(--section "$section" --index "$index")
  "$here/uninstall.sh" --for-update
fi

# The add can report a failure after the folder is in place (the bar was busy); turning it on below tells.
if ! omarchy plugin add "$stage" --yes && ! ours "$target"; then
  (( replacing )) && echo "The old version is already removed. Your settings and conversation are kept." >&2
  die "Omarchy could not add the plugin. Run '$0' to try again."
fi

restarted=0 stale=0
if (( enable )); then
  said=""
  on=1
  wait_for "$WAIT" try_turn_on || on=0
  if (( on && replacing )); then
    wait_for 5 saved || true        # the bar writes its settings a moment later
    if restart_bar; then
      restarted=1
      is_on || wait_for "$WAIT" try_turn_on || on=0
    else
      stale=1
    fi
  fi
  if (( ! on )); then
    [[ -z $said ]] || printf '%s\n' "$said" >&2
    echo "The plugin is installed, but the bar did not turn it on. Turn it on with: omarchy plugin enable $ID" >&2
    exit 1
  fi
fi

echo
echo "Changed:"
echo "  - added the plugin folder $target"
if (( enable )); then
  if (( ${#place[@]} )); then echo "  - turned the plugin on in the bar, where it was before"
  else echo "  - turned the plugin on in the bar (Omarchy chose the place; move it in the bar settings)"; fi
  (( ! restarted )) || echo "  - restarted the bar, so it shows this version"
else
  echo "  - nothing else (turn it on later with: omarchy plugin enable $ID)"
fi
echo "Not changed: no service is installed or started. It starts when the icon appears in the bar,"
echo "as the user unit agentcorner.service."
echo "Settings and the conversation are created on first use under ~/.config/agentcorner and ~/.local/state/agentcorner."
if (( stale )); then
  echo
  echo "One step left: the bar could not be restarted just now (it can't be while the screen is locked), so it"
  echo "may still show the old version. Once the screen is unlocked, run: omarchy restart shell"
fi
