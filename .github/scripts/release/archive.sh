#!/usr/bin/env bash
# Packs a staged tree into a release archive, or unpacks one.
#
#   archive.sh pack STAGE_DIR ARCHIVE      also writes ARCHIVE.sha256, a line of SHA256SUMS
#   archive.sh unpack ARCHIVE NEW_DIR      after checking it against ARCHIVE.sha256
#
# The verification runs on what `unpack` gives, so what is checked is the
# file whose checksum is published, not the tree it was made from.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 3 ]] || die "usage: archive.sh pack STAGE_DIR ARCHIVE | unpack ARCHIVE NEW_DIR"
case $1 in
  pack)
    stage=$2 archive=$3
    mkdir -p "$(dirname "$archive")"
    if [[ $(tar --version) == *"GNU tar"* ]]; then
      tar --owner=0 --group=0 --numeric-owner --sort=name -czf "$archive" -C "$stage" .
    else
      COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs --uid 0 --gid 0 --numeric-owner -czf "$archive" -C "$stage" .
    fi
    printf '%s  %s\n' "$(sha256_of "$archive")" "$(basename "$archive")" > "$archive.sha256"
    log "$(basename "$archive"): $(wc -c < "$archive" | tr -d ' ') bytes, sha256 $(sha256_of "$archive")"
    ;;
  unpack)
    archive=$2 dir=$3
    [[ "$(sha256_of "$archive")  $(basename "$archive")" == "$(cat "$archive.sha256")" ]] || die "$archive is not what $archive.sha256 says"
    entries=$(tar -tzf "$archive")
    if grep -v '^\./' <<< "$entries"; then die "an entry of $archive lies outside ./"; fi
    if grep '/\._' <<< "$entries"; then die "$archive holds AppleDouble files"; fi
    mkdir "$dir"
    tar -xzf "$archive" -C "$dir"
    ;;
  *) die "archive.sh: $1?" ;;
esac
