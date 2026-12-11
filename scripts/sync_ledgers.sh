#!/usr/bin/env bash
# Push ledger builds to the dashboard host over SSH in two passes: every build
# folder first, then every LATEST, so the host never reads a LATEST naming a
# build that has not arrived. Pass 2 runs only when pass 1 succeeds, and sends
# the LATEST files as read before pass 1, so a build finishing mid-sync cannot
# slip a LATEST past its folder. Only {ISO3}/{build_id}/ folders and LATEST
# files are sent; hidden staging folders, the build lock, and anything else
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

dry_run=""
case "$#:${1:-}" in
  0:) ;;
  1:--dry-run) dry_run="--dry-run" ;;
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
iso3='[A-Z][A-Z][A-Z]'

pointers="$(mktemp -d)"
trap 'rm -rf "$pointers"' EXIT
for latest in "$src"$iso3/LATEST; do
  [[ -f "$latest" ]] || continue
  country="$(basename "$(dirname "$latest")")"
  mkdir "$pointers/$country"
  cp "$latest" "$pointers/$country/LATEST"
done

echo "Pass 1 of 2: build folders from $src to $dest"
rsync -a -v $dry_run \
  --exclude '.*' \
  --include "/$iso3/" \
  --include "/$iso3/[0-9]*/" \
  --include "/$iso3/[0-9]*/**" \
  --exclude '*' \
  "$src" "$dest"

# Without -p, the temporary folder's permissions never reach the host's ledger
# root. --checksum because a moved LATEST keeps its size: build_ids share a length.
echo "Pass 2 of 2: LATEST pointers from $src to $dest"
rsync -r -v --checksum $dry_run "$pointers/" "$dest"
