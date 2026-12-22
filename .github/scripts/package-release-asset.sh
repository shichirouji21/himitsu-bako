#!/usr/bin/env bash
# Builds one portable release archive tree of himitsu-bako.
#
#   package-release-asset.sh SOURCE_DIR STAGE_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME
#
# SOURCE_DIR is a clean checkout of the application source, at the commit named
# by SOURCE_SHA (environment; required), whose Cabal file declares
# RELEASE_TAG's version. SOURCE_IS_TAG=true says that RELEASE_TAG is a tag at
# that commit, which the caller has checked; otherwise the archive is a
# candidate for that version and says so. STAGE_DIR must be empty. TARGET_OS/TARGET_ARCH (macos|linux, arm64|x64) must be the machine
# this runs on: every build is native. The result in STAGE_DIR:
#
#   bin/himitsu-bako                       launcher (release/launcher.sh)
#   libexec/himitsu-bako/himitsu-bako      the program
#   libexec/himitsu-bako/tools/            age, age-keygen, fzf;
#                                          on Linux also wl-copy, wl-paste, xclip
#   licenses/                              notices, licence texts, sources
#
# macOS: the program is built on the runner with the pinned GHC and links
# only system libraries. Linux: the program and the clipboard tools are
# built in the pinned Alpine container and linked statically (musl), so they
# run on any Linux of the architecture. age and fzf are the upstream release
# binaries. Every download is checked against release/pins.sh.
#
# PACKAGE_WORK_DIR (optional) holds downloads and build trees between runs.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
rel=$here/release
# shellcheck source=release/pins.sh
. "$rel/pins.sh"
# shellcheck source=release/lib.sh
. "$rel/lib.sh"

[[ $# -eq 6 ]] || die "usage: package-release-asset.sh SOURCE_DIR STAGE_DIR TARGET_OS TARGET_ARCH RELEASE_TAG CLI_NAME"
source_dir=$(cd "$1" && pwd)
stage_arg=$2
target_os=$3
target_arch=$4
tag=$5
cli=$6

[[ $cli == himitsu-bako ]] || die "this packaging is for himitsu-bako, not $cli"
case "$target_os-$target_arch" in
  macos-arm64 | macos-x64 | linux-arm64 | linux-x64) ;;
  *) die "unsupported target $target_os-$target_arch" ;;
