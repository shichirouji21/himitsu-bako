#!/usr/bin/env bash
# Verifies an unpacked archive or an installation of one, without its source:
# the structure (checks.py) and the end-to-end workflows with the real
# clipboard (e2e.py): the macOS pasteboard; on Linux a private Xvfb with the
# bundled xclip and a private headless sway with the bundled wl-clipboard.
# Anywhere but on a hosted runner a file stands in for the clipboard.
#
#   verify-installed.sh ROOT_DIR TARGET_OS TARGET_ARCH VERSION WORK_DIR [checks.py options...]
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -ge 5 ]] || die "usage: verify-installed.sh ROOT_DIR TARGET_OS TARGET_ARCH VERSION WORK_DIR [checks.py options...]"
root=$(cd "$1" && pwd)
os=$2 arch=$3 version=$4 work=$5
shift 5
release_platform "$os" "$arch"
mkdir -p "$work"
if [[ ${RUNNER_ENVIRONMENT:-} != github-hosted ]]; then
  [[ ${CI:-} != true ]] || die "CI verifies the real clipboard, on hosted runners"
  backends=substitute
elif [[ $os == linux ]]; then
  backends="x11 wayland"
else
  backends=macos
fi

failed=0
python3 "$here/checks.py" --root "$root" --os "$os" --arch "$arch" --version "$version" "$@" || failed=1
for b in $backends; do
  log "end-to-end workflows, clipboard: $b"
  python3 "$here/e2e.py" --launcher "$root/bin/himitsu-bako" --os "$os" --backend "$b" --version "$version" \
    --work "$work/e2e-$b" || failed=1
done
[[ $backends == *substitute* ]] && log "NOTE: the real clipboard was not exercised (substitute backend)"
exit $failed
