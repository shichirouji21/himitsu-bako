#!/usr/bin/env bash
# The Linux half of the packaging, run as root inside the pinned Alpine
# container (musl): everything compiled here is linked statically.
#
#   build-linux.sh SOURCE_DIR STAGE_DIR WORK_DIR PLATFORM OWNER
#
# Produces in STAGE_DIR:
#   libexec/himitsu-bako/himitsu-bako           (the program)
#   libexec/himitsu-bako/tools/{wl-copy,wl-paste,xclip}
#   licenses/...                                 (texts, and the sources the
#                                                 copyleft licences ask for)
# and hands every file in it to OWNER (uid:gid of the runner's user). WORK_DIR
# is this container's own: what it leaves there belongs to root, so nothing
# outside the container writes to it.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=pins.sh
. "$here/pins.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 5 ]] || die "usage: build-linux.sh SOURCE_DIR STAGE_DIR WORK_DIR PLATFORM OWNER"
source_in=$1
stage=$2
work=$3
platform=$4
owner=$5
[[ -f /etc/alpine-release ]] || die "build-linux.sh runs inside the Alpine build container"
[[ $(host_platform) == "$platform" ]] || die "container is $(host_platform), asked for $platform"

log "Alpine $(cat /etc/alpine-release), $(uname -m)"
apk add --no-cache \
  bash curl git tar xz file binutils build-base python3 \
  gmp-dev gmp-static libffi-dev ncurses-dev \
  autoconf automake libtool pkgconf util-macros xorgproto xtrans \
  libx11-dev libx11-static libxcb-dev libxcb-static libxdmcp-dev \
  libxmu-dev libxext-dev libxext-static libsm-dev libice-dev libice-static \
  libbsd-dev libbsd-static libmd-dev util-linux-dev util-linux-static \
  meson wayland-dev wayland-static wayland-protocols abuild \
  > "$work/apk-add.log" 2>&1 || { tail -n 40 "$work/apk-add.log" >&2; die "apk add failed"; }

libexec=$stage/libexec/himitsu-bako
tools=$libexec/tools
lic=$stage/licenses
maps=$work/maps
# Objects that the compiler makes for itself lie in the build directory, like the others.
export TMPDIR=$work/build/tmp
mkdir -p "$tools" "$lic/sources" "$TMPDIR" "$maps"
export LICENCE_DIR=$lic

# A writable copy of the source tree (the mount is read-only).
rm -rf "$work/linux-source"
cp -a "$source_in" "$work/linux-source"

# ---------------------------------------------------------------- the program
# Every link below writes a map of what went into the executable to $maps.
bash "$here/build-haskell.sh" "$work/linux-source" "$work/haskell" "$platform" "$libexec/himitsu-bako" "$maps/himitsu-bako.map"

# ---------------------------------------------------------------- X11 libraries
xprefix=$work/xprefix
export PKG_CONFIG_PATH=$xprefix/lib/pkgconfig
build_xlib() { # name version url sha256 [configure args]
  local name=$1 version=$2 url=$3 sha=$4
  shift 4
  fetch "$url $XORG_MIRROR/$name-$version.tar.xz" "$sha" "$work/downloads/$name-$version.tar.xz"
  rm -rf "$work/build/$name-$version"
  tar -xJf "$work/downloads/$name-$version.tar.xz" -C "$work/build"
  log "building $name $version (static)"
  (
    cd "$work/build/$name-$version"
    ./configure --prefix="$xprefix" --enable-static --disable-shared --disable-dependency-tracking "$@" \
      > configure.log 2>&1 || { tail -n 40 configure.log >&2; exit 1; }
    make -j"$(nproc)" > make.log 2>&1 || { tail -n 40 make.log >&2; exit 1; }
    make install > install.log 2>&1
  )
  mkdir -p "$lic/$name"
  cp "$work/build/$name-$version/COPYING" "$lic/$name/COPYING"
  mkdir -p "$lic/sources/$name"
  cp "$work/downloads/$name-$version.tar.xz" "$lic/sources/$name/"
  notice "$name" "$version" "MIT" "$url" "$name"
}
reviewed LIBXAU_SHA256
build_xlib libXau "$LIBXAU_VERSION" "$LIBXAU_URL" "$LIBXAU_SHA256"
# libXt's compiled-in data paths are the usual system ones (as in Alpine's own
# build), not this build directory.
xt_search=
for d in /etc /usr/share /usr/lib; do
  for p in '%L/%T/%N%C%S' '%l/%T/%N%C%S' '%T/%N%C%S' '%L/%T/%N%S' '%l/%T/%N%S' '%T/%N%S'; do
    xt_search=${xt_search:+$xt_search:}$d/X11/$p
  done
