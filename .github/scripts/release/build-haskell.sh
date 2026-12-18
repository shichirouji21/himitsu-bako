#!/usr/bin/env bash
# Builds the himitsu-bako executable from a source tree with the pinned
# official GHC and cabal-install distributions, runs the unit tests, and
# collects the licences of the Haskell libraries linked into it.
#
#   build-haskell.sh SOURCE_DIR WORK_DIR PLATFORM OUT_EXE LICENSE_DIR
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

[[ $# -eq 5 ]] || die "usage: build-haskell.sh SOURCE_DIR WORK_DIR PLATFORM OUT_EXE LICENSE_DIR"
source_dir=$(cd "$1" && pwd)
work=$2
platform=$3
out_exe=$4
license_dir=$5

host=$(host_platform)
[[ $host == "$platform" ]] || die "build-haskell: asked for $platform on a $host machine (native builds only)"
mkdir -p "$work" "$license_dir" "$(dirname "$out_exe")"
work=$(cd "$work" && pwd)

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
linkage="system libraries only"
if [[ $platform == linux_* ]]; then
  release+=(--enable-executable-static)
  linkage=static
fi
log "building the executable (GHC $GHC_VERSION, cabal-install $CABAL_VERSION, $linkage)"
(cd "$source_dir" && "$cabal" build "${release[@]}")
built=$(cd "$source_dir" && "$cabal" list-bin "${release[@]}")
[[ -x $built ]] || die "no executable at $built"
cp "$built" "$out_exe"
chmod 0755 "$out_exe"
strip "$out_exe"
if [[ $platform == macos_arm64 ]]; then
  # Apple silicon runs signed code only: strip keeps the linker's ad hoc
  # signature valid; prove it.
  codesign --verify --strict "$out_exe"
fi

# Every library unit the executable's plan uses, with its version.
python3 - "$work/dist-release/cache/plan.json" > "$work/haskell-units.txt" <<'EOF'
import json, sys
plan = json.load(open(sys.argv[1]))
units = {u["id"]: u for u in plan["install-plan"]}
seen, todo = set(), [u["id"] for u in plan["install-plan"] if u.get("component-name") == "exe:himitsu-bako"]
while todo:
    i = todo.pop()
    if i in seen:
        continue
    seen.add(i)
    u = units[i]
    deps = list(u.get("depends", []))
    for c in u.get("components", {}).values():
        deps += c.get("depends", [])
    todo += [d for d in deps if d in units]
for i in sorted(seen):
    u = units[i]
    if u["type"] == "pre-existing":
        print(u["pkg-name"], u["pkg-version"])
EOF
[[ -s $work/haskell-units.txt ]] || die "no library units found in the build plan"
log "Haskell libraries linked: $(tr '\n' ' ' < "$work/haskell-units.txt")"

# ---------------------------------------------------------------- licences
docdir=$(find "$ghc_prefix/share/doc" -maxdepth 1 -type d -name "*-ghc-$GHC_VERSION" | head -n 1)
[[ -n $docdir ]] || die "no library documentation directory in $ghc_prefix/share/doc"
hs_lic=$license_dir/haskell
mkdir -p "$hs_lic"
while read -r name version; do
  [[ $name == rts ]] && continue
  f=$docdir/$name-$version/LICENSE
  [[ -f $f ]] || die "no licence file for $name-$version at $f"
  cp "$f" "$hs_lic/$name-$version.LICENSE"
done < "$work/haskell-units.txt"
# The compiler's licence covers its runtime system, linked into every program.
cp "$docdir/ghc-$GHC_VERSION/LICENSE" "$hs_lic/ghc-$GHC_VERSION-runtime.LICENSE"
cp "$source_dir/LICENSE" "$license_dir/himitsu-bako.LICENSE"
cp "$work/haskell-units.txt" "$license_dir/haskell/LIBRARIES.txt"
# Where the runtime system carries its own copy of libffi (GHC's Linux
# distributions: the library Cffi), that copy's licence too.
rts_libs=$("$ghc_prefix/bin/ghc-pkg-$GHC_VERSION" field rts hs-libraries --simple-output | tr '\n' ' ')
log "runtime system libraries: $rts_libs"
case " $rts_libs " in
  *" Cffi "*)
    fetch_notices "$GHC_LIBFFI_NOTICES" "$license_dir/libffi-ghc"
    notice "libffi (in GHC's runtime system)" "$GHC_LIBFFI_VERSION" "MIT" \
      "GHC $GHC_VERSION's own copy (libffi-tarballs); licence in licenses/libffi-ghc"
    ;;
esac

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
