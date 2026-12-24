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
# EVIDENCE_DIR (optional) gets what the tools of this build wrote themselves: the linker's maps, Cabal's build plan,
# the compiler's report of itself and, on Linux, Alpine's package database and the log of wl-clipboard's
# generators; and the checksum of the program that they belong to. It must not exist or be empty.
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
release_platform "$target_os" "$target_arch"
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

# ---------------------------------------------------------------- program (+ Linux tools)
rm -rf "$work/source"
cp -a "$source_dir" "$work/source"
rm -rf "$work/source/.git"
case $target_os in
  macos)
    bash "$rel/build-haskell.sh" "$work/source" "$work/haskell" "$platform" "$libexec/himitsu-bako" "$work/himitsu-bako.map"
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

if [[ -n ${EVIDENCE_DIR:-} ]]; then
  mkdir -p "$EVIDENCE_DIR"
  [[ -z $(ls -A "$EVIDENCE_DIR") ]] || die "evidence directory $EVIDENCE_DIR is not empty"
  if [[ $target_os == linux ]]; then
    cp "$work/container/evidence"/* "$EVIDENCE_DIR/"
  else
    cp "$work/haskell/evidence"/* "$work/himitsu-bako.map" "$EVIDENCE_DIR/"
  fi
  sha256_of "$libexec/himitsu-bako" > "$EVIDENCE_DIR/program.sha256"
fi

# ---------------------------------------------------------------- age and fzf
age_asset=$(pin AGE_ASSET "$platform")
fetch "$AGE_URL_BASE/$age_asset" "$(pin AGE_SHA256 "$platform")" "$work/downloads/$age_asset"
rm -rf "$work/age" && mkdir -p "$work/age"
tar -xzf "$work/downloads/$age_asset" -C "$work/age"
install -m 0755 "$work/age/age/age" "$tools/age"
install -m 0755 "$work/age/age/age-keygen" "$tools/age-keygen"

fzf_asset=$(pin FZF_ASSET "$platform")
fetch "$FZF_URL_BASE/$fzf_asset" "$(pin FZF_SHA256 "$platform")" "$work/downloads/$fzf_asset"
rm -rf "$work/fzf" && mkdir -p "$work/fzf"
tar -xzf "$work/downloads/$fzf_asset" -C "$work/fzf"
install -m 0755 "$work/fzf/fzf" "$tools/fzf"

# ---------------------------------------------------------------- launcher, notices
install -m 0755 "$rel/launcher.sh" "$stage/bin/himitsu-bako"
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

# The program's source and the scripts of this build: with them and GMP's source the program can be linked with another GMP,
# and they are a part of the source of the tools under the GPL.
mkdir -p "$lic/sources/himitsu-bako" "$lic/sources/build-scripts/release"
git -C "$source_dir" archive --format=tar.gz --prefix="himitsu-bako-$version/" -o "$lic/sources/himitsu-bako/himitsu-bako-$version.tar.gz" "$source_commit"
python3 "$rel/record.py" scripts | while read -r file; do
  cp "$here/${file#.github/scripts/}" "$lic/sources/build-scripts/${file#.github/scripts/}"
done

# Whose code is inside, by the record of components: each text from its own project's source. The sources are kept in a
# directory apart from the build's.
notices=(--licenses "$lic" --tools "$tools" --platform "$platform" --program "$source_dir" --work "$work/sources")
[[ $target_os != linux ]] || notices+=(--apk "$work/container/evidence/apk-installed.txt")
python3 "$rel/notices.py" "${notices[@]}" || die "the notices cannot be written"

# Plain permissions: directories and executables 0755, everything else 0644.
find "$stage" -type d -exec chmod 0755 {} +
find "$stage" -type f -exec chmod 0644 {} +
chmod 0755 "$stage/bin/himitsu-bako" "$libexec/himitsu-bako" "$tools"/*
log "staged $(find "$stage" -type f | wc -l | tr -d ' ') files, $(du -sk "$stage" | cut -f1) KiB"
