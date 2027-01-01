# Deliberately wrong builds: red controls for gates that must fail on them
# (docs/contract.md, Verification items). Each applies one patch from test/mutants to the real
# source; a patch that no longer applies fails the build and never yields the
# real program. Those of the protected side ("pi-") are built by
# nix/substitute.nix. Test-only, reached through legacyPackages.hbtest.mutants.
{ pkgs, himitsu-bako }:
let
  lib = pkgs.lib;
  hl = pkgs.haskell.lib;
  dir = ../test/mutants;
  names = map (lib.removeSuffix ".patch")
    (builtins.filter (n: lib.hasSuffix ".patch" n && !(lib.hasPrefix "pi-" n)) (builtins.attrNames (builtins.readDir dir)));
  mutant = name: hl.justStaticExecutables (hl.overrideCabal himitsu-bako.unwrapped (old: {
    doCheck = false;
    patches = (old.patches or [ ]) ++ [ (dir + "/${name}.patch") ];
  }));
in
lib.genAttrs names mutant
