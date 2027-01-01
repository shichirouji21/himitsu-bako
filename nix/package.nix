# The himitsu-bako package (Haskell), built from the Haskell package set of
# the nixpkgs it is given, so overlays.default uses the consumer's nixpkgs.
# No import-from-derivation: the Haskell derivation is written out here.
{ pkgs }:
let
  lib = pkgs.lib;
  hp = pkgs.haskellPackages;
  root = ../.;
  src = lib.cleanSourceWith {
    src = root;
    filter = path: type:
      let rel = lib.removePrefix (toString root + "/") (toString path);
      in builtins.elem rel [ "himitsu-bako.cabal" "LICENSE" "CHANGELOG.md" "README.md" "src" "app" "tests" "platform" "cbits" ]
        || lib.any (dir: lib.hasPrefix dir rel) [ "src/" "app/" "tests/" "platform/" "cbits/" ];
  };

  # The executable and its unit tests (E1, run by the build).
  unwrapped = hp.callPackage
    ({ mkDerivation, base, bytestring, containers, directory, process, unix
     , QuickCheck, tasty, tasty-hunit, tasty-quickcheck }:
      mkDerivation {
        pname = "himitsu-bako";
        version = "2.0.3";
        inherit src;
        isLibrary = false;
        isExecutable = true;
        libraryHaskellDepends = [ base bytestring containers directory process unix ];
        executableHaskellDepends = [ base bytestring containers ];
        testHaskellDepends = [ base bytestring containers QuickCheck tasty tasty-hunit tasty-quickcheck ];
        doCheck = true;
        license = lib.licenses.bsd2;
        mainProgram = "himitsu-bako";
      })
    { };

  # No GHC in the runtime closure (E9).
  executable = pkgs.haskell.lib.justStaticExecutables unwrapped;

  runtimeDeps =
    [ pkgs.fzf pkgs.age ]
    ++ lib.optionals pkgs.stdenv.isLinux [ pkgs.wl-clipboard pkgs.xclip ];
in
pkgs.runCommand "himitsu-bako-2.0.3"
  {
    pname = "himitsu-bako";
    version = "2.0.3";
    nativeBuildInputs = [ pkgs.makeBinaryWrapper ];
    passthru = { inherit unwrapped executable runtimeDeps; exePath = "/bin/himitsu-bako"; };
    meta = {
      description = "Encrypted clipboard-backed secret storage using age";
      homepage = "https://github.com/shichirouji21/himitsu-bako";
      license = lib.licenses.bsd2;
      mainProgram = "himitsu-bako";
      platforms = lib.platforms.linux ++ [ "aarch64-darwin" ];
    };
  }
  ''
    mkdir -p $out/bin
    makeWrapper ${executable}/bin/himitsu-bako $out/bin/himitsu-bako \
      --inherit-argv0 \
      --prefix PATH : ${lib.makeBinPath runtimeDeps}
  ''
