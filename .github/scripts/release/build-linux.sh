#!/usr/bin/env bash
# The Linux half of the packaging, run as root inside the pinned Alpine
# container (musl): everything compiled here is linked statically.
#
#   build-linux.sh SOURCE_DIR STAGE_DIR WORK_DIR PLATFORM OWNER
#
# Produces in STAGE_DIR:
#   libexec/himitsu-bako/himitsu-bako           (the program)
#   libexec/himitsu-bako/tools/{wl-copy,wl-paste,xclip}
#   licenses/sources/...                         (the sources that the licences
#                                                 ask for; notices.py writes the rest)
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
# The image's own packages first: `apk add` leaves musl-utils at the image's version when it takes a newer musl.
apk upgrade --no-cache > "$work/apk-upgrade.log" 2>&1 || { tail -n 40 "$work/apk-upgrade.log" >&2; die "apk upgrade failed"; }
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
  mkdir -p "$lic/sources/$name"
  cp "$work/downloads/$name-$version.tar.xz" "$lic/sources/$name/"
}
build_xlib libXau "$LIBXAU_VERSION" "$LIBXAU_URL" "$LIBXAU_SHA256"
# libXt's compiled-in data paths are the usual system ones (as in Alpine's own
# build), not this build directory.
xt_search=
for d in /etc /usr/share /usr/lib; do
  for p in '%L/%T/%N%C%S' '%l/%T/%N%C%S' '%T/%N%C%S' '%L/%T/%N%S' '%l/%T/%N%S' '%T/%N%S'; do
    xt_search=${xt_search:+$xt_search:}$d/X11/$p
  done
done
build_xlib libXt "$LIBXT_VERSION" "$LIBXT_URL" "$LIBXT_SHA256" --disable-specs --without-xmlto --without-fop \
  --without-xsltproc --sysconfdir=/etc --datadir=/usr/share --with-appdefaultdir=/usr/share/X11/app-defaults \
  --with-xfile-search-path="$xt_search"

# ---------------------------------------------------------------- xclip
git_source() { # dir url tag commit
  rm -rf "$1"
  git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$3" "$2" "$1"
  [[ $(git -C "$1" rev-parse HEAD) == "$4" ]] || die "$2 $3 is not commit $4"
}
git_source "$work/build/xclip" "$XCLIP_GIT" "$XCLIP_TAG" "$XCLIP_COMMIT"
mkdir -p "$lic/sources/xclip"
git -C "$work/build/xclip" archive --format=tar.gz --prefix="xclip-$XCLIP_VERSION/" -o "$lic/sources/xclip/xclip-$XCLIP_VERSION.tar.gz" HEAD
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

# ---------------------------------------------------------------- wl-clipboard
git_source "$work/build/wl-clipboard" "$WL_CLIPBOARD_GIT" "$WL_CLIPBOARD_TAG" "$WL_CLIPBOARD_COMMIT"
mkdir -p "$lic/sources/wl-clipboard"
git -C "$work/build/wl-clipboard" archive --format=tar.gz --prefix="wl-clipboard-$WL_CLIPBOARD_VERSION/" \
  -o "$lic/sources/wl-clipboard/wl-clipboard-$WL_CLIPBOARD_VERSION.tar.gz" HEAD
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

strip "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"
for f in "$libexec/himitsu-bako" "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"; do
  if readelf -lW "$f" | grep 'INTERP' || readelf -dW "$f" | grep 'NEEDED'; then
    die "$f is not a static executable"
  fi
  log "static: $(file -b "$f")"
done

