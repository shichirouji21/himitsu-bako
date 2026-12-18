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

# fetch URL SHA256 DEST: download once, refuse any other content.
fetch() {
  local url=$1 want=$2 dest=$3 got
  if [[ -f $dest ]] && [[ $(sha256_of "$dest") == "$want" ]]; then
    return 0
  fi
  mkdir -p "$(dirname "$dest")"
  log "fetching $url"
  curl -fsSL --retry 4 --retry-delay 5 --connect-timeout 30 -o "$dest.part" "$url" || die "download failed: $url"
  got=$(sha256_of "$dest.part")
  if [[ $got != "$want" ]]; then
    rm -f "$dest.part"
    die "checksum mismatch for $url: expected $want, got $got"
  fi
  mv "$dest.part" "$dest"
}

# fetch_notices LIST DIR: every "name|sha256|url[|b64]" line of LIST into
# DIR/name ("b64": the server sends the file base64-encoded).
fetch_notices() {
  local list=$1 dir=$2 name sha url enc tmp got
  mkdir -p "$dir"
  while IFS='|' read -r name sha url enc; do
    [[ -n $name ]] || continue
    tmp=$dir/.$name.part
    curl -fsSL --retry 4 --retry-delay 5 --connect-timeout 30 -o "$tmp" "$url" || die "download failed: $url"
    if [[ ${enc:-} == b64 ]]; then
      base64 -d < "$tmp" > "$tmp.decoded" || die "not base64: $url"
      mv "$tmp.decoded" "$tmp"
    fi
    got=$(sha256_of "$tmp")
    if [[ $got != "$sha" ]]; then
      rm -f "$tmp"
      die "checksum mismatch for $url: expected $sha, got $got"
    fi
    mv "$tmp" "$dir/$name"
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
