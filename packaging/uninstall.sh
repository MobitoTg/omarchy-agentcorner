#!/bin/bash
# Stops Agent Corner's service and removes the plugin. Your conversation and settings stay unless --purge.
# Usage: ./uninstall.sh [--purge]
set -euo pipefail

ID=mbito.agentcorner
PLUGINS="$HOME/.config/omarchy/plugins"
purge=0 for_update=0
for a in "$@"; do
  case $a in
    --purge) purge=1 ;;
    --for-update) for_update=1 ;;   # used by install.sh --update: keep quiet about data
    -h|--help) sed -n 2,3p "$0" | sed 's/^# \?//'; exit 0 ;;
    *) echo "Unknown option: $a" >&2; exit 2 ;;
  esac
done
die() { echo "Not changed: $*" >&2; exit 1; }
[[ $EUID -ne 0 ]] || die "run this as your normal user, not root"
command -v omarchy >/dev/null || die "the 'omarchy' command was not found"

target="$PLUGINS/$ID"
config="${XDG_CONFIG_HOME:-$HOME/.config}/agentcorner"
state="${XDG_STATE_HOME:-$HOME/.local/state}/agentcorner"
did=()

if [[ -e $target || -L $target ]]; then
  [[ -f $target/manifest.json && $(jq -r '.id // empty' "$target/manifest.json" 2>/dev/null) == "$ID" ]] ||
    die "$target is not Agent Corner, so it was left alone"
fi

if command -v systemctl >/dev/null && systemctl --user is-active --quiet agentcorner.service 2>/dev/null; then
  systemctl --user stop agentcorner.service
  did+=("stopped the service agentcorner.service")
fi

if [[ -e $target || -L $target ]]; then
  omarchy plugin remove "$ID" --yes
  [[ ! -e $target && ! -L $target ]] || die "Omarchy did not remove $target"
  did+=("removed the plugin folder $target (and its place in the bar)")
else
  did+=("the plugin was not installed")
fi

if (( purge )); then
  for d in "$config" "$state"; do
    if [[ -d $d && ! -L $d ]]; then rm -rf -- "$d"; did+=("deleted $d"); fi
  done
fi

echo "Changed:"; printf '  - %s\n' "${did[@]}"
if (( ! purge && ! for_update )); then
  echo "Kept (delete them yourself, or run: $0 --purge):"
  echo "  - settings and added agents: $config"
  echo "  - $state, which holds:"
  echo "      the conversation and older ones, and the agent's state"
  echo "      copies of files you opened, and of files waiting for a device or computer that was not reachable"
fi
