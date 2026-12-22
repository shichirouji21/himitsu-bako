#!/usr/bin/env bash
# Runs the source's own black-box suite (test/harness, class S: substitutes
# for the clipboard, made-up secrets) once, whole, against the program of an
# unpacked archive with the bundled age, age-keygen and fzf.
#
#   blackbox.sh SOURCE_DIR UNPACKED_DIR TARGET_OS WORK_DIR
#
# WORK_DIR then holds harness.log and harness-report.json.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 4 ]] || die "usage: blackbox.sh SOURCE_DIR UNPACKED_DIR TARGET_OS WORK_DIR"
harness=$(cd "$1" && pwd)/test/harness
libexec=$(cd "$2" && pwd)/libexec/himitsu-bako
target_os=$3
mkdir -p "$4"
work=$(cd "$4" && pwd)

mkdir -p "$work/rec" "$work/age-dir" "$work/fzf-dir"
cc -O2 -Wall -Wextra -o "$work/rec/hb-rec" "$harness/rec.c"
cc -O2 -Wall -Wextra -o "$work/rec/hb-envexec" "$harness/envexec.c"
cp "$libexec/tools/age" "$libexec/tools/age-keygen" "$work/age-dir/"
cp "$libexec/tools/fzf" "$work/fzf-dir/"

# Some scenarios aim a signal at a moment measured on the machine, which an
# overloaded one would distort: one job per CPU beyond the first, at most four.
cpus=$(getconf _NPROCESSORS_ONLN 2> /dev/null || echo 2)
jobs=$((cpus > 5 ? 4 : cpus > 1 ? cpus - 1 : 1))
# The Linux program is linked against musl and prints musl's words for a system error.
libc=system
[[ $target_os != linux ]] || libc=musl
log "black-box suite with $jobs jobs on $cpus CPUs"
rc=0
(
  cd "$harness"
  python3 -I -B main.py --jobs "$jobs" --rec "$work/rec/hb-rec" --python "$(command -v python3)" \
    --age-dir "$work/age-dir" --fzf-dir "$work/fzf-dir" --port "$libexec/himitsu-bako" --libc "$libc" \
    --work "$work/harness" --report "$work/harness-report.json"
) > "$work/harness.log" 2>&1 || rc=$?
grep -E -A 8 '^FAIL' "$work/harness.log" || true
grep -E '^exit sweep|^handoff met|^series(:| .*certain: | spread)|scenario runs' "$work/harness.log" || tail -n 20 "$work/harness.log"
exit "$rc"
