# shellcheck shell=bash
# Shared helpers of the release packaging scripts (sourced, bash 3.2 or later).

log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# The value of NAME_platform from pins.sh, for example: pin GHC_ASSET macos_arm64.
pin() {
  local var="$1_$2"
  [[ -n ${!var:-} ]] || die "no pin $var"
  printf '%s\n' "${!var}"
}

sha256_of() {
  if command -v sha256sum > /dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# http_get URL FILE: one download. curl itself repeats what a server or the
# network may answer differently a moment later (timeouts, refused connections,
# HTTP 408, 429 and 5xx). A file that cannot be written is this machine's fault:
# it ends the build at once, since neither another attempt nor another server
# changes it.
http_get() {
  local rc=0
  : > "$2" || die "cannot write $2 (owner of the directory: $(ls -ld "$(dirname "$2")"))"
  curl -fsSL --retry 3 --retry-connrefused --retry-delay 5 --connect-timeout 30 -o "$2" "$1" || rc=$?
  ((rc != 23)) || die "curl could not write $2 while fetching $1"
  ((rc == 0)) || log "download failed (curl exit status $rc): $1"
  return "$rc"
}

# get_verified "URL [URL...]" SHA256 DEST [b64]: the first download, from the
# URLs in turn, whose content has the checksum (with "b64" as it came or decoded).
# Some servers answer a robot check with a page instead of the file; such an
# answer counts as a miss and the next URL is asked.
get_verified() {
  local urls=$1 want=$2 dest=$3 enc=${4:-} url got
  mkdir -p "$(dirname "$dest")"
  for url in $urls; do
    http_get "$url" "$dest.part" || continue
    if [[ $enc == b64 && $(sha256_of "$dest.part") != "$want" ]] && base64 -d < "$dest.part" > "$dest.decoded" 2> /dev/null; then
      mv "$dest.decoded" "$dest.part"
    fi
    got=$(sha256_of "$dest.part")
    if [[ $got == "$want" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    log "checksum mismatch for $url: expected $want, got $got ($(wc -c < "$dest.part" | tr -d ' ') bytes)"
  done
  rm -f "$dest.part" "$dest.decoded"
  die "no verified download of $dest from: $urls"
}

# fetch "URL [URL...]" SHA256 DEST: download once, refuse any other content.
fetch() {
  local urls=$1 want=$2 dest=$3
  if [[ -f $dest ]] && [[ $(sha256_of "$dest") == "$want" ]]; then
    return 0
  fi
  log "fetching ${urls%% *}"
  get_verified "$urls" "$want" "$dest"
}

# fetch_notices LIST DIR: every "name|sha256|url [url...][|b64]" line of LIST
# into DIR/name ("b64": the server sends the file base64-encoded).
fetch_notices() {
  local list=$1 dir=$2 name sha urls enc
  mkdir -p "$dir"
  while IFS='|' read -r name sha urls enc; do
    [[ -n $name ]] || continue
    get_verified "$urls" "$sha" "$dir/$name" "${enc:-}"
  done <<< "$list"
}

# What an executable has inside is in LICENCE_DIR/OBSERVED.tsv (executable, component, version), and
# the notices are in LICENCE_DIR/COMPONENTS.tsv; components.py compares the two.
# notice COMPONENT VERSION LICENCE ORIGIN TEXT: one notice. TEXT is the file or directory in LICENCE_DIR
# that holds the licence text.
notice() {
  [[ $# -eq 5 ]] || die "notice $1: five arguments expected"
  printf '%s\t%s\t%s\t%s\t%s\n' "$@" >> "$LICENCE_DIR/COMPONENTS.tsv"
}

# upstream_notices TOOL: the texts and notices of UPSTREAM_NOTICES (pins.sh) for one bundled tool.
upstream_notices() {
  local tool component version licence sha url enc place
  while IFS='|' read -r -u 3 tool component version licence sha url enc; do
    [[ $tool == "$1" ]] || continue
    place=$tool/${component//\//-}-$version
    get_verified "$url" "$sha" "$LICENCE_DIR/$place/$(basename "${url%%\?*}")" "$enc"
    notice "$component" "$version" "$licence" "inside $tool (upstream executable)" "$place"
  done 3<<< "$UPSTREAM_NOTICES"
}

# haskell_notices GHC_PREFIX: the texts and notices of GHC's libraries inside the program, as
# observed (OBSERVED.tsv), from the documentation that GHC's distribution carries.
haskell_notices() {
  local docs exe component version text place
  docs=$(find "$1/share/doc" -maxdepth 1 -type d -name "*-ghc-$GHC_VERSION" | head -n 1)
  while IFS=$'\t' read -r -u 3 exe component version; do
    place=haskell/$component-$version
    text=$docs/$component-$version/LICENSE
    # The compiler's licence covers its runtime system.
    [[ $component != rts ]] || text=$docs/ghc-$GHC_VERSION/LICENSE
    [[ $exe == himitsu-bako && -f $text ]] || continue
    [[ " $REVIEWED_GHC_LIBRARIES " == *" $component "* ]] \
      || die "GHC's library $component was not read for the works of others inside it (REVIEWED_GHC_LIBRARIES in pins.sh)"
    mkdir -p "$LICENCE_DIR/$place"
    cp "$text" "$LICENCE_DIR/$place/LICENSE"
    notice "$component" "$version" "BSD-3-Clause" "comes with GHC $GHC_VERSION" "$place"
  done 3< "$LICENCE_DIR/OBSERVED.tsv"
}

# ghc_carried DOWNLOAD_DIR DEST: from GHC's source release its own copies of GMP and libffi, in
# DEST/gmp-tarballs and DEST/libffi-tarballs, and the files that INNER_WORKS (pins.sh) names, in DEST/source,
# with that libffi unpacked beside them.
ghc_carried() {
  local top=${GHC_SOURCE_ASSET%-src.tar.xz} text paths=()
  while IFS='|' read -r _ _ _ _ _ _ _ _ text; do
    [[ $text != ghc:* || $text == ghc:libffi-* ]] || paths+=("$top/$(cut -d: -f2 <<< "$text")")
  done <<< "$INNER_WORKS"
  fetch "$GHC_URL_BASE/$GHC_SOURCE_ASSET" "$GHC_SOURCE_SHA256" "$1/$GHC_SOURCE_ASSET"
  rm -rf "$2" && mkdir -p "$2"
  tar -xJf "$1/$GHC_SOURCE_ASSET" -C "$2" "$top/libraries/ghc-bignum/gmp/gmp-tarballs" "$top/libffi-tarballs" "${paths[@]}"
  mv "$2/$top/libraries/ghc-bignum/gmp/gmp-tarballs" "$2/$top/libffi-tarballs" "$2/"
  mv "$2/$top" "$2/source"
  tar -xzf "$2/libffi-tarballs/libffi-$GHC_LIBFFI_VERSION.tar.gz" -C "$2/source"
}

# reviewed PIN: the source that PIN names is the one that was read for the works of others inside it (pins.sh).
reviewed() {
  local was=REVIEWED_$1
  [[ ${!1:-none} == "${!was:-}" ]] || die "$1 is not the source that was read for the works of others inside it (REVIEWED_$1 in pins.sh)"
}

# notice_text FILE FIRST-LAST DEST: these lines of FILE as a licence text.
notice_text() {
  mkdir -p "$(dirname "$3")"
  sed -n "${2%-*},${2#*-}p" "$1" > "$3"
  grep -qiE 'copyright|public domain' "$3" || die "lines $2 of $1 hold no notice"
}

# notices_in_source NAME AUTHORITY DEST FILE...: the comments with a copyright line in these sources, as
# DEST/NOTICES-IN-SOURCE.txt.
notices_in_source() {
  local here name=$1 authority=$2 dest=$3
  here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  shift 3
  python3 "$here/components.py" extract --name "$name" --authority "$authority" --output "$dest/NOTICES-IN-SOURCE.txt" "$@" \
    || die "cannot read the notices in the source of $name"
}

# inner_notices MAP PLATFORM GHC_FILES: observations, texts and notices of the INNER_WORKS that are linked into
# the program. GHC_FILES is DEST/source of ghc_carried.
inner_notices() {
  local here component version licence origin text file lines dest
  here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  reviewed GHC_SOURCE_SHA256
  python3 "$here/components.py" observe-inner --executable himitsu-bako --map "$1" --platform "$2" \
    --reviewed <(sed '/^$/d' <<< "$INNER_WORKS" | awk -F'|' -v OFS='\t' '{ sub(/:.*/, "", $4); print $1, $2, $3, $4, $5, $6 }') > "$LICENCE_DIR/inner.tsv" \
    || die "the list of works inside GHC's libraries does not fit the program"
  while IFS='|' read -r -u 3 _ _ _ _ component version licence origin text; do
    grep -qxF "$(printf 'himitsu-bako\t%s\t%s' "$component" "$version")" "$LICENCE_DIR/inner.tsv" || continue
    dest=$LICENCE_DIR/$component/LICENSE
    if [[ $text == ghc:* ]]; then
      IFS=: read -r _ file lines <<< "$text"
      if [[ -n $lines ]]; then
        notice_text "$3/$file" "$lines" "$dest"
      else
        mkdir -p "$(dirname "$dest")"
        cp "$3/$file" "$dest"
      fi
    else
      get_verified "${text#* }" "${text%% *}" "$dest"
    fi
    notice "$component" "$version" "$licence" "$origin" "$component"
  done 3< <(sed '/^$/d' <<< "$INNER_WORKS")
  cat "$LICENCE_DIR/inner.tsv" >> "$LICENCE_DIR/OBSERVED.tsv"
  rm "$LICENCE_DIR/inner.tsv"
}

# release_platform OS ARCH: ends unless a release has an archive for this platform (release.py has the list).
release_platform() {
  python3 "$(dirname "${BASH_SOURCE[0]}")/release.py" platform "$1" "$2" || die "$1-$2 is not a platform of a release"
}

# The machine this runs on, in the archives' terms (macos_arm64, linux_x64, ...).
host_platform() {
  local os arch
  case $(uname -s) in
    Darwin) os=macos ;;
    Linux) os=linux ;;
    *) die "unsupported operating system $(uname -s)" ;;
  esac
  case $(uname -m) in
    arm64 | aarch64) arch=arm64 ;;
    x86_64 | amd64) arch=x64 ;;
    *) die "unsupported architecture $(uname -m)" ;;
  esac
  printf '%s_%s\n' "$os" "$arch"
}
