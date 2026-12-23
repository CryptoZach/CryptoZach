#!/usr/bin/env bash
# scripts/test_site_hooks.sh: arms for the site hooks and their installer.
#
# Every arm works in throwaway repositories with a throwaway HOME, so nothing outside them changes.
#   I1  install-site-hooks.sh returns although serve-site.sh leaves a process holding its output
#       (it waited forever on Linux, 2026-09-28).
#   I2  serve-site.sh --install writes nothing where there is no launchd, and says so.
#   P1  pre-push warns when an installed hook differs from its committed source.
#   P2  pre-push says nothing about the hooks when they match.
#   P3  pre-push reports a behind count git cannot compute as UNMEASURED.
#   S1  the stale-main hook reports a behind count git cannot compute as UNMEASURED.
#   S2  the stale-main hook reports a failed fetch as UNMEASURED, not as up to date.
#   S3  the stale-main hook still names the count when main is behind.
#   S4  the stale-main hook stays silent when main is up to date.
#
# Run: bash scripts/test_site_hooks.sh    (SITE_HOOKS_UNDER_TEST=<dir> tests another copy of scripts/)
set -uo pipefail
SRC="${SITE_HOOKS_UNDER_TEST:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
TMP="$(mktemp -d)" || exit 2
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home" GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
export GIT_CEILING_DIRECTORIES="$TMP"   # a fixture that failed to appear must never resolve to a real repository
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE CLAUDE_PROJECT_DIR ALLOW_FORCE_PUSH_ORIGIN CZ_SITE_REPO
mkdir -p "$HOME"
failed=0
ok() { echo "PASS $1"; }
no() { echo "FAIL $1: $2"; failed=$((failed+1)); }

# repo <name>: $TMP/<name>/c, a clone of a one-commit origin whose path reads like the site's.
repo() {
  local d="$TMP/$1"; mkdir -p "$d/CryptoZach"
  git init -q --bare -b main "$d/CryptoZach/CryptoZach.git" && git clone -q "$d/CryptoZach/CryptoZach.git" "$d/c" 2>/dev/null || { echo "fixture $1 failed" >&2; exit 2; }
  git -C "$d/c" checkout -q -B main; mkdir -p "$d/c/scripts/hooks"
  cp "$SRC/install-site-hooks.sh" "$SRC/serve-site.sh" "$d/c/scripts/"
  cp "$SRC/hooks/pre-push" "$SRC/hooks/pre-commit" "$SRC/hooks/cz-fetch-warn-stale-main.sh" "$d/c/scripts/hooks/"
  git -C "$d/c" add scripts; git -C "$d/c" commit -qm base
  git -C "$d/c" push -q origin main 2>/dev/null; git -C "$d/c" fetch -q origin
}
prepush() { ( cd "$1" && SKIP_SITE_NUMBER_PREPUSH=1 sh scripts/hooks/pre-push origin url </dev/null 2>&1 ); }
stale() { CLAUDE_PROJECT_DIR="$1" bash "$1/scripts/hooks/cz-fetch-warn-stale-main.sh"; }

repo i; r="$TMP/i/c"
printf '#!/usr/bin/env bash\necho "preview line"\nsleep 25 &\necho $! > "%s/held.pid"\n' "$TMP" > "$r/scripts/serve-site.sh"
( cd "$r" && timeout 15 bash scripts/install-site-hooks.sh > "$TMP/i1.out" 2>&1 ); rc=$?
kill "$(cat "$TMP/held.pid" 2>/dev/null)" 2>/dev/null
if [ "$rc" -eq 0 ] && grep -q "preview line" "$TMP/i1.out" && cmp -s "$r/scripts/hooks/pre-push" "$r/.git/hooks/pre-push"
then ok I1; else no I1 "exit $rc"; fi

if command -v launchctl >/dev/null 2>&1; then echo "SKIP I2: this machine has launchd"; else
  out="$(CZ_SITE_REPO="$r" timeout 20 bash "$SRC/serve-site.sh" --install 2>&1)"; rc=$?
  if [ "$rc" -eq 0 ] && [ ! -e "$HOME/Library" ] && printf '%s' "$out" | grep -q "no launchd"; then ok I2; else no I2 "exit $rc, $out"; fi
fi

repo p; r="$TMP/p/c"; mkdir -p "$r/.git/hooks"
cp "$r/scripts/hooks/pre-commit" "$r/.git/hooks/"; printf '#!/bin/sh\nexit 0\n' > "$r/.git/hooks/pre-push"
out="$(prepush "$r")"; rc=$?
if [ "$rc" -eq 0 ] && printf '%s' "$out" | grep -q "DRIFT: .*pre-push"; then ok P1; else no P1 "exit $rc, $out"; fi
cp "$r/scripts/hooks/pre-push" "$r/.git/hooks/"
out="$(prepush "$r")"; rc=$?
if [ "$rc" -eq 0 ] && [ -z "$out" ]; then ok P2; else no P2 "exit $rc, $out"; fi
git -C "$r" remote set-url origin "$TMP/gone/CryptoZach/CryptoZach.git"; git -C "$r" update-ref -d refs/remotes/origin/main
out="$(prepush "$r")"
if printf '%s' "$out" | grep -q UNMEASURED; then ok P3; else no P3 "$out"; fi
out="$(stale "$r")"
if printf '%s' "$out" | grep -q UNMEASURED; then ok S1; else no S1 "$out"; fi

repo s; r="$TMP/s/c"
out="$(stale "$r")"
if [ -z "$out" ]; then ok S4; else no S4 "$out"; fi
git clone -q "$TMP/s/CryptoZach/CryptoZach.git" "$TMP/s/sibling" || exit 2
git -C "$TMP/s/sibling" commit -q --allow-empty -m newer; git -C "$TMP/s/sibling" push -q origin main 2>/dev/null
out="$(stale "$r")"
if printf '%s' "$out" | grep -q "1 commit(s) BEHIND"; then ok S3; else no S3 "$out"; fi
git -C "$r" merge -q --ff-only origin/main; git -C "$r" remote set-url origin "$TMP/gone/CryptoZach/CryptoZach.git"
out="$(stale "$r")"
if printf '%s' "$out" | grep -q UNMEASURED; then ok S2; else no S2 "$out"; fi

if [ "$failed" -eq 0 ]; then echo "all arms passed"; else echo "$failed arm(s) FAILED"; exit 1; fi
