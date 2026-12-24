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
export LICENCE_DIR=$lic

# ---------------------------------------------------------------- program (+ Linux tools)
rm -rf "$work/source"
cp -a "$source_dir" "$work/source"
rm -rf "$work/source/.git"
case $target_os in
  macos)
    bash "$rel/build-haskell.sh" "$work/source" "$work/haskell" "$platform" "$libexec/himitsu-bako" "$work/himitsu-bako.map"
    # GHC's macOS distribution has its own copy of GMP inside its library ghc-bignum.
    python3 "$rel/components.py" observe-map --executable himitsu-bako --map "$work/himitsu-bako.map" \
      --owners "$work/haskell/owners.tsv" --symbol ___gmpn_ gmp "$GHC_GMP_VERSION" >> "$lic/OBSERVED.tsv" \
      || die "cannot tell what is inside the program"
    haskell_notices "$work/haskell/ghc"
    ghc_carried "$work/haskell/downloads" "$work/ghc-carried"
    inner_notices "$work/himitsu-bako.map" "$platform" "$work/ghc-carried/source"
    mkdir -p "$lic/gmp" "$lic/sources/gmp"
    cp "$work/ghc-carried/gmp-tarballs"/* "$lic/sources/gmp/"
    tar -xJf "$lic/sources/gmp/gmp-$GHC_GMP_VERSION-nodoc.tar.xz" -C "$lic/gmp" --strip-components=1 \
      "gmp-$GHC_GMP_VERSION"/{COPYING,COPYING.LESSERv3,COPYINGv2,COPYINGv3}
    notice gmp "$GHC_GMP_VERSION" "LGPL-3.0-or-later OR GPL-2.0-or-later" \
      "GHC $GHC_VERSION's own copy; its source and GHC's patch, from GHC's source release, in licenses/sources/gmp" gmp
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
mkdir -p "$lic/age/age"
cp "$work/age/age/LICENSE" "$lic/age/age/LICENSE"
notice age "$AGE_VERSION" "BSD-3-Clause" "$AGE_URL_BASE/$age_asset (upstream executables age and age-keygen)" age/age

fzf_asset=$(pin FZF_ASSET "$platform")
fetch "$FZF_URL_BASE/$fzf_asset" "$(pin FZF_SHA256 "$platform")" "$work/downloads/$fzf_asset"
rm -rf "$work/fzf" && mkdir -p "$work/fzf"
tar -xzf "$work/downloads/$fzf_asset" -C "$work/fzf"
install -m 0755 "$work/fzf/fzf" "$tools/fzf"

printf 'age\tage\t%s\nage-keygen\tage\t%s\nfzf\tfzf\t%s\n' "$AGE_VERSION" "$AGE_VERSION" "$FZF_VERSION" >> "$lic/OBSERVED.tsv"
for exe in age age-keygen fzf; do
  python3 "$rel/components.py" observe-upstream --executable "$exe" "$tools/$exe" >> "$lic/OBSERVED.tsv" \
    || die "cannot tell what is inside $exe"
done
upstream_notices age
upstream_notices fzf

# ---------------------------------------------------------------- launcher, notices
install -m 0755 "$rel/launcher.sh" "$stage/bin/himitsu-bako"
cp "$source_dir/LICENSE" "$lic/himitsu-bako.LICENSE"
printf 'himitsu-bako\thimitsu-bako\t%s\n' "$version" >> "$lic/OBSERVED.tsv"
notice himitsu-bako "$version" "BSD-2-Clause" "https://github.com/shichirouji21/himitsu-bako ($source_commit, $source_name)" \
  himitsu-bako.LICENSE
# Beside the licence of every project whose source is in the archive, the notices in its source files.
for dir in "$lic"/sources/*/; do
  name=$(basename "$dir")
  [[ $name != build-scripts ]] || continue
  files=()
  while IFS= read -r file; do files+=("$file"); done < <(find "$dir" -type f | sort)
  notices_in_source "$name" "in licenses/sources/$name" "$lic/$name" "${files[@]}"
done
for table in OBSERVED COMPONENTS; do sort -u -o "$lic/$table.tsv" "$lic/$table.tsv"; done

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
  printf 'This archive bundles the programs and libraries below, with the licence text of each in\n'
  printf '`licenses/` or, for a file that has none, what the file says of itself. Every project whose code\n'
  printf 'is inside an executable has an entry: a library that is linked, a file that a library took over\n'
  printf 'from another project, or a description or table that code was generated from. Which is inside\n'
  printf 'which executable is in `licenses/OBSERVED.tsv`.\n\n'
  printf 'Where a licence asks for the source, it is in `licenses/sources/`. Beside the licence of each of\n'
  printf 'these projects, `NOTICES-IN-SOURCE.txt` has the comments with a copyright line from its source\n'
  printf 'files. It is an extract by search and does not claim to be complete; the source is the authority.\n\n'
  printf 'Most entries come from the linker and from what the compilers wrote into the executables. Works of\n'
  printf 'other projects inside a component do not show there. They were found by reading the sources of\n'
  printf 'what is compiled for this archive and by a search in the sources of the Linux libraries that come\n'
  printf 'ready-made from Alpine. A work that no word in the source points to would have been missed.\n\n'
  printf 'The modules inside age, age-keygen and fzf are named as in the record that their compiler wrote\n'
  printf 'into them, without the host in front: x/sys is the module that the record calls HOST/x/sys.\n'
  printf '"runtime" is the language runtime and standard library.\n\n'
  printf 'These notices are an engineering reading of the licences, not legal advice.\n\n'
  printf '| Component | Version | Licence | Origin | Licence text |\n| --- | --- | --- | --- | --- |\n'
  awk -F'\t' '{ printf "| %s | %s | %s | %s | `licenses/%s` |\n", $1, $2, $3, $4, $5 }' "$lic/COMPONENTS.tsv"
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
