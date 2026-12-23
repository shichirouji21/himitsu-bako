#!/usr/bin/env bash
# Negative controls on a real archive: each plants one fault in a copy and
# requires the check that must catch it to fail, and to name it.
#
#   controls.sh SOURCE_DIR UNPACKED_DIR TARGET_OS TARGET_ARCH RELEASE_TAG WORK_DIR
#
# selftest.py holds the controls that need no archive.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=lib.sh
. "$here/lib.sh"

[[ $# -eq 6 ]] || die "usage: controls.sh SOURCE_DIR UNPACKED_DIR TARGET_OS TARGET_ARCH RELEASE_TAG WORK_DIR"
source_dir=$(cd "$1" && pwd)
good=$(cd "$2" && pwd)
os=$3 arch=$4 tag=$5
rm -rf "$6" && mkdir -p "$6"
work=$(cd "$6" && pwd)
failed=0

# must_fail NAME TEXT COMMAND...: the command fails and its output has TEXT.
must_fail() {
  local name=$1 text=$2 out rc=0
  shift 2
  out=$("$@" 2>&1) || rc=$?
  if ((rc != 0)) && [[ $out == *"$text"* ]]; then
    printf 'ok   %s\n     %s\n' "$name" "$(grep -F -m 1 -- "$text" <<< "$out" | cut -c1-200)"
  else
    printf 'FAIL %s (exit status %d, expected a failure with: %s)\n%s\n' "$name" "$rc" "$text" "$(tail -n 15 <<< "$out")"
    failed=1
  fi
}
planted() { # a fresh copy of the archive's tree, in $bad
  bad=$work/planted
  rm -rf "$bad"
  cp -a "$good" "$bad"
}
structure() { python3 "$here/checks.py" --root "$1" --os "$os" --arch "$2" --version "${tag#v}"; }
tools=libexec/himitsu-bako/tools

# ---------------------------------------------------------------- the archive
other=x64
[[ $arch != x64 ]] || other=arm64
must_fail "an archive checked as the other architecture" "FAIL $tools/age: " structure "$good" "$other"

planted
if [[ $os == linux ]]; then
  cp "$(readlink -f "$(command -v ls)")" "$bad/$tools/fzf"
  must_fail "a dynamically linked tool" "FAIL $tools/fzf: static" structure "$bad" "$arch"
else
  (
    cd "$work"
    echo 'int answer(void) { return 42; }' > lib.c
    echo 'int answer(void); int main(void) { return answer(); }' > main.c
    cc -dynamiclib -install_name /opt/elsewhere/libanswer.dylib -o libanswer.dylib lib.c
    cc -o linked main.c libanswer.dylib
  )
  cp "$work/linked" "$bad/$tools/fzf"
  must_fail "a tool linked against a library outside macOS" "FAIL $tools/fzf: links system libraries only: /opt/elsewhere/libanswer.dylib" \
    structure "$bad" "$arch"
fi

planted
printf '/nix/store/0000-planted\n' >> "$bad/licenses/BUILD-INFO.txt"
must_fail "a path in the Nix store" "BUILD-INFO.txt contains '/nix/store/'" structure "$bad" "$arch"

# ---------------------------------------------------------------- the components
# What is known to be linked was observed.
known=("himitsu-bako bytestring" "himitsu-bako gmp" "himitsu-bako xxHash" "himitsu-bako unicode-character-database" "age x/crypto" "fzf rivo/uniseg")
[[ $os != linux ]] || known+=("himitsu-bako musl" "xclip libx11" "wl-copy wayland" "wl-paste wayland-protocols"
  "wl-copy gtk-primary-selection" "wl-paste wlr-data-control" "wl-copy gtk-shell" "xclip xtrans" "xclip xcb-proto" "xclip xorgproto")
for pair in "${known[@]}"; do
  if grep -q "^${pair/ /$'\t'}"$'\t' "$good/licenses/OBSERVED.tsv"; then
    echo "ok   observed: ${pair/ / has } inside"
  else
    echo "FAIL not observed: $pair"
    failed=1
  fi
done
planted
sed "/^gmp$(printf '\t')/d" "$good/licenses/COMPONENTS.tsv" > "$bad/licenses/COMPONENTS.tsv"
must_fail "a linked library without a notice" "is inside himitsu-bako and has no notice" structure "$bad" "$arch"
planted
sed "/^xxHash$(printf '\t')/d" "$good/licenses/COMPONENTS.tsv" > "$bad/licenses/COMPONENTS.tsv"
must_fail "a work inside a library without a notice" "xxHash 0.8.3 is inside himitsu-bako and has no notice" structure "$bad" "$arch"
planted
rm -r "$bad/licenses/sources/gmp"
must_fail "a library whose source is owed and missing" "gmp needs its source" structure "$bad" "$arch"
planted
rm "$bad/licenses/gmp/NOTICES-IN-SOURCE.txt"
must_fail "a source without the extract of its notices" "the source of gmp is there, and no notice of it" structure "$bad" "$arch"
planted
sed '/^====/,$d' "$good/licenses/gmp/NOTICES-IN-SOURCE.txt" > "$bad/licenses/gmp/NOTICES-IN-SOURCE.txt"
must_fail "an extract with no notice in it" "the source of gmp is there, and no notice of it" structure "$bad" "$arch"
if [[ $os == linux ]]; then
  planted
  rm -r "$bad/licenses/sources/libx11"
  must_fail "a library inside a GPL tool without its source" "libx11 needs its source" structure "$bad" "$arch"
  planted
  rm -r "$bad/licenses/sources/xtrans"
  must_fail "a work inside a library of a GPL tool without its source" "xtrans needs its source" structure "$bad" "$arch"
  planted
  sed "/^xtrans$(printf '\t')/d" "$good/licenses/COMPONENTS.tsv" > "$bad/licenses/COMPONENTS.tsv"
  must_fail "the same without its notice" "is inside xclip and has no notice" structure "$bad" "$arch"
  for holder in "Hewlett-Packard Company" "International Business Machines"; do
    if grep -q "$holder" "$good/licenses/libXt/NOTICES-IN-SOURCE.txt"; then
      echo "ok   observed: libXt's source has a notice of $holder"
    else
      echo "FAIL not observed: $holder in libXt"
      failed=1
    fi
  done
  for component in gtk-primary-selection wlr-data-control; do
    planted
    sed "/^$component$(printf '\t')/d" "$good/licenses/COMPONENTS.tsv" > "$bad/licenses/COMPONENTS.tsv"
    must_fail "$component without its notice" "is inside wl-copy, wl-paste and has no notice" structure "$bad" "$arch"
    planted
    rm "$bad/licenses/$component/LICENSE"
    must_fail "$component without its text" "no licence text for $component" structure "$bad" "$arch"
  done
fi

# ---------------------------------------------------------------- the bundled tools come first
planted
rm "$bad/$tools/fzf"
backend=macos
[[ $os != linux ]] || backend=x11
[[ ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || backend=substitute
must_fail "a tool of the same name elsewhere on PATH runs" "FAIL no decoy ran" \
  python3 "$here/e2e.py" --launcher "$bad/bin/himitsu-bako" --os "$os" --backend "$backend" --version "${tag#v}" --work "$work/e2e"

# ---------------------------------------------------------------- other Linux systems
if [[ $os == linux ]]; then
  # shellcheck source=pins.sh
  . "$here/pins.sh"
  read -r image _ <<< "$(echo $OTHER_LINUX_IMAGES)"
  for tool in wl-paste xclip; do
    planted
    printf '#!/no/such/interpreter\n' > "$bad/$tools/$tool"
    must_fail "$tool cannot start on another system" "FAIL: $tool does not start here" \
      docker run --rm --network none -v "$bad:/hb:ro" -v "$here/other-linux.sh:/other-linux.sh:ro" "$image" sh /other-linux.sh /hb "${tag#v}"
  done
fi

# ---------------------------------------------------------------- the source's identity
package() { # SOURCE_DIR TAG
  rm -rf "$work/stage"
  PACKAGE_WORK_DIR=$work/package bash "$here/../package-release-asset.sh" "$1" "$work/stage" "$os" "$arch" "$2" himitsu-bako
}
head=$(git -C "$source_dir" rev-parse HEAD)
SOURCE_SHA=$head must_fail "a source of another version" "expected 99.0.0" package "$source_dir" v99.0.0
SOURCE_SHA=0000000000000000000000000000000000000000 must_fail "a source at another commit" \
  "expected 0000000000000000000000000000000000000000" package "$source_dir" "$tag"
git clone --quiet --no-hardlinks "$source_dir" "$work/source"
echo planted > "$work/source/planted"
SOURCE_SHA=$head must_fail "a source tree that is not clean" "source tree is not clean" package "$work/source" "$tag"

rm -rf "$work"
((failed == 0)) || die "a control did not hold"
log "every control holds"
