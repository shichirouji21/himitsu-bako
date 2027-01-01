# The program with the test entry of test/native in front, for the native part on a real Mac. Test-only, reached
# through legacyPackages.hbtest.nativeTest; "a" and "b" differ in one letter, so to macOS they are two executables.
{ pkgs, himitsu-bako }:
let
  hl = pkgs.haskell.lib;
  build = letter: hl.justStaticExecutables (hl.overrideCabal himitsu-bako.unwrapped (old: {
    doCheck = false;
    postPatch = (old.postPatch or "") + ''
      cp ${../test/native/Driver.hs} app/Main.hs
      chmod u+w app/Main.hs
      substituteInPlace app/Main.hs --replace-fail "variant = 'A'" "variant = '${letter}'"
      substituteInPlace himitsu-bako.cabal --replace-fail \
        "  build-depends:    himitsu-bako" "  build-depends:    himitsu-bako, unix"
    '';
    executableHaskellDepends = old.executableHaskellDepends ++ [ pkgs.haskellPackages.unix ];
  }));
in
{ a = build "A"; b = build "B"; }
