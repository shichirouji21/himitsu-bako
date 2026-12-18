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

# get_verified "URL [URL...]" SHA256 DEST [b64]: the first download, from any
# of the URLs, whose content has the checksum (decoded first with "b64").
# Some servers answer a robot check with a page instead of the file, so a
# wrong checksum is retried like a failed download, up to five rounds.
get_verified() {
  local urls=$1 want=$2 dest=$3 enc=${4:-} round url got
  mkdir -p "$(dirname "$dest")"
  for round in 1 2 3 4 5; do
    for url in $urls; do
      rm -f "$dest.part"
      if curl -fsSL --retry 3 --retry-all-errors --retry-delay 5 --connect-timeout 30 -o "$dest.part" "$url"; then
        if [[ $enc == b64 ]]; then
          base64 -d < "$dest.part" > "$dest.decoded" 2> /dev/null && mv "$dest.decoded" "$dest.part"
        fi
        got=$(sha256_of "$dest.part")
        if [[ $got == "$want" ]]; then
          mv "$dest.part" "$dest"
          return 0
        fi
        log "checksum mismatch for $url (round $round): expected $want, got $got"
      else
        log "download failed: $url (round $round)"
      fi
    done
    sleep $((round * 10))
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

# notice COMPONENT VERSION LICENSE SOURCE: one line of licenses/COMPONENTS.tsv.
notice() {
  [[ -n ${NOTICE_FILE:-} ]] || die "NOTICE_FILE is not set"
  printf '%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" >> "$NOTICE_FILE"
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