esac
platform=${target_os}_${target_arch}
[[ $(host_platform) == "$platform" ]] || die "native builds only: this machine is $(host_platform), the target $platform"
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "release tag $tag is not vMAJOR.MINOR.PATCH"
version=${tag#v}

# The source is the commit the caller resolved, and declares the version.
cabal_version=$(sed -n 's/^version:[[:space:]]*//p' "$source_dir/himitsu-bako.cabal")
[[ $cabal_version == "$version" ]] || die "source declares version $cabal_version, expected $version"
[[ ${SOURCE_SHA:-} =~ ^[0-9a-f]{40}$ ]] || die "SOURCE_SHA must name the source commit in full"
source_commit=$(git -C "$source_dir" rev-parse HEAD)
[[ $source_commit == "$SOURCE_SHA" ]] || die "source is at $source_commit, expected $SOURCE_SHA"
[[ -z $(git -C "$source_dir" status --porcelain --untracked-files=all) ]] || die "source tree is not clean"
if [[ ${SOURCE_IS_TAG:-false} == true ]]; then
  source_name="tag $tag"
else
  source_name="candidate for $tag, not a tag"
fi
tooling_commit=$(git -C "$here" rev-parse HEAD)

mkdir -p "$stage_arg"
stage=$(cd "$stage_arg" && pwd)
[[ -z $(ls -A "$stage") ]] || die "stage directory $stage is not empty"
work=${PACKAGE_WORK_DIR:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}/hb-package-$platform}
mkdir -p "$work"
work=$(cd "$work" && pwd)
case $work/ in "$stage"/* | "$source_dir"/*) die "work directory must be outside the stage and the source" ;; esac
log "himitsu-bako $version for $target_os-$target_arch (source $source_commit, $source_name), work in $work"

libexec=$stage/libexec/himitsu-bako
tools=$libexec/tools
lic=$stage/licenses
mkdir -p "$stage/bin" "$tools" "$lic"
export NOTICE_FILE=$lic/COMPONENTS.tsv
: > "$NOTICE_FILE"

# ---------------------------------------------------------------- program (+ Linux tools)
rm -rf "$work/source"
cp -a "$source_dir" "$work/source"
rm -rf "$work/source/.git"
case $target_os in
  macos)
    bash "$rel/build-haskell.sh" "$work/source" "$work/haskell" "$platform" "$libexec/himitsu-bako" "$lic"
    # GHC's macOS distribution links its own copy of GMP into every program.
    fetch "$GHC_GMP_SOURCE_URLS" "$GHC_GMP_SOURCE_SHA256" "$work/downloads/gmp-6.3.0.tar.xz"
    fetch "$GHC_GMP_PATCH_URLS" "$GHC_GMP_PATCH_SHA256" "$work/downloads/gmpsrc.patch"
    mkdir -p "$lic/gmp" "$lic/sources/gmp"
    cp "$work/downloads/gmp-6.3.0.tar.xz" "$work/downloads/gmpsrc.patch" "$lic/sources/gmp/"
    tar -xJf "$work/downloads/gmp-6.3.0.tar.xz" -C "$lic/gmp" --strip-components=1 \
      gmp-6.3.0/COPYING gmp-6.3.0/COPYING.LESSERv3 gmp-6.3.0/COPYINGv2 gmp-6.3.0/COPYINGv3
    notice gmp 6.3.0 "LGPL-3.0-or-later OR GPL-2.0-or-later" \
      "in-tree copy of GHC $GHC_VERSION's macOS distribution (the release with GHC's gmpsrc.patch); both in licenses/sources/gmp"
    toolchain="GHC $GHC_VERSION and cabal-install $CABAL_VERSION (official binary distributions), macOS $MACOS_DEPLOYMENT_TARGET or later"
    ;;
  linux)
    command -v docker > /dev/null || die "docker is needed for the Linux build"
    log "Linux build in $ALPINE_IMAGE"
    # The container runs as root and gets a work directory of its own: files it
    # makes in one that this script also uses could not be written here.
    mkdir -p "$work/container"
    docker run --rm \
      -v "$work/source:/hb/source:ro" -v "$here:/hb/tooling:ro" -v "$stage:/hb/stage" -v "$work/container:/hb/work" \
      "$ALPINE_IMAGE" /bin/sh -euc \
      'apk add --no-cache bash > /dev/null && exec bash /hb/tooling/release/build-linux.sh /hb/source /hb/stage /hb/work "$1" "$2"' \
      build-linux "$platform" "$(id -u):$(id -g)"
    toolchain="GHC $GHC_VERSION and cabal-install $CABAL_VERSION (official binary distributions) in Alpine ${ALPINE_IMAGE#*alpine:}, static (musl)"
    ;;
esac
[[ -x $libexec/himitsu-bako ]] || die "the program was not built"

# ---------------------------------------------------------------- age and fzf
age_asset=$(pin AGE_ASSET "$platform")
fetch "$AGE_URL_BASE/$age_asset" "$(pin AGE_SHA256 "$platform")" "$work/downloads/$age_asset"
rm -rf "$work/age" && mkdir -p "$work/age"
tar -xzf "$work/downloads/$age_asset" -C "$work/age"
install -m 0755 "$work/age/age/age" "$tools/age"
install -m 0755 "$work/age/age/age-keygen" "$tools/age-keygen"
mkdir -p "$lic/age"
cp "$work/age/age/LICENSE" "$lic/age/LICENSE"
notice age "$AGE_VERSION" "BSD-3-Clause" "$AGE_URL_BASE/$age_asset (upstream binary; its LICENSE covers age and its runtime)"
notice age-keygen "$AGE_VERSION" "BSD-3-Clause" "same archive as age"

fzf_asset=$(pin FZF_ASSET "$platform")
fetch "$FZF_URL_BASE/$fzf_asset" "$(pin FZF_SHA256 "$platform")" "$work/downloads/$fzf_asset"
rm -rf "$work/fzf" && mkdir -p "$work/fzf"
tar -xzf "$work/downloads/$fzf_asset" -C "$work/fzf"
install -m 0755 "$work/fzf/fzf" "$tools/fzf"
fetch_notices "$FZF_NOTICES" "$lic/fzf"
notice fzf "$FZF_VERSION" "MIT (runtime and x/sys, x/term: BSD-3-Clause; modules: MIT)" "$FZF_URL_BASE/$fzf_asset (upstream binary)"

# ---------------------------------------------------------------- launcher, notices
install -m 0755 "$rel/launcher.sh" "$stage/bin/himitsu-bako"
notice himitsu-bako "$version" "BSD-2-Clause" "https://github.com/shichirouji21/himitsu-bako ($source_commit, $source_name)"
notice "Haskell libraries and GHC runtime" "GHC $GHC_VERSION" "BSD-3-Clause and similar, see licenses/haskell" \
  "$(tr '\n' ',' < "$lic/haskell/LIBRARIES.txt" | sed 's/,$//; s/,/, /g')"

bundled="age $AGE_VERSION, age-keygen $AGE_VERSION, fzf $FZF_VERSION"
[[ $target_os == linux ]] && bundled="$bundled, wl-clipboard $WL_CLIPBOARD_VERSION (wl-copy, wl-paste), xclip $XCLIP_VERSION"
{
  printf 'himitsu-bako %s for %s-%s\n' "$version" "$target_os" "$target_arch"
  printf 'source: commit %s (%s)\n' "$source_commit" "$source_name"
  printf 'packaging scripts: commit %s\n' "$tooling_commit"
  printf 'toolchain: %s\n' "$toolchain"
  printf 'bundled tools: %s\n' "$bundled"
  if [[ -n ${GITHUB_RUN_ID:-} ]]; then
    printf 'built by: %s/%s/actions/runs/%s (attempt %s)\n' "$GITHUB_SERVER_URL" "$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" "${GITHUB_RUN_ATTEMPT:-1}"
  fi
} > "$lic/BUILD-INFO.txt"

{
  printf '# Third-party software in himitsu-bako %s (%s-%s)\n\n' "$version" "$target_os" "$target_arch"
  printf 'This archive bundles the programs and libraries below. The licence texts of each are in the\n'
  printf 'directory of `licenses/` named after it. Where a licence asks for the source to be offered, it is\n'
  printf 'in `licenses/sources/`.'
  if [[ $target_os == linux ]]; then
    printf ' Which static libraries went into which executable is listed in\n`licenses/linked-*.txt`.'
  fi
  printf '\n\n| Component | Version | Licence | Origin |\n| --- | --- | --- | --- |\n'
  sort -f "$NOTICE_FILE" | awk -F'\t' '{ printf "| %s | %s | %s | %s |\n", $1, $2, $3, $4 }'
  printf '\nThe himitsu-bako program links GMP statically (LGPL-3.0-or-later). The GMP source used is in\n'
  printf '`licenses/sources/gmp/`. The program can be rebuilt and relinked with a modified GMP: its source\n'
  printf '(BSD-2-Clause) and the scripts that built this archive (`.github/scripts/`) are in\n'
  printf 'https://github.com/shichirouji21/himitsu-bako, at the two commits that\n'
  printf '`licenses/BUILD-INFO.txt` names.\n'
} > "$lic/NOTICE.md"

# Plain permissions: directories and executables 0755, everything else 0644.
find "$stage" -type d -exec chmod 0755 {} +
find "$stage" -type f -exec chmod 0644 {} +
chmod 0755 "$stage/bin/himitsu-bako" "$libexec/himitsu-bako" "$tools"/*
log "staged $(find "$stage" -type f | wc -l | tr -d ' ') files, $(du -sk "$stage" | cut -f1) KiB"