done
reviewed LIBXT_SHA256
build_xlib libXt "$LIBXT_VERSION" "$LIBXT_URL" "$LIBXT_SHA256" --disable-specs --without-xmlto --without-fop \
  --without-xsltproc --sysconfdir=/etc --datadir=/usr/share --with-appdefaultdir=/usr/share/X11/app-defaults \
  --with-xfile-search-path="$xt_search"

# ---------------------------------------------------------------- xclip
git_source() { # dir url tag commit
  rm -rf "$1"
  git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$3" "$2" "$1"
  [[ $(git -C "$1" rev-parse HEAD) == "$4" ]] || die "$2 $3 is not commit $4"
}
reviewed XCLIP_COMMIT
git_source "$work/build/xclip" "$XCLIP_GIT" "$XCLIP_TAG" "$XCLIP_COMMIT"
mkdir -p "$lic/xclip" "$lic/sources/xclip"
git -C "$work/build/xclip" archive --format=tar.gz --prefix="xclip-$XCLIP_VERSION/" -o "$lic/sources/xclip/xclip-$XCLIP_VERSION.tar.gz" HEAD
cp "$work/build/xclip/COPYING" "$lic/xclip/COPYING"
log "building xclip $XCLIP_VERSION (static)"
(
  cd "$work/build/xclip"
  autoreconf -fi > autoreconf.log 2>&1 || { tail -n 40 autoreconf.log >&2; exit 1; }
  ./configure CPPFLAGS="-I$xprefix/include" LDFLAGS="-L$xprefix/lib" > configure.log 2>&1 \
    || { tail -n 40 configure.log >&2; exit 1; }
  xlibs=$(pkg-config --static --libs xmu xt x11)
  make xclip LDFLAGS="-static -L$xprefix/lib -Wl,-Map=$maps/xclip.map $xlibs" > make.log 2>&1 \
    || { tail -n 60 make.log >&2; exit 1; }
)
install -m 0755 "$work/build/xclip/xclip" "$tools/xclip"
notice xclip "$XCLIP_VERSION" "GPL-2.0-or-later" "$XCLIP_GIT ($XCLIP_TAG, $XCLIP_COMMIT); source in licenses/sources/xclip" xclip

# ---------------------------------------------------------------- wl-clipboard
reviewed WL_CLIPBOARD_COMMIT
git_source "$work/build/wl-clipboard" "$WL_CLIPBOARD_GIT" "$WL_CLIPBOARD_TAG" "$WL_CLIPBOARD_COMMIT"
mkdir -p "$lic/wl-clipboard" "$lic/sources/wl-clipboard"
git -C "$work/build/wl-clipboard" archive --format=tar.gz --prefix="wl-clipboard-$WL_CLIPBOARD_VERSION/" \
  -o "$lic/sources/wl-clipboard/wl-clipboard-$WL_CLIPBOARD_VERSION.tar.gz" HEAD
cp "$work/build/wl-clipboard/COPYING" "$lic/wl-clipboard/COPYING"
log "building wl-clipboard $WL_CLIPBOARD_VERSION (static)"
(
  cd "$work/build/wl-clipboard"
  meson setup build --buildtype=release --prefer-static -Ddefault_library=static \
    -Dc_link_args="-static -Wl,-Map=$maps/" -Dzshcompletiondir=no -Dfishcompletiondir=no \
    > meson-setup.log 2>&1 || { tail -n 60 meson-setup.log >&2; exit 1; }
  meson compile -C build -v > meson-compile.log 2>&1 || { tail -n 60 meson-compile.log >&2; exit 1; }
)
install -m 0755 "$work/build/wl-clipboard/build/src/wl-copy" "$tools/wl-copy"
install -m 0755 "$work/build/wl-clipboard/build/src/wl-paste" "$tools/wl-paste"
notice wl-clipboard "$WL_CLIPBOARD_VERSION" "GPL-3.0-or-later" "$WL_CLIPBOARD_GIT ($WL_CLIPBOARD_TAG, $WL_CLIPBOARD_COMMIT); source in licenses/sources/wl-clipboard" wl-clipboard

strip "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"
for f in "$libexec/himitsu-bako" "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"; do
  if readelf -lW "$f" | grep 'INTERP' || readelf -dW "$f" | grep 'NEEDED'; then
    die "$f is not a static executable"
  fi
  log "static: $(file -b "$f")"
