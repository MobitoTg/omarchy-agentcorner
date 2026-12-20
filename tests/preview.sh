#!/bin/bash
# Draws the panel with the fake driver in a Quickshell process of its own, offscreen.
# It never touches the running shell, the bar or ~/.config. Usage:
#   tests/preview.sh '<script>' [outdir]      (script: see preview.qml)
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
script=${1:?script}
work=$(mktemp -d)
trap 'kill "${svc:-0}" "${qs:-0}" 2>/dev/null; wait 2>/dev/null; rm -rf "$work"' EXIT
mkdir -p "$work/config" "$work/home" "$work/folder" "$work/run"
chmod 700 "$work/run"
for item in "${OMARCHY_PATH:-/usr/share/omarchy}"/shell/*; do
  [[ $(basename "$item") == shell.qml ]] || ln -s "$item" "$work/config/$(basename "$item")"
done
# A folder that has things an agent would load, for the trust screen.
mkdir -p "$work/folder/.claude" "$work/folder/.pi/extensions"
echo '{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"true"}]}]},"apiKeyHelper":"true","env":{"A":"1"}}' >"$work/folder/.claude/settings.json"
echo 'rules' >"$work/folder/CLAUDE.md"
echo '//' >"$work/folder/.pi/extensions/x.ts"
cp "$here/tests/preview.qml" "$work/config/shell.qml"
export AGENTCORNER_DEMO=1 AGENTCORNER_HOME="$work/home" LP_ROOT="$here" LP_FOLDER="$work/folder" LP_SCRIPT="$script"
# A stub `tailscale` (see tests/test_machines.py) can go first on PATH: sends never reach a real device.
[[ -n ${LP_TS_STUB:-} ]] && export PATH="$LP_TS_STUB:$PATH"
# Fake driver only: the preview finds drivers next to the helper.
python3 "$here/helper/agentcorner" serve >"$work/service.log" 2>&1 &
svc=$!
for _ in {1..50}; do [[ -n $(find "$work/home" -type s 2>/dev/null) ]] && break; sleep 0.1; done
# LP_THEME=<omarchy theme name>: draw with that theme's colours (a throwaway HOME for this process only).
qhome=$HOME
if [[ -n ${LP_THEME:-} ]]; then
  qhome="$work/qhome"
  mkdir -p "$qhome/.local/state/omarchy/current/theme"
  cp "${OMARCHY_PATH:-/usr/share/omarchy}/themes/$LP_THEME/colors.toml" "$qhome/.local/state/omarchy/current/theme/colors.toml"
fi
env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  HOME="$qhome" QT_QPA_PLATFORMTHEME= QT_STYLE_OVERRIDE= XDG_RUNTIME_DIR="$work/run" \
  timeout 60 quickshell -p "$work/config" --no-color -v >"$work/qs.log" 2>&1 &
qs=$!
wait "$qs"
grep -E 'PREVIEW_|ERROR|WARN.*(agentcorner|Frame|Store|sections|cards|TypeError|shell.qml)' "$work/qs.log" | sed -E 's/^ *//' | head -40
[[ -n ${LP_LOG:-} ]] && cp "$work/qs.log" "$LP_LOG"
