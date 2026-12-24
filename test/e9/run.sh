#!/usr/bin/env bash
# E9 on one machine (docs/contract.md): package builds, evaluation of every
# output for the three systems without import-from-derivation, nothing for
# x86_64-darwin, the closure
# without GHC or Go, flake.lock against the base, and what a plain
# `nix flake check` would build.
# from the repository root; prints one line per check and exits non-zero if
# any fails. It runs no binary: --version runs are separate (class S on the
# Mac, class I on Linux, see nix/class-i.nix `packaging`).
# Usage: bash test/e9/run.sh SHA256-OF-THE-BASE-FLAKE-LOCK
set -u
base_lock=${1:?the sha256 of flake.lock at the base commit}
F="path:$PWD"
sys=$(nix eval --impure --raw --expr builtins.currentSystem)
fail=0
# Its own work directory, so that it runs with TMPDIR unset too; removed on exit.
W=$(mktemp -d "${TMPDIR:-/tmp}/hb-e9.XXXXXX") || { printf 'FAIL cannot make a work directory\n'; exit 1; }
trap 'rm -rf "${W:?}"' EXIT
say() { printf '%s\n' "$*"; }
check() { local name=$1; shift; if "$@"; then say "ok   $name"; else say "FAIL $name"; fail=1; fi; }

say "machine $sys; flake $F; $(nix flake metadata --json "$F" | grep -o '"narHash":"[^"]*"' | head -n 1)"

# Package builds under both names, one derivation.
d1=$(nix eval --raw "$F#packages.$sys.default.drvPath")
d2=$(nix eval --raw "$F#packages.$sys.himitsu-bako.drvPath")
check "packages.default and packages.himitsu-bako are one derivation" [ "$d1" = "$d2" ]
out=$(nix build --no-link --print-out-paths "$F#packages.$sys.default")
check "nix build packages.$sys.default" [ -x "$out/bin/himitsu-bako" ]
nix build --no-link "$F#packages.$sys.himitsu-bako" && check "nix build packages.$sys.himitsu-bako" true

# apps.default's program is the package's executable.
prog=$(nix eval --raw "$F#apps.$sys.default.program")
say "     apps.default.program = $prog"
check "apps.default program is $out/bin/himitsu-bako" [ "$prog" = "$out/bin/himitsu-bako" ]

# Every output kind for the three systems, with import-from-derivation disabled.
for s in x86_64-linux aarch64-linux aarch64-darwin; do
  for attr in "packages.$s.default.drvPath" "packages.$s.himitsu-bako.drvPath" "apps.$s.default.program" \
              "devShells.$s.default.drvPath" "checks.$s.unit.drvPath" "checks.$s.e2.drvPath" "checks.$s.blackbox.drvPath"; do
    if v=$(nix eval --option allow-import-from-derivation false --raw "$F#$attr" 2>"$W/e9-eval.err"); then
      say "ok   eval $attr = $v"
    else
      say "FAIL eval $attr: $(tail -n 3 "$W/e9-eval.err")"; fail=1
    fi
  done
  n=$(nix eval --option allow-import-from-derivation false --json "$F#checks.$s" --apply builtins.attrNames)
  say "     checks.$s = $n"
done
# macOS on Intel is retired: no output exists for it, and the package's metadata does not list it. The same questions
# about a system that is there must be answered with yes.
has_system() { nix eval --json "$F#$1" --apply "builtins.hasAttr \"$2\""; }
for kind in packages apps devShells checks legacyPackages; do
  check "$kind has $sys and nothing for x86_64-darwin" [ "$(has_system "$kind" "$sys")$(has_system "$kind" x86_64-darwin)" = truefalse ]
done
listed() { nix eval --json "$F#packages.$sys.default.meta.platforms" --apply "builtins.elem \"$1\""; }
check "meta.platforms lists the three systems and not x86_64-darwin" \
  [ "$(for s in x86_64-linux aarch64-linux aarch64-darwin x86_64-darwin; do listed "$s"; done | tr '\n' ' ')" = "true true true false " ]
o=$(nix eval --option allow-import-from-derivation false --raw "$F#legacyPackages.$sys.hbtest.overlayed.drvPath")
check "overlays.default applied to the pinned nixpkgs evaluates ($o)" [ -n "$o" ]
oo=$(nix build --no-link --print-out-paths "$F#legacyPackages.$sys.hbtest.overlayed")
check "overlays.default package builds ($oo)" [ -x "$oo/bin/himitsu-bako" ]

# The runtime closure holds neither GHC nor Go; a failed or empty listing fails
# (an empty listing would pass both greps).
nix path-info -r "$out" > "$W/e9-closure"
listing=$?
say "     closure of $out: $(wc -l < "$W/e9-closure") paths (listing exit status $listing)"
sed 's/^/       /' "$W/e9-closure"
check "closure listing succeeded and is not empty" bash -c "[ $listing = 0 ] && grep -q '^/nix/store/' '$W/e9-closure'"
check "closure without GHC" bash -c "[ $listing = 0 ] && ! grep -Eiq -- '-ghc-[0-9]' '$W/e9-closure'"
check "closure without Go" bash -c "[ $listing = 0 ] && ! grep -Eq -- '/[a-z0-9]{32}-go-[0-9]' '$W/e9-closure'"

# The installed wrapper's PATH, read from the installed file: age and fzf, and
# on Linux wl-clipboard and xclip (the clipboard tools D3 chooses among).
grep -aoE '/nix/store/[a-z0-9]{32}-[^/:"]+/bin' "$out/bin/himitsu-bako" | sort -u > "$W/e9-wrapper-path"
say "     wrapper PATH entries: $(tr '\n' ' ' < "$W/e9-wrapper-path")"
want="age fzf"
case "$sys" in *-linux) want="$want wl-clipboard xclip" ;; esac
for t in $want; do
  check "the wrapper's PATH holds $t" grep -Eq -- "-$t-[0-9][^/]*/bin\$" "$W/e9-wrapper-path"
