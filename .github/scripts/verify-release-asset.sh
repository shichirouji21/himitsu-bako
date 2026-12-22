#!/usr/bin/env bash
# Verifies one staged release archive tree before it is archived.
#
#   verify-release-asset.sh SOURCE_DIR STAGE_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME
#
# 1. Structure (release/checks.py): layout, modes, architecture, linkage
#    (system libraries only on macOS, fully static on Linux), no /nix/store or
#    build paths, versions of the program and every bundled tool, relocation
#    (moved, symbolic links, empty environment), licence texts.
# 2. The release's own black-box suite (SOURCE_DIR/test/harness, class S:
#    substitutes for the clipboard, made-up secrets) against the bundled
#    program with the bundled age, age-keygen and fzf.
# 3. The release's smoke checklist (test/smoke/check.py, class S) against the
#    bundled program.
# 4. End-to-end workflows through the launcher (release/e2e.py) with the
#    real clipboard: the macOS pasteboard; on Linux a private Xvfb (bundled
#    xclip) and a private headless sway (bundled wl-clipboard).
#
# On a machine that is not CI the macOS pasteboard is left alone (a file
# stands in for it) unless HB_E2E_BACKENDS says otherwise; Linux needs Xvfb,
# sway, xsel and wl-clipboard installed for step 4. HB_VERIFY_SKIP may name
# steps to skip (harness, smoke) for a quick local run; CI never sets it.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
rel=$here/release
# shellcheck source=release/lib.sh
. "$rel/lib.sh"

