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

# get_verified "URL [URL...]" SHA256 DEST: the first download, from the
# URLs in turn, whose content has the checksum.
# Some servers answer a robot check with a page instead of the file; such an
# answer counts as a miss and the next URL is asked.
get_verified() {
  local urls=$1 want=$2 dest=$3 url got
  mkdir -p "$(dirname "$dest")"
  for url in $urls; do
    http_get "$url" "$dest.part" || continue
    got=$(sha256_of "$dest.part")
    if [[ $got == "$want" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    log "checksum mismatch for $url: expected $want, got $got ($(wc -c < "$dest.part" | tr -d ' ') bytes)"
  done
  rm -f "$dest.part"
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