done

# flake.lock byte-identical to the base.
lock=$({ sha256sum flake.lock 2>/dev/null || shasum -a 256 flake.lock; } | cut -d' ' -f1)
check "flake.lock sha256 $lock equals the base's $base_lock" [ "$lock" = "$base_lock" ]

# A plain `nix flake check` builds checks.<system>.* only: none of them depends
# on the baseline (its source, its Go modules), the comparison test or a mutant.
forbidden=""
for a in hbtest.baseline.unwrapped hbtest.baseline.unwrapped.src hbtest.baseline.unwrapped.goModules \
         hbtest.baseline.wrapped hbtest.compare; do
  forbidden="$forbidden $(nix eval --raw "$F#legacyPackages.$sys.$a.drvPath")"
done
for m in $(nix eval --json "$F#legacyPackages.$sys.hbtest.mutants" --apply builtins.attrNames | tr ',' ' ' | tr -d '[]"' ); do
  forbidden="$forbidden $(nix eval --raw "$F#legacyPackages.$sys.hbtest.mutants.$m.drvPath")"
done
say "     $(echo $forbidden | wc -w) forbidden derivations (baseline, its source and Go modules, comparison, mutants)"
for c in unit e2 blackbox; do
  nix-store -qR "$(nix eval --raw "$F#checks.$sys.$c.drvPath")" > "$W/e9-$c.closure"
  hit=""
  for d in $forbidden; do grep -qxF "$d" "$W/e9-$c.closure" && hit="$hit $d"; done
  check "checks.$sys.$c ($(wc -l < "$W/e9-$c.closure") derivations and sources) depends on none of them" [ -z "$hit" ]
done
# Control: the same check sees the baseline in the comparison test's closure.
nix-store -qR "$(nix eval --raw "$F#legacyPackages.$sys.hbtest.compare.drvPath")" > "$W/e9-compare.closure"
bdrv=$(nix eval --raw "$F#legacyPackages.$sys.hbtest.baseline.unwrapped.drvPath")
check "control: the check finds the baseline in hbtest.compare's closure" grep -qxF "$bdrv" "$W/e9-compare.closure"

exit $fail
