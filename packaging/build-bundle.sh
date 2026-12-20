#!/bin/bash
# Builds dist/agentcorner-<version>.tar.gz from committed files only, then checks its contents
# against an allow-list. Same commit, same bytes. Usage: packaging/build-bundle.sh
set -euo pipefail
cd "$(dirname "$0")/.."
git diff --quiet HEAD -- . || echo "note: uncommitted changes are NOT in the bundle" >&2
ver=$(git show HEAD:manifest.json | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
name=agentcorner-$ver
mkdir -p dist
stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/$name/plugin"
git archive HEAD | tar -x -C "$stage/$name/plugin"
# not shipped: tests, preview files and README pictures, the demo driver, packaging itself
rm -rf "$stage/$name/plugin"/{tests,packaging,dist,.gitignore,docs/testing.md,helper/drivers/fake,assets,preview.png}
for f in install.sh uninstall.sh FIRST-TEST.md; do git show "HEAD:packaging/$f" > "$stage/$name/$f"; done
cp "$stage/$name/plugin/README.md" "$stage/$name/README.md"
chmod 755 "$stage/$name"/{install,uninstall}.sh
ts=$(git log -1 --format=%ct)
out="dist/$name.tar.gz"
tar --sort=name --mtime="@$ts" --owner=0 --group=0 --numeric-owner -C "$stage" -cf - "$name" | gzip -9n > "$out"

# allow-list: anything else fails the build
bad=$(tar -tzf "$out" | sed "s|^$name/||" | grep -v '^$' | grep -Ev '^(plugin|plugin/(cards|docs|helper|helper/drivers|helper/lib|i18n|sections)|install\.sh|uninstall\.sh|README\.md|FIRST-TEST\.md|plugin/(manifest\.json|LICENSE|[A-Z][A-Za-z]*\.qml|README\.md|(cards|sections)/[A-Za-z]+\.qml|i18n/[a-z-]+\.json|docs/[a-z-]+(\.md)?|helper/agentcorner|helper/lib/[a-z]+\.py|helper/drivers/([a-z-]+(\.json|\.ts)?)))/?$' || true)
if tar -tzf "$out" | grep -E '(^|/)(tests|fake|preview[^/]*|__pycache__|\.git[^/]*)(/|$)|\.pyc$'; then bad="$bad forbidden"; fi
if [[ -n $bad ]]; then echo "Unexpected files in the bundle:" >&2; echo "$bad" >&2; rm -f "$out"; exit 1; fi
(cd dist && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256")
echo "$out  $(stat -c %s "$out") bytes"; cat "dist/$name.tar.gz.sha256"