# ---------------------------------------------------------------- the sources that the licences ask for
# Which Alpine packages these are is in components.toml. The recipe of a package is read from Alpine's own repository at the
# commit the package was built from; git checks every object against that commit. abuild, Alpine's build tool, then
# fetches the sources the recipe names and checks them against the recipe's checksums.
# Alpine keeps a copy of every source file; abuild asks there first and the original server second.
printf 'DISTFILES_MIRROR=https://distfiles.alpinelinux.org/distfiles/v%s\n' "$(cut -d. -f1,2 /etc/alpine-release)" >> /etc/abuild.conf
aports=$work/aports.git
git init --quiet --bare "$aports"
git -C "$aports" remote add mirror https://github.com/alpinelinux/aports.git
git -C "$aports" remote add alpine https://gitlab.alpinelinux.org/alpine/aports.git
collect_alpine() { # origin version commit
  local origin=$1 version=$2 commit=$3 remote section dir=$work/recipes/$1 packages
  for remote in mirror alpine; do
    git -C "$aports" fetch --quiet --depth 1 --filter=tree:0 "$remote" "$commit" && break
  done
  for section in main community; do
    git -C "$aports" cat-file -e "$commit:$section/$origin/APKBUILD" 2> /dev/null && break
  done
  mkdir -p "$dir" "$work/distfiles/$origin" "$lic/sources/$origin/aports"
  git -C "$aports" archive "$commit:$section/$origin" | tar -x -C "$dir"
  (cd "$dir" && SRCDEST=$work/distfiles/$origin abuild -F unpack) > "$dir.log" 2>&1 \
    || { tail -n 40 "$dir.log" >&2; die "$origin: abuild could not fetch and check its sources"; }
  packages=$(cd "$dir" && abuild -F listpkg 2> /dev/null)
  grep -qx "$origin-$version.apk" <<< "$packages" || die "$origin: the recipe at $commit is not that of $version"
  cp "$work/distfiles/$origin"/* "$lic/sources/$origin/"
  git -C "$aports" archive "$commit:$section/$origin" | tar -x -C "$lic/sources/$origin/aports"
}
apk_packages=$work/apk-packages.tsv # origin, version, aports commit
awk -F: -v OFS='\t' '$1 == "P" { version = "" } $1 == "V" { version = substr($0, 3) } $1 == "o" { origin = substr($0, 3) }
  $1 == "c" { print origin, version, substr($0, 3) }' /lib/apk/db/installed | sort -u > "$apk_packages"
python3 "$here/record.py" alpine "$platform" > "$work/apk-wanted" || die "cannot read the record of components"
while read -r -u 3 origin; do
  line=$(awk -F'\t' -v o="$origin" '$1 == o' "$apk_packages")
  [[ $(grep -c . <<< "$line") == 1 ]] || die "Alpine's $origin is not installed in one version: $line"
  IFS=$'\t' read -r _ version commit <<< "$line"
  collect_alpine "$origin" "$version" "$commit"
done 3< "$work/apk-wanted"

# Every object of a library in the tools was made from that library's own source, or the record says from what. Who owns
# each file a link may have taken: this build, or an Alpine package, named by the package it was built from (its origin).
{
  printf '%s\t-\n' "$TMPDIR/" "$work/build/xclip/" "$work/build/wl-clipboard/build/"
  printf '%s\tlibXau\n' "$xprefix/lib/libXau.a"
  printf '%s\tlibXt\n' "$xprefix/lib/libXt.a"
  awk -F: -v OFS='\t' '{ value = substr($0, 3) } $1 == "o" { origin = value } $1 == "F" { dir = value }
    $1 == "R" && value ~ /\.a$/ { print "/" dir "/" value, (origin == "gcc" ? "libgcc" : origin) }' /lib/apk/db/installed
} > "$work/owners.tsv"
{
  for dir in "$work"/recipes/*/; do printf '%s\t%s\n' "$(basename "$dir")" "$dir"; done
  printf '%s\t%s\n' libXau "$work/build/libXau-$LIBXAU_VERSION" libXt "$work/build/libXt-$LIBXT_VERSION"
} > "$work/trees.tsv"
python3 "$here/record.py" objects > "$work/objects.tsv" || die "cannot read the record of components"
for exe in xclip wl-copy wl-paste; do
  python3 "$here/components.py" sources --executable "$exe" --map "$maps/$exe.map" --owners "$work/owners.tsv" --trees "$work/trees.tsv" \
    --reviewed "$work/objects.tsv" || die "cannot tell what every object of the libraries in $exe was made from"
done

apk info -v 2> /dev/null | sort > "$lic/build-container-packages.txt"

# What the tools of this build wrote themselves, for whoever checks the notices.
rm -rf "$work/evidence" && mkdir -p "$work/evidence"
cp "$work/haskell/evidence"/* "$maps"/{himitsu-bako,wl-copy,wl-paste,xclip}.map "$work/evidence/"
cp /lib/apk/db/installed "$work/evidence/apk-installed.txt"
cp "$work/build/wl-clipboard/meson-compile.log" "$work/evidence/wl-clipboard-compile.log"
chmod -R a+rX "$work/evidence"
chown -R "$owner" "$stage"
log "Linux build done"