[[ $# -eq 6 ]] || die "usage: verify-release-asset.sh SOURCE_DIR STAGE_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME"
source_dir=$(cd "$1" && pwd)
stage=$(cd "$2" && pwd)
target_os=$3
target_arch=$4
tag=$5
cli=$6
[[ $cli == himitsu-bako ]] || die "this verification is for himitsu-bako, not $cli"
version=${tag#v}
platform=${target_os}_${target_arch}
[[ $(host_platform) == "$platform" ]] || die "verify on the target itself: this machine is $(host_platform)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "python3 3.10 or later is needed"

work=${VERIFY_WORK_DIR:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}/hb-verify-$platform}
rm -rf "$work"
mkdir -p "$work"
work=$(cd "$work" && pwd)
skip=" ${HB_VERIFY_SKIP:-} "
[[ ${CI:-} == true && $skip != "  " ]] && die "HB_VERIFY_SKIP is for local runs only"
results=()
step() { # name command...
  local name=$1
  shift
  log "verify: $name"
  if "$@"; then
    results+=("ok   $name")
  else
    results+=("FAIL $name")
  fi
}

program=$stage/libexec/himitsu-bako/himitsu-bako
tools=$stage/libexec/himitsu-bako/tools

# ---------------------------------------------------------------- 1. structure
forbid=(--forbid /hb/work/ --forbid "$work/" --forbid "$source_dir/")
for d in "${RUNNER_TEMP:-}" "${GITHUB_WORKSPACE:-}" "${PACKAGE_WORK_DIR:-}"; do
  [[ -n $d ]] && forbid+=(--forbid "$d/")
done
step "structure, linkage, versions, relocation" \
  python3 "$rel/checks.py" --root "$stage" --os "$target_os" --arch "$target_arch" --version "$version" "${forbid[@]}"

# ---------------------------------------------------------------- 2. black-box suite
harness_tools() {
  mkdir -p "$work/rec" "$work/age-dir" "$work/fzf-dir"
  cc -O2 -Wall -Wextra -o "$work/rec/hb-rec" "$source_dir/test/harness/rec.c" &&
    cc -O2 -Wall -Wextra -o "$work/rec/hb-envexec" "$source_dir/test/harness/envexec.c" &&
    cp "$tools/age" "$tools/age-keygen" "$work/age-dir/" &&
    cp "$tools/fzf" "$work/fzf-dir/"
}
blackbox() {
  # Timing scenarios need a machine that is not overloaded: one job per CPU
  # beyond the first, at most four.
  # The Linux program is linked against musl and prints musl's words for a system error.
  local cpus jobs rc libc=system
  [[ $target_os == linux ]] && libc=musl
  cpus=$(getconf _NPROCESSORS_ONLN 2> /dev/null || echo 2)
  jobs=$((cpus - 1))
  ((jobs < 1)) && jobs=1
  ((jobs > 4)) && jobs=4
  log "black-box suite with $jobs jobs on $cpus CPUs"
  (
    cd "$source_dir/test/harness"
    python3 -I -B main.py --jobs "$jobs" --rec "$work/rec/hb-rec" --python "$(command -v python3)" \
      --age-dir "$work/age-dir" --fzf-dir "$work/fzf-dir" --port "$program" --libc "$libc" \
      --work "$work/harness" --report "$work/harness-report.json"
  ) > "$work/harness.log" 2>&1
  rc=$?
  grep -E -A 8 '^FAIL' "$work/harness.log" || true
  grep -E '^series spread|scenario runs' "$work/harness.log" || tail -n 20 "$work/harness.log"
  return $rc
}
if [[ $skip == *" harness "* ]]; then
  results+=("SKIP black-box suite (HB_VERIFY_SKIP)")
else
  step "harness tools" harness_tools
  step "black-box suite of $tag (class S) against the bundled program and tools" blackbox
fi

# ---------------------------------------------------------------- 3. smoke checklist
smoke() {
  # The checklist is pasted into an interactive bash 4 or later (bracketed
  # paste); macOS's own /bin/bash is 3.2, so HB_SMOKE_BASH may name another.
  local variants=macos shell=${HB_SMOKE_BASH:-$(command -v bash)} rc
  [[ $target_os == linux ]] && variants=wayland,x11
  if ! "$shell" -c '((BASH_VERSINFO[0] >= 4))'; then
    log "the smoke checklist needs bash 4 or later; $shell is $("$shell" -c 'echo $BASH_VERSION')"
    return 1
  fi
  (
    cd "$source_dir"
    python3 -I -B test/smoke/check.py --binary "$program" --shell "bash=$shell" \
      --variants "$variants" --tools /usr/bin --tools /bin --age-dir "$work/age-dir" --fzf-dir "$work/fzf-dir" \
      --work "$work/smoke"
  ) > "$work/smoke.log" 2>&1
  rc=$?
  grep -E '^(FAIL|ok) ' "$work/smoke.log" | tail -n 40
  tail -n 1 "$work/smoke.log"
  return $rc
}
if [[ $skip == *" smoke "* ]]; then
  results+=("SKIP smoke checklist (HB_VERIFY_SKIP)")
else
  [[ -x $work/age-dir/age ]] || harness_tools
  step "smoke checklist of $tag (class S) against the bundled program and tools" smoke
fi

# ---------------------------------------------------------------- 4. end to end
if [[ -n ${HB_E2E_BACKENDS:-} ]]; then
  backends=$HB_E2E_BACKENDS
elif [[ $target_os == macos ]]; then
  if [[ ${CI:-} == true ]]; then backends=macos; else backends=substitute; fi
else
  backends="x11 wayland"
fi
[[ ${CI:-} == true && $backends == *substitute* ]] && die "CI verifies the real clipboard"
for b in $backends; do
  step "end-to-end workflows through the launcher, clipboard: $b" \
    python3 "$rel/e2e.py" --launcher "$stage/bin/himitsu-bako" --os "$target_os" --backend "$b" \
    --version "$version" --work "$work/e2e-$b"
done

printf '\n== verification of %s %s-%s\n' "$tag" "$target_os" "$target_arch"
printf '%s\n' "${results[@]}"
for r in "${results[@]}"; do
  [[ $r == FAIL* ]] && die "verification failed"
done
[[ $backends == *substitute* ]] && log "NOTE: the real clipboard was not exercised (substitute backend)"
log "verification passed"
