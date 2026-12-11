#!/usr/bin/env bash
# Push ledger builds to the dashboard host over SSH in two passes: every build
# folder first, then every LATEST, so the host never reads a LATEST naming a
# build that has not arrived. Pass 2 runs only when pass 1 succeeds.
# Hidden staging folders, the build lock, and anything outside {ISO3}/{build_id}/
# stay behind. Nothing on the destination is ever deleted.
#
# Usage: scripts/sync_ledgers.sh [--dry-run]
#   GIGAMETER_LEDGER_DIR  the local ledger root
#   GIGAMETER_SYNC_DEST   the host's ledger root as an rsync destination,
#                         e.g. user@host:/path/to/ledgers
set -euo pipefail

die() {
  echo "sync_ledgers.sh: $*" >&2
  exit 1
}

usage() {
  echo "usage: scripts/sync_ledgers.sh [--dry-run]" >&2
  exit 2
}

flags=(-a -v)
case "$#:${1:-}" in
  0:) ;;
  1:--dry-run) flags+=(--dry-run) ;;
  *) usage ;;
esac

missing=""
[[ -n "${GIGAMETER_LEDGER_DIR:-}" ]] || missing="$missing GIGAMETER_LEDGER_DIR"
[[ -n "${GIGAMETER_SYNC_DEST:-}" ]] || missing="$missing GIGAMETER_SYNC_DEST"
[[ -z "$missing" ]] || die "missing environment variable(s):$missing." \
  "Set GIGAMETER_LEDGER_DIR to the local ledger root and GIGAMETER_SYNC_DEST to the host's ledger root (user@host:/path/to/ledgers)."
[[ -d "$GIGAMETER_LEDGER_DIR" ]] || die "GIGAMETER_LEDGER_DIR=$GIGAMETER_LEDGER_DIR is not a folder."
command -v rsync >/dev/null 2>&1 || die "rsync not found"

src="${GIGAMETER_LEDGER_DIR%/}/"
dest="$GIGAMETER_SYNC_DEST"

echo "Pass 1 of 2: build folders from $src to $dest"
rsync "${flags[@]}" \
  --exclude '.*' \
  --include '/[A-Z][A-Z][A-Z]/' \
  --include '/[A-Z][A-Z][A-Z]/*/' \
  --include '/[A-Z][A-Z][A-Z]/*/**' \
  --exclude '*' \
  "$src" "$dest"

echo "Pass 2 of 2: LATEST pointers from $src to $dest"
rsync "${flags[@]}" --checksum \
  --exclude '.*' \
  --include '/[A-Z][A-Z][A-Z]/' \
  --include '/[A-Z][A-Z][A-Z]/LATEST' \
  --exclude '*' \
  "$src" "$dest"
