#!/usr/bin/env bash
# Verifies one release archive, unpacked, before anybody else gets it.
#
#   verify-release-asset.sh SOURCE_DIR UNPACKED_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME
#
# 1. The archive itself (release/verify-installed.sh): layout, modes,
#    architecture, linkage, components and their notices, no /nix/store or
#    build paths, versions, relocation, and the end-to-end workflows through
#    the launcher with the real clipboard. A Linux archive also runs in
#    containers of other systems (release/other-linux.sh).
# 2. The source's own black-box suite (SOURCE_DIR/test/harness, class S:
#    substitutes for the clipboard, made-up secrets) against the bundled
#    program with the bundled age, age-keygen and fzf.
# 3. The source's smoke checklist (test/smoke/check.py, class S) against the
#    bundled program.
#
# Linux needs Xvfb, sway, xsel and wl-clipboard installed for step 1.
# HB_VERIFY_SKIP may name steps to skip (harness, smoke) for a quick local
# run; CI never sets it.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
rel=$here/release
# shellcheck source=release/lib.sh
. "$rel/lib.sh"

[[ $# -eq 6 ]] || die "usage: verify-release-asset.sh SOURCE_DIR UNPACKED_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME"
source_dir=$(cd "$1" && pwd)
stage=$(cd "$2" && pwd)
target_os=$3
target_arch=$4
tag=$5
cli=$6
[[ $cli == himitsu-bako ]] || die "this verification is for himitsu-bako, not $cli"
version=${tag#v}
release_platform "$target_os" "$target_arch"
platform=${target_os}_${target_arch}
[[ $(host_platform) == "$platform" ]] || die "verify on the target itself: this machine is $(host_platform)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "python3 3.11 or later is needed"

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

# ---------------------------------------------------------------- 1. the archive
forbid=(--forbid /hb/work/ --forbid "$work/" --forbid "$source_dir/")
for d in "${RUNNER_TEMP:-}" "${GITHUB_WORKSPACE:-}" "${PACKAGE_WORK_DIR:-}"; do
  [[ -n $d ]] && forbid+=(--forbid "$d/")
done
step "structure, components, linkage, versions, relocation, end-to-end workflows" \
  bash "$rel/verify-installed.sh" "$stage" "$target_os" "$target_arch" "$version" "$work" "${forbid[@]}"

other_systems() {
  local image
  # shellcheck source=release/pins.sh
  . "$rel/pins.sh"
  for image in $OTHER_LINUX_IMAGES; do
    docker run --rm --network none -v "$stage:/hb:ro" -v "$rel/other-linux.sh:/other-linux.sh:ro" "$image" \
      sh /other-linux.sh /hb "$version" || return 1
  done
}
[[ $target_os != linux ]] || step "other Linux systems, without any of the bundled tools" other_systems

# ---------------------------------------------------------------- 2. black-box suite
if [[ $skip == *" harness "* ]]; then
  results+=("SKIP black-box suite (HB_VERIFY_SKIP)")
else
  step "black-box suite of $tag (class S) against the bundled program and tools" \
    bash "$rel/blackbox.sh" "$source_dir" "$stage" "$target_os" "$work"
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
      --variants "$variants" --tools /usr/bin --tools /bin --age-dir "$work/smoke-tools" --fzf-dir "$work/smoke-tools" \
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
  mkdir -p "$work/smoke-tools"
  cp "$tools"/{age,age-keygen,fzf} "$work/smoke-tools/"
  step "smoke checklist of $tag (class S) against the bundled program and tools" smoke
fi

printf '\n== verification of %s %s-%s\n' "$tag" "$target_os" "$target_arch"
printf '%s\n' "${results[@]}"
for r in "${results[@]}"; do
  [[ $r == FAIL* ]] && die "verification failed"
done
log "verification passed"
