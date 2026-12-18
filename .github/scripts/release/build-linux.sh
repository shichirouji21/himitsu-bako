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
# and hands every file to OWNER (uid:gid of the runner's user).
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
  meson wayland-dev wayland-static wayland-protocols \
  > "$work/apk-add.log" 2>&1 || { tail -n 40 "$work/apk-add.log" >&2; die "apk add failed"; }

libexec=$stage/libexec/himitsu-bako
tools=$libexec/tools
lic=$stage/licenses
mkdir -p "$tools" "$lic/sources" "$work/build" "$work/traces"
export NOTICE_FILE=$lic/COMPONENTS.tsv

# A writable copy of the source tree (the mount is read-only).
rm -rf "$work/linux-source"
cp -a "$source_in" "$work/linux-source"

# ---------------------------------------------------------------- the program
bash "$here/build-haskell.sh" "$work/linux-source" "$work/haskell" "$platform" "$libexec/himitsu-bako" "$lic"

# The C libraries the program links: what GHC's packages (the runtime system
# among them) name as extra libraries, found where the linker finds them.
ghc_pkg=$work/haskell/ghc/bin/ghc-pkg-$GHC_VERSION
: > "$work/traces/himitsu-bako.archives"
for name in rts $(cut -d' ' -f1 "$work/haskell/haskell-units.txt"); do
  libdirs=$("$ghc_pkg" field "$name" library-dirs --simple-output 2> /dev/null || true)
  for l in $("$ghc_pkg" field "$name" extra-libraries --simple-output 2> /dev/null || true); do
    for d in $libdirs /usr/lib /lib; do
      if [[ -f $d/lib$l.a ]]; then echo "$d/lib$l.a" >> "$work/traces/himitsu-bako.archives"; break; fi
    done
  done
done
echo /usr/lib/libc.a >> "$work/traces/himitsu-bako.archives"
gcc_dir=$(dirname "$(gcc -print-libgcc-file-name)")
echo "$gcc_dir/libgcc.a" >> "$work/traces/himitsu-bako.archives"
[[ -f $gcc_dir/libgcc_eh.a ]] && echo "$gcc_dir/libgcc_eh.a" >> "$work/traces/himitsu-bako.archives"
log "runtime system: $("$ghc_pkg" field rts extra-libraries,hs-libraries --simple-output | tr '\n' ' ')"
log "C archives of the program: $(sort -u "$work/traces/himitsu-bako.archives" | tr '\n' ' ')"

# ---------------------------------------------------------------- X11 libraries
xprefix=$work/xprefix
export PKG_CONFIG_PATH=$xprefix/lib/pkgconfig
build_xlib() { # name version url sha256 [configure args]
  local name=$1 version=$2 url=$3 sha=$4
  shift 4
  fetch "$url" "$sha" "$work/downloads/$name-$version.tar.xz"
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
  notice "$name" "$version" "MIT" "$url"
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
  make xclip LDFLAGS="-static -L$xprefix/lib -Wl,--trace $xlibs" > make.log 2>&1 \
    || { tail -n 60 make.log >&2; exit 1; }
)
grep -oE '/[^ ()]+\.a' "$work/build/xclip/make.log" | sort -u > "$work/traces/xclip.archives"
install -m 0755 "$work/build/xclip/xclip" "$tools/xclip"
notice xclip "$XCLIP_VERSION" "GPL-2.0-or-later" "$XCLIP_GIT ($XCLIP_TAG, $XCLIP_COMMIT); source in licenses/sources/xclip"

# ---------------------------------------------------------------- wl-clipboard
git_source "$work/build/wl-clipboard" "$WL_CLIPBOARD_GIT" "$WL_CLIPBOARD_TAG" "$WL_CLIPBOARD_COMMIT"
mkdir -p "$lic/wl-clipboard" "$lic/sources/wl-clipboard"
git -C "$work/build/wl-clipboard" archive --format=tar.gz --prefix="wl-clipboard-$WL_CLIPBOARD_VERSION/" \
  -o "$lic/sources/wl-clipboard/wl-clipboard-$WL_CLIPBOARD_VERSION.tar.gz" HEAD