done

# ---------------------------------------------------------------- what is inside, and its notices
# Who owns each file a link may have taken: this build, GHC, or an Alpine package, named by the
# package it was built from (its origin). gcc's part of an executable is its runtime library. What counts
# as this build's own ("-") is named file by file, so that a library which one of the tools builds
# along the way is not taken for it.
apk_files=$work/apk-files.tsv # path, origin, version, aports commit, licence
awk -F: -v OFS='\t' '
  { value = substr($0, 3) }
  $1 == "P" { dir = "" } $1 == "V" { version = value } $1 == "L" { licence = value }
  $1 == "o" { origin = value } $1 == "c" { commit = value } $1 == "F" { dir = value }
  $1 == "R" && (value ~ /\.(a|o|xml)$/ || value == "transport.c" || value == "keysymdef.h") { print "/" dir "/" value, origin, version, commit, licence }
' /lib/apk/db/installed > "$apk_files"
wl_build=$work/build/wl-clipboard/build
{
  printf '%s\t-\t-\n' "$TMPDIR/" "$work/build/xclip/"{xclip,xclib,xcprint}.o \
    "$wl_build/src/libwl-clipboard.a" "$wl_build/src/wl-copy.p/wl-copy.c.o" "$wl_build/src/wl-paste.p/wl-paste.c.o"
  printf '%s\tlibXau\t%s\n' "$xprefix/lib/libXau.a" "$LIBXAU_VERSION"
  printf '%s\tlibXt\t%s\n' "$xprefix/lib/libXt.a" "$LIBXT_VERSION"
  cat "$work/haskell/owners.tsv"
  awk -F'\t' -v OFS='\t' '{ print $1, ($2 == "gcc" ? "libgcc" : $2), $3 }' "$apk_files"
} > "$work/owners.tsv"
# wl-clipboard's build also makes libraries of code that it generates from protocol descriptions, the
# system's and some in its own source. The linker does not see where that came from; the build's log names
# the description of each library.
python3 "$here/components.py" descriptions --log "$work/build/wl-clipboard/meson-compile.log" --build "$wl_build" \
  --packages "$work/owners.tsv" --version "wl-clipboard-$WL_CLIPBOARD_VERSION" \
  --reviewed <(sed '/^$/d' <<< "$WL_CLIPBOARD_DESCRIPTIONS" | awk -F'|' -v OFS='\t' '{ print $1, $2 }') > "$work/descriptions.tsv" \
  || die "cannot tell where the generated code of wl-clipboard comes from"
cat "$work/descriptions.tsv" >> "$work/owners.tsv"
observe() { # EXECUTABLE [the directory it was linked in, for the paths that its map names relative to it]
  python3 "$here/components.py" observe-map --executable "$1" --map "$maps/$1.map" --owners "$work/owners.tsv" \
    ${2:+--directory "$2"} >> "$lic/OBSERVED.tsv" || die "cannot tell what is inside $1"
}
observe himitsu-bako
observe xclip "$work/build/xclip"
observe wl-copy "$wl_build"
observe wl-paste "$wl_build"
# Works of other projects inside the libraries of the tools (pins.sh). A package has its own version, any other work
# that of the library it is in.
library_works() { sed '/^$/d' <<< "$LIBRARY_WORKS"; }
library_works | awk -F'|' -v OFS='\t' -v db="$apk_files" '
  BEGIN { while ((getline line < db) > 0) { split(line, f, "\t"); n = split(f[1], p, "/"); version[f[2]] = f[3]; library[p[n]] = f[2] "-" f[3] } }
  $3 != "-" { print $1, $2, "any", "", $3, ($4 == "package" ? version[$3] : library[$1 ".a"]) }' > "$work/library-works.tsv"
! awk -F'\t' '$6 == ""' "$work/library-works.tsv" | grep . || die "no version for a work inside a library (LIBRARY_WORKS in pins.sh)"
for exe in xclip wl-copy wl-paste; do
  python3 "$here/components.py" observe-inner --executable "$exe" --map "$maps/$exe.map" --platform "$platform" \
    --reviewed "$work/library-works.tsv" >> "$lic/OBSERVED.tsv" || die "cannot tell what is inside the libraries of $exe"
