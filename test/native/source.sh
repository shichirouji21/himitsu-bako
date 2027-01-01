#!/usr/bin/env bash
# Makes the source of a native test build: a copy of the product's source with the test entry in front.
#
#   source.sh SOURCE_DIR NEW_DIR A|B
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
[[ $# -eq 3 && $3 == [AB] && ! -e $2 ]] || { echo "usage: source.sh SOURCE_DIR NEW_DIR A|B" >&2; exit 2; }
mkdir -p "$2"
for part in himitsu-bako.cabal LICENSE CHANGELOG.md README.md src app tests platform cbits; do cp -R "$1/$part" "$2/"; done
sed "s/^variant = 'A'\$/variant = '$3'/" "$here/Driver.hs" > "$2/app/Main.hs"
sed 's/^  build-depends:    himitsu-bako$/  build-depends:    himitsu-bako, unix/' "$1/himitsu-bako.cabal" > "$2/himitsu-bako.cabal"
grep -q "^variant = '$3'\$" "$2/app/Main.hs"
grep -q '^  build-depends:    himitsu-bako, unix$' "$2/himitsu-bako.cabal"