cp "$work/build/wl-clipboard/COPYING" "$lic/wl-clipboard/COPYING"
log "building wl-clipboard $WL_CLIPBOARD_VERSION (static)"
(
  cd "$work/build/wl-clipboard"
  meson setup build --buildtype=release --prefer-static -Ddefault_library=static \
    -Dc_link_args="-static -Wl,--trace" -Dzshcompletiondir=no -Dfishcompletiondir=no \
    > meson-setup.log 2>&1 || { tail -n 60 meson-setup.log >&2; exit 1; }
  meson compile -C build -v > meson-compile.log 2>&1 || { tail -n 60 meson-compile.log >&2; exit 1; }
)
grep -oE '/[^ ()]+\.a' "$work/build/wl-clipboard/meson-compile.log" | sort -u > "$work/traces/wl-clipboard.archives"
install -m 0755 "$work/build/wl-clipboard/build/src/wl-copy" "$tools/wl-copy"
install -m 0755 "$work/build/wl-clipboard/build/src/wl-paste" "$tools/wl-paste"
notice wl-clipboard "$WL_CLIPBOARD_VERSION" "GPL-3.0-or-later" "$WL_CLIPBOARD_GIT ($WL_CLIPBOARD_TAG, $WL_CLIPBOARD_COMMIT); source in licenses/sources/wl-clipboard"

strip "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"
for f in "$libexec/himitsu-bako" "$tools/xclip" "$tools/wl-copy" "$tools/wl-paste"; do
  if readelf -lW "$f" | grep -q 'INTERP' || readelf -dW "$f" | grep -q 'NEEDED'; then
    die "$f is not a static executable"
  fi
  log "static: $(file -b "$f")"
done


