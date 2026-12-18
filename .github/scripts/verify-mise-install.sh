#!/usr/bin/env bash
# Verifies a real mise installation of a published release archive.
#
#   verify-mise-install.sh INSTALL_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME
#
# INSTALL_DIR is what `mise where github:OWNER/REPO@VERSION` reports. Checked:
# mise chose this platform's archive (its BUILD-INFO names the target), put
# exactly the launcher on PATH and resolves the command to it; the installed
# tree passes the same structure checks as the archive did before upload
# (release/checks.py); and the end-to-end workflows (release/e2e.py) run
# through the installed launcher with the real clipboard (the macOS
# pasteboard; on Linux a private Xvfb with the bundled xclip and a private
# headless sway with the bundled wl-clipboard).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
rel=$here/release
# shellcheck source=release/lib.sh
. "$rel/lib.sh"

[[ $# -eq 5 ]] || die "usage: verify-mise-install.sh INSTALL_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME"
install_dir=$(cd "$1" && pwd)
target_os=$2
target_arch=$3
tag=$4
cli=$5
[[ $cli == himitsu-bako ]] || die "this verification is for himitsu-bako, not $cli"
version=${tag#v}
platform=${target_os}_${target_arch}
[[ $(host_platform) == "$platform" ]] || die "verify on the target itself: this machine is $(host_platform)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "python3 3.9 or later is needed"
work=${VERIFY_WORK_DIR:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}/hb-verify-mise-$platform}
rm -rf "$work"
mkdir -p "$work"
failed=0

info_file=$install_dir/licenses/BUILD-INFO.txt
first=$(head -n 1 "$info_file" 2> /dev/null || true)
if [[ $first == "himitsu-bako $version for $target_os-$target_arch" ]]; then
  log "mise installed the $target_os-$target_arch archive of $version"
else
  log "FAIL: the installed archive says '$first'"
  failed=1
fi

if command -v mise > /dev/null; then
  which=$(mise which himitsu-bako 2> /dev/null || true)
  if [[ $(cd "$(dirname "$which")" 2> /dev/null && pwd -P)/$(basename "$which") == "$(cd "$install_dir/bin" && pwd -P)/himitsu-bako" ]]; then
    log "mise resolves himitsu-bako to the installed launcher"
  else
    log "FAIL: mise which himitsu-bako is '$which'"
    failed=1
  fi
fi

# mise may keep its own bookkeeping (dot files) at the top of the installation.
extra=
for entry in "$install_dir"/*; do
  case ${entry##*/} in bin | libexec | licenses) ;; *) extra="$extra ${entry##*/}" ;; esac
done
if [[ -n $extra ]]; then
  log "FAIL: unexpected entries in the installation: $extra"
  failed=1
fi
python3 "$rel/checks.py" --root "$install_dir" --os "$target_os" --arch "$target_arch" --version "$version" \
  --ignore-top-dotfiles || failed=1

if [[ $target_os == macos ]]; then backends=macos; else backends="x11 wayland"; fi
for b in $backends; do
  python3 "$rel/e2e.py" --launcher "$install_dir/bin/himitsu-bako" --os "$target_os" --backend "$b" \
    --version "$version" --work "$work/e2e-$b" || failed=1
done
((failed == 0)) || die "verification of the mise installation failed"
log "mise installation verified"
