# The macOS form of the program with test/substitute/Enclave.hs in place of the native part: for the harness's
# "protected" scenarios (main.py --substitute), on macOS and, in the sandbox, on Linux. It protects nothing and is never
# shipped: the harness refuses it where the product belongs, and the product here, by the stand-in's marker.
# Test-only, reached through legacyPackages.hbtest.
{ pkgs, himitsu-bako }:
let
  lib = pkgs.lib;
  hl = pkgs.haskell.lib;
  onLinux = ''
    substituteInPlace himitsu-bako.cabal --replace-fail "if os(darwin)" "if os(linux)"
    substituteInPlace src/HimitsuBako/Shell/Platform.hs --replace-fail 'if os == "darwin" then MacOS else Linux' 'if os == "darwin" then MacOS else MacOS'
  '';
  build = patches: hl.justStaticExecutables (hl.overrideCabal himitsu-bako.unwrapped (old: {
    doCheck = false;
    patches = (old.patches or [ ]) ++ patches;
    postPatch = (old.postPatch or "") + ''
      cp ${../test/substitute/Enclave.hs} platform/macos/HimitsuBako/Shell/Enclave.hs
      grep -qx "    c-sources:       cbits/enclave.m" himitsu-bako.cabal
      sed -i -e '/^    c-sources: /d' -e '/^    cc-options: /d' -e '/^    frameworks: /d' himitsu-bako.cabal
    '' + lib.optionalString pkgs.stdenv.isLinux onLinux;
  }));
in
{
  substitute = build [ ];
  # The deliberately wrong builds of the protected side (test/mutants, names with "pi-").
  mutants = lib.genAttrs
    (map (lib.removeSuffix ".patch") (builtins.filter (n: lib.hasPrefix "pi-" n && lib.hasSuffix ".patch" n)
      (builtins.attrNames (builtins.readDir ../test/mutants))))
    (name: build [ (../test/mutants + "/${name}.patch") ]);
}