# ---------------------------------------------------------------- Alpine libraries
# Each static archive that went into an executable belongs to an Alpine
# package. Its licence texts come from that package's upstream source as the
# package's build recipe names and checksums it (the APKBUILD at the aports
# commit the installed package was built from); for copyleft packages the
# source and Alpine's patches are shipped as well.
archives_of() { # trace-file: the static archives it names, as real paths
  local a
  for a in $(sort -u "$1"); do
    [[ -f $a ]] || continue
    a=$(realpath "$a")
    case $a in
      "$xprefix"/* | /usr/* | /lib/*) echo "$a" ;;
      "$work"/linux-source/* | "$work"/build/*) ;; # the tools' own objects
      *) die "a linked archive no licence is collected for: $a" ;;
    esac
  done | sort -u
}
for t in "$work"/traces/*.archives; do
  archives_of "$t" > "${t%.archives}.linked"
done
cat "$work"/traces/*.linked | grep -v "^$xprefix/" | sort -u > "$work/traces/system.archives" || true
[[ -s $work/traces/system.archives ]] || die "no system archives found in the link traces"
: > "$work/traces/origins"
while read -r archive; do
  pkg=$(apk info --who-owns "$archive" 2>/dev/null | sed -n 's/.* is owned by \(.*\)$/\1/p')
  [[ -n $pkg ]] || die "no Alpine package owns $archive"
  python3 - "$pkg" >> "$work/traces/origins" <<'EOF'
import sys
want = sys.argv[1]
for block in open("/lib/apk/db/installed").read().split("\n\n"):
    f = {}
    for line in block.splitlines():
        if len(line) > 2 and line[1] == ":":
            f.setdefault(line[0], line[2:])
    if f.get("P") and want == "%s-%s" % (f["P"], f["V"]):
        print("%s %s %s" % (f["o"], f["V"], f["c"]))
        break
else:
    sys.exit("not installed: " + want)
EOF
done < "$work/traces/system.archives"
sort -u "$work/traces/origins" > "$work/traces/origins.sorted"
log "Alpine packages linked in: $(cut -d' ' -f1 "$work/traces/origins.sorted" | tr '\n' ' ')"

distfiles=https://distfiles.alpinelinux.org/distfiles/v$(cut -d. -f1,2 /etc/alpine-release)
# download DEST CHECK URL...: the first URL whose content passes CHECK
# ("recipe": an APKBUILD; otherwise a SHA-512). Some servers answer a robot
# check with a page instead of the file: such an answer counts as a miss.
download() {
  local dest=$1 check=$2 u round
  shift 2
  for round in 1 2 3; do
    for u in "$@"; do
      rm -f "$dest"
      curl -fsSL --retry 3 --retry-all-errors --retry-delay 5 --connect-timeout 30 -o "$dest" "$u" 2> /dev/null || continue
      if [[ $check == recipe ]]; then
        grep -q '^pkgname=' "$dest" && ! grep -qi '<html' "$dest" && return 0
      else
        [[ $(sha512sum "$dest" | cut -d' ' -f1) == "$check" ]] && return 0
      fi
      log "unexpected content from $u (round $round)"
    done
    sleep $((round * 10))
  done
  rm -f "$dest"
  return 1
}
# A file of aports at a commit: Alpine's cgit, its GitLab, or the GitHub mirror.
aports_get() { # dest check commit path
  download "$1" "$2" "https://git.alpinelinux.org/aports/plain/$4?id=$3" \
    "https://gitlab.alpinelinux.org/alpine/aports/-/raw/$3/$4" \
    "https://raw.githubusercontent.com/alpinelinux/aports/$3/$4"
}
while read -r origin version commit; do
  if [[ $origin == gcc ]]; then
    fetch_notices "$GCC_RUNTIME_NOTICES" "$lic/libgcc"
    notice libgcc "$version" "GPL-3.0-or-later WITH GCC-exception-3.1" "Alpine gcc $version"
    continue
  fi
  dir=$work/aports/$origin
  mkdir -p "$dir"
  repo=
  for r in main community; do
    if aports_get "$dir/APKBUILD" recipe "$commit" "$r/$origin/APKBUILD"; then repo=$r; break; fi
  done
  [[ -n $repo ]] || die "no APKBUILD for $origin at aports $commit"
  # The recipe is a shell fragment; abuild reads it the same way.
  # shellcheck disable=SC2034,SC2154,SC1090
  (
    set +eu
    CARCH=$(apk --print-arch) CBUILD=$(uname -m)-alpine-linux-musl CHOST=$(uname -m)-alpine-linux-musl
    CTARGET=$CHOST srcdir=/nonexistent startdir=/nonexistent
    . "$dir/APKBUILD" > /dev/null 2>&1
    printf 'VERSION %s-r%s\n' "$pkgver" "$pkgrel"
    printf 'LICENSE %s\n' "$license"
    for s in $source; do printf 'SOURCE %s\n' "$s"; done
    printf '%s\n' "$sha512sums" | sed -n 's/^\([0-9a-f]\{128\}\)  *\(.*\)$/SHA512 \1 \2/p'
  ) > "$dir/recipe.txt"
  got_version=$(sed -n 's/^VERSION //p' "$dir/recipe.txt")
  [[ $got_version == "$version" ]] || die "$origin: APKBUILD at $commit is $got_version, installed $version"
  spdx=$(sed -n 's/^LICENSE //p' "$dir/recipe.txt")
  copyleft=no
  case $spdx in *GPL*) copyleft=yes ;; esac
  upstream=
  while read -r kind entry; do
    [[ $kind == SOURCE ]] || continue
    name=${entry%%::*}
    url=${entry#*::}
    [[ $entry == *::* ]] || name=${entry##*/}
    remote=no
    case $url in *://*) remote=yes ;; esac
    # The upstream tarball always (licence texts); the rest only for copyleft.
    if [[ $remote == yes && -z $upstream ]]; then
      upstream=$url
    elif [[ $copyleft == no ]]; then
      continue
    fi
    sha512=$(awk -v n="$name" '$1 == "SHA512" && $3 == n { print $2 }' "$dir/recipe.txt")
    [[ -n $sha512 ]] || die "$origin: no checksum for $name"
    if [[ $remote == yes ]]; then
      download "$dir/$name" "$sha512" "$distfiles/$name" "$url" || die "$origin: no verified download of $name"
    else
      aports_get "$dir/$name" "$sha512" "$commit" "$repo/$origin/$name" || die "$origin: no verified $name in aports"
    fi
    if [[ $url == "$upstream" ]]; then
      rm -rf "$dir/unpacked"
      mkdir -p "$dir/unpacked"
      tar -xf "$dir/$name" -C "$dir/unpacked"
      top=$(find "$dir/unpacked" -mindepth 1 -maxdepth 1 -type d | head -n 1)
      [[ -n $top ]] || die "$origin: $name has no top directory"
      found=$(cd "$top" && find . -maxdepth 3 -type f \( -name 'COPYING*' -o -name 'LICENSE*' \
        -o -name 'LICENCE*' -o -name 'COPYRIGHT*' -o -name 'README.licensing' \) | sed 's|^\./||' | sort)
      [[ -n $found ]] || die "$origin: no licence file in $name"
      while read -r f; do
        mkdir -p "$lic/$origin/$(dirname "$f")"
        cp "$top/$f" "$lic/$origin/$f"
      done <<< "$found"
    fi
    if [[ $copyleft == yes ]]; then
      mkdir -p "$lic/sources/$origin"
      cp "$dir/$name" "$lic/sources/$origin/$name"
    fi
  done < "$dir/recipe.txt"
  [[ -n $upstream ]] || die "$origin: no upstream source in its APKBUILD"
  where="Alpine $origin $version (aports $commit)"
  [[ $copyleft == yes ]] && where="$where; source and Alpine's patches in licenses/sources/$origin"
  notice "$origin" "$version" "$spdx" "$where"
done < "$work/traces/origins.sorted"

# Which archives went into which executable, and the build container's packages.
for t in "$work"/traces/*.linked; do
  sed "s|^$xprefix/|(built here) |" "$t" > "$lic/linked-$(basename "$t" .linked).txt"
done
apk info -v 2> /dev/null | sort > "$lic/build-container-packages.txt"
chown -R "$owner" "$stage"
log "Linux build done"