done
while IFS='|' read -r file component licence origin lines; do
  # The tools are under the GPL: the description, as the source of the generated code, goes with them.
  mkdir -p "$lic/sources/$component"
  cp "$work/build/wl-clipboard/src/protocol/$file" "$lic/sources/$component/"
  place=wl-clipboard
  if [[ -n $lines ]]; then
    place=$component
    notice_text "$work/build/wl-clipboard/src/protocol/$file" "$lines" "$lic/$component/LICENSE"
  fi
  notice "$component" "wl-clipboard-$WL_CLIPBOARD_VERSION" "$licence" \
    "$origin; copied by wl-clipboard (src/protocol/$file); the description is in licenses/sources/$component" "$place"
done < <(sed '/^$/d' <<< "$WL_CLIPBOARD_DESCRIPTIONS")
printf 'xclip\txclip\t%s\nwl-copy\twl-clipboard\t%s\nwl-paste\twl-clipboard\t%s\n' \
  "$XCLIP_VERSION" "$WL_CLIPBOARD_VERSION" "$WL_CLIPBOARD_VERSION" >> "$lic/OBSERVED.tsv"

haskell_notices "$work/haskell/ghc"
ghc_carried "$work/haskell/downloads" "$work/ghc-carried"
inner_notices "$maps/himitsu-bako.map" "$platform" "$work/ghc-carried/source"
mkdir -p "$lic/libffi-ghc"
cp "$work/ghc-carried/libffi-tarballs/LICENSE" "$lic/libffi-ghc/"
notices_in_source "libffi $GHC_LIBFFI_VERSION, as GHC brings it along" "libffi-$GHC_LIBFFI_VERSION.tar.gz in GHC's $GHC_SOURCE_ASSET" \
  "$lic/libffi-ghc" "$work/ghc-carried/libffi-tarballs/libffi-$GHC_LIBFFI_VERSION.tar.gz"
notice libffi-ghc "$GHC_LIBFFI_VERSION" "MIT" "libffi as GHC $GHC_VERSION's runtime system brings it along" libffi-ghc

