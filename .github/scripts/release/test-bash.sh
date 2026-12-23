#!/usr/bin/env bash
# A current bash for the smoke checklist on macOS, whose own is 3.2. It is a tool of the tests and not
# shipped. Built from the pinned source: on Intel, Homebrew would build it and two libraries from source as
# well, from one server.
#
#   test-bash.sh WORK_DIR      prints the path of the bash it built
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=pins.sh
. "$here/pins.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 1 ]] || die "usage: test-bash.sh WORK_DIR"
mkdir -p "$1"
work=$(cd "$1" && pwd)
fetch "$TEST_BASH_URL" "$TEST_BASH_SHA256" "$work/bash-$TEST_BASH_VERSION.tar.gz"
rm -rf "$work/bash-$TEST_BASH_VERSION"
tar -xzf "$work/bash-$TEST_BASH_VERSION.tar.gz" -C "$work"
cd "$work/bash-$TEST_BASH_VERSION"
log "building bash $TEST_BASH_VERSION for the tests"
./configure --disable-nls --without-bash-malloc > configure.log 2>&1 || { tail -n 40 configure.log >&2; die "bash: configure failed"; }
make -j"$(getconf _NPROCESSORS_ONLN)" > make.log 2>&1 || { tail -n 40 make.log >&2; die "bash: make failed"; }
log "$(./bash --version | head -n 1)"
printf '%s\n' "$PWD/bash"
