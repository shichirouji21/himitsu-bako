#!/usr/bin/env bash
# Builds the himitsu-bako executable from a source tree with the pinned
# official GHC and cabal-install distributions and runs the unit tests.
#
#   build-haskell.sh SOURCE_DIR WORK_DIR PLATFORM OUT_EXE LINK_MAP
#
# LINK_MAP is written by the linker: everything that went into the executable.
# WORK_DIR/owners.tsv says what GHC's files in it belong to (components.py).
# WORK_DIR/evidence has what the tools themselves say: the compiler's report of itself (ghc-info.txt) and
# Cabal's build plan of the executable (plan.json).
#
# PLATFORM is macos_arm64, macos_x64, linux_arm64 or linux_x64 and must be
# the machine this runs on (Linux: inside the Alpine build container). On
# Linux the executable is linked statically against musl.
#
# The executable is built before any package index exists, with the
# libraries that come with GHC only (the Cabal file needs nothing else), and
# each of them is required to be the installed one. The unit tests then
# build in a separate directory against a fixed Hackage snapshot, with the
# same constraints, so they test the same library versions.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=pins.sh
. "$here/pins.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 5 ]] || die "usage: build-haskell.sh SOURCE_DIR WORK_DIR PLATFORM OUT_EXE LINK_MAP"
source_dir=$(cd "$1" && pwd)
work=$2
platform=$3
out_exe=$4
link_map=$5

host=$(host_platform)
[[ $host == "$platform" ]] || die "build-haskell: asked for $platform on a $host machine (native builds only)"
mkdir -p "$work" "$(dirname "$out_exe")" "$(dirname "$link_map")"
work=$(cd "$work" && pwd -P)
# The compiler links one object of its own from here.
export TMPDIR=$work/tmp
mkdir -p "$TMPDIR"

ghc_asset=$(pin GHC_ASSET "$platform")
ghc_sha=$(pin GHC_SHA256 "$platform")
cabal_asset=$(pin CABAL_ASSET "$platform")
cabal_sha=$(pin CABAL_SHA256 "$platform")

# ---------------------------------------------------------------- toolchain
fetch "$GHC_URL_BASE/$ghc_asset" "$ghc_sha" "$work/downloads/$ghc_asset"
fetch "$CABAL_URL_BASE/$cabal_asset" "$cabal_sha" "$work/downloads/$cabal_asset"

ghc_prefix=$work/ghc
if [[ ! -x $ghc_prefix/bin/ghc-$GHC_VERSION ]]; then
  log "installing GHC $GHC_VERSION into $ghc_prefix"
  rm -rf "$work/ghc-unpack" "$ghc_prefix"
  mkdir -p "$work/ghc-unpack"
  tar -xJf "$work/downloads/$ghc_asset" -C "$work/ghc-unpack"
  (
    cd "$work/ghc-unpack/ghc-$GHC_VERSION"-*
    ./configure --prefix="$ghc_prefix" > "$work/ghc-configure.log" 2>&1 \
      || { tail -n 60 "$work/ghc-configure.log" >&2; exit 1; }
    make install > "$work/ghc-install.log" 2>&1 \
      || { tail -n 60 "$work/ghc-install.log" >&2; exit 1; }
  )
  rm -rf "$work/ghc-unpack"
fi
ghc=$ghc_prefix/bin/ghc-$GHC_VERSION
[[ $("$ghc" --numeric-version) == "$GHC_VERSION" ]] || die "GHC reports $("$ghc" --numeric-version)"

mkdir -p "$work/cabal-bin"
tar -xJf "$work/downloads/$cabal_asset" -C "$work/cabal-bin"
cabal=$work/cabal-bin/cabal
[[ $("$cabal" --numeric-version) == "$CABAL_VERSION" ]] || die "cabal reports $("$cabal" --numeric-version)"

export CABAL_DIR=$work/cabal-home
if [[ $platform == macos_* ]]; then
  export MACOSX_DEPLOYMENT_TARGET=$MACOS_DEPLOYMENT_TARGET
fi

# The libraries the Cabal file names, each the copy that comes with GHC.
installed=()
for p in base bytestring containers directory process unix; do
  installed+=(--constraint="$p installed")
done
common=(--with-compiler="$ghc" --disable-benchmarks "${installed[@]}")

# ---------------------------------------------------------------- executable
release=(exe:himitsu-bako --offline --disable-tests "${common[@]}" --builddir="$work/dist-release")
if [[ $platform == linux_* ]]; then
  linkage=static
  # GNU ld names the map after what it links when it is given a directory.
  release+=(--enable-executable-static "--ghc-options=-optl-Wl,-Map=$(dirname "$link_map")/")
else
  linkage="system libraries only"
  release+=("--ghc-options=-optl-Wl,-map,$link_map")
fi
# From nothing each time: a build that finds its work done does not link, and leaves no map.
rm -rf "$work/dist-release" "$link_map"
log "building the executable (GHC $GHC_VERSION, cabal-install $CABAL_VERSION, $linkage)"
(cd "$source_dir" && "$cabal" build "${release[@]}")
built=$(cd "$source_dir" && "$cabal" list-bin "${release[@]}")
[[ -x $built && -s $link_map ]] || die "no executable at $built, or no linker map at $link_map"
cp "$built" "$out_exe"
chmod 0755 "$out_exe"
strip "$out_exe"
if [[ $platform == macos_arm64 ]]; then
  # Apple silicon runs signed code only: strip keeps the linker's ad hoc
  # signature valid; prove it.
  codesign --verify --strict "$out_exe"
fi
rm -rf "$work/evidence" && mkdir -p "$work/evidence"
"$ghc" --info > "$work/evidence/ghc-info.txt"
cp "$work/dist-release/cache/plan.json" "$work/evidence/plan.json"

# What the files that a link may have taken belong to, for components.py: GHC's libraries, by the names
# of their archives (libHSNAME-VERSION...a), and the libffi that the runtime system of GHC's Linux
# distributions brings along (Cffi). "-" is the program's own code.
{
  printf '%s\t-\t-\n' "$source_dir/" "$work/dist-release/" "$TMPDIR/"
  find "$ghc_prefix/lib" -name 'libHS*.a' \
    | sed -nE 's|^(.*/libHS([A-Za-z][A-Za-z0-9-]*)-([0-9]+(\.[0-9]+)*)[^/]*\.a)$|\1#\2#\3|p' | tr '#' '\t'
  find "$ghc_prefix/lib" -name 'libCffi*.a' -exec printf '%s\tlibffi-ghc\t%s\n' {} "$GHC_LIBFFI_VERSION" \;
} > "$work/owners.tsv"

# ---------------------------------------------------------------- unit tests
log "unit tests (Hackage snapshot $HACKAGE_INDEX_STATE)"
"$cabal" update "hackage.haskell.org,$HACKAGE_INDEX_STATE" > "$work/cabal-update.log" 2>&1 \
  || { tail -n 40 "$work/cabal-update.log" >&2; die "cabal update failed"; }
(
  cd "$source_dir"
  "$cabal" test unit --enable-tests "${common[@]}" --index-state="$HACKAGE_INDEX_STATE" \
    --builddir="$work/dist-test" --test-show-details=direct
) 2>&1 | tee "$work/unit-tests.log"
grep -Eq '^All [0-9]+ tests passed' "$work/unit-tests.log" || die "the unit tests did not report success"
log "unit tests: $(grep -E '^All [0-9]+ tests passed' "$work/unit-tests.log")"