# The recipe of an Alpine package is read from Alpine's own repository at the commit the package
# was built from; git checks every object against that commit. abuild, Alpine's build tool, then
# fetches the sources the recipe names and checks them against the recipe's checksums.
# Alpine keeps a copy of every source file; abuild asks there first and the original server second.
printf 'DISTFILES_MIRROR=https://distfiles.alpinelinux.org/distfiles/v%s\n' "$(cut -d. -f1,2 /etc/alpine-release)" >> /etc/abuild.conf
aports=$work/aports.git
git init --quiet --bare "$aports"
git -C "$aports" remote add mirror https://github.com/alpinelinux/aports.git
git -C "$aports" remote add alpine https://gitlab.alpinelinux.org/alpine/aports.git
collect_alpine() { # origin version commit licence
  local origin=$1 version=$2 commit=$3 licence=$4 remote section dir=$work/recipes/$1 packages top f where inside
  for remote in mirror alpine; do
    git -C "$aports" fetch --quiet --depth 1 --filter=tree:0 "$remote" "$commit" && break
  done
  for section in main community; do
    git -C "$aports" cat-file -e "$commit:$section/$origin/APKBUILD" 2> /dev/null && break
  done
  mkdir -p "$dir" "$work/distfiles/$origin"
  git -C "$aports" archive "$commit:$section/$origin" | tar -x -C "$dir"
  (cd "$dir" && SRCDEST=$work/distfiles/$origin abuild -F unpack) > "$dir.log" 2>&1 \
    || { tail -n 40 "$dir.log" >&2; die "$origin: abuild could not fetch and check its sources"; }
  packages=$(cd "$dir" && abuild -F listpkg 2> /dev/null)
  grep -qx "$origin-$version.apk" <<< "$packages" || die "$origin: the recipe at $commit is not that of $version"
  top=$(find "$dir/src" -mindepth 1 -maxdepth 1 -type d | head -n 1)
  while read -r f; do
    mkdir -p "$lic/$origin/$(dirname "$f")"
    cp "$top/$f" "$lic/$origin/$f"
  done < <(cd "$top" && find . -maxdepth 3 -type f \( -name 'COPYING*' -o -name 'LICENSE*' -o -name 'LICENCE*' \
    -o -name 'COPYRIGHT*' -o -name 'README.licensing' \) | sed 's|^\./||' | sort)
  where="Alpine $origin $version (aports $commit)"
  if source_owed "$origin"; then
    mkdir -p "$lic/sources/$origin/aports"
    cp "$work/distfiles/$origin"/* "$lic/sources/$origin/"
    git -C "$aports" archive "$commit:$section/$origin" | tar -x -C "$lic/sources/$origin/aports"
    where="$where; source, Alpine's patches and recipe in licenses/sources/$origin"
  fi
  # Inside a library that Alpine built, and Alpine does not say with which version of this.
  inside=$(library_works | awk -F'|' -v c="$origin" '$3 == c { text = text (text ? "; " : "") $6 } END { print text }')
  [[ -z $inside ]] || where="$inside. The version is the one installed for this build; Alpine may have built the library with an earlier one. $where"
  notice "$origin" "$version" "$licence" "$where" "$origin"
}
# Source goes with every library inside a GPL tool, and with GMP (LGPL).
source_owed() {
  [[ $1 == gmp ]] || awk -F'\t' -v c="$1" '$1 != "himitsu-bako" && $2 == c { found = 1 } END { exit !found }' "$lic/OBSERVED.tsv"
}
while IFS=$'\t' read -r -u 3 origin version commit licence; do
  if [[ $origin == gcc ]]; then
    [[ $version == "$GCC_RUNTIME_VERSION"-r* ]] || die "the pinned licence texts are gcc $GCC_RUNTIME_VERSION's, installed is $version"
    fetch_notices "$GCC_RUNTIME_NOTICES" "$lic/libgcc"
    notice libgcc "$version" "GPL-3.0-or-later WITH GCC-exception-3.1" "Alpine gcc $version" libgcc
  else
    collect_alpine "$origin" "$version" "$commit" "$licence"
  fi
done 3< <(awk -F'\t' -v OFS='\t' 'NR == FNR { inside[$2] = 1; next }
  (($2 == "gcc" ? "libgcc" : $2) in inside) { print $2, $3, $4, $5 }' "$lic/OBSERVED.tsv" "$apk_files" | sort -u)

# The works that are no package: what their file says of itself, and the file as their source.
while IFS=$'\t' read -r -u 3 library component version; do
  grep -q "^[^h][^$(printf '\t')]*$(printf '\t')$component$(printf '\t')$version\$" "$lic/OBSERVED.tsv" || continue
  IFS='|' read -r _ _ _ from licence what <<< "$(library_works | grep "^$library|.*|$component|")"
  [[ $from != package ]] || continue
  file=$(find "$work/recipes" -name "${from%%~*}" | head -n 1)
  mkdir -p "$lic/$component" "$lic/sources/$component"
  IFS='~' read -r -a words <<< "${from#*~}"
  python3 "$here/components.py" statement --file "$file" "${words[@]}" > "$lic/$component/LICENSE" || die "$component: no statement in $file"
  cp "$file" "$lic/sources/$component/"
  notice "$component" "$version" "$licence" "$what (${from%%~*}); the text is the statement in that file, which is in licenses/sources/$component" "$component"
done 3< <(cut -f1,5,6 "$work/library-works.tsv")

# Every object of a library in the tools was made from that library's own source, or an entry says from what.
{
  for dir in "$work"/recipes/*/; do printf '%s\t%s\n' "$(basename "$dir")" "$dir"; done
  printf '%s\t%s\n' libXau "$work/build/libXau-$LIBXAU_VERSION" libXt "$work/build/libXt-$LIBXT_VERSION"
} > "$work/trees.tsv"
for exe in xclip wl-copy wl-paste; do
  directory=$wl_build
  [[ $exe != xclip ]] || directory=$work/build/xclip
  python3 "$here/components.py" sources --executable "$exe" --map "$maps/$exe.map" --owners "$work/owners.tsv" --trees "$work/trees.tsv" \
    --reviewed <(library_works | awk -F'|' -v OFS='\t' '{ print $1, $2 }') || die "cannot tell what every object of the libraries in $exe was made from"
done

# The scripts that built the GPL tools belong to their source.
mkdir -p "$lic/sources/build-scripts"
cp "$here"/{build-linux.sh,build-haskell.sh,components.py,lib.sh,pins.sh} "$lic/sources/build-scripts/"
apk info -v 2> /dev/null | sort > "$lic/build-container-packages.txt"

# What the tools of this build wrote themselves, for whoever checks the notices.
rm -rf "$work/evidence" && mkdir -p "$work/evidence"
cp "$work/haskell/evidence"/* "$maps"/{himitsu-bako,wl-copy,wl-paste,xclip}.map "$work/evidence/"
cp /lib/apk/db/installed "$work/evidence/apk-installed.txt"
cp "$work/build/wl-clipboard/meson-compile.log" "$work/evidence/wl-clipboard-compile.log"
chmod -R a+rX "$work/evidence"
chown -R "$owner" "$stage"
log "Linux build done"
