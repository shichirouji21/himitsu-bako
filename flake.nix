{
  description = "Himitsu Bako: encrypted clipboard-backed secret storage";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    let
      # Tools the program runs: the official age executables, fzf for the
      # picker and, on Linux, the Wayland and X11 clipboard tools.
      runtimeDepsFor = pkgs:
        [ pkgs.age pkgs.fzf ]
        ++ pkgs.lib.optionals pkgs.stdenv.isLinux [
          pkgs.wl-clipboard
          pkgs.xclip
        ];

      # The Haskell package itself (library, executable and unit tests).
      haskellPackageFor = pkgs:
        pkgs.haskellPackages.callPackage
          ({ mkDerivation, lib, age, async, base, bytestring, containers, directory, filepath, process
           , unix, QuickCheck, tasty, tasty-hunit, tasty-quickcheck, temporary, stdenv }:
            mkDerivation {
              pname = "himitsu-bako";
              version = "1.1.0";
              src = lib.cleanSourceWith {
                src = self;
                filter = path: type:
                  let base = baseNameOf path; in
                  !(type == "directory" && (base == "dist-newstyle" || base == "result"));
              };
              isLibrary = true;
              isExecutable = true;
              libraryHaskellDepends = [ async base bytestring containers directory filepath process unix ];
              executableHaskellDepends = [ base ];
              testHaskellDepends = [
                async base bytestring containers directory filepath process unix
                QuickCheck tasty tasty-hunit tasty-quickcheck temporary
              ];
              # The effect tests run real age, POSIX tools and /proc (Linux).
              testToolDepends = [ age ];
              # The cleaner tests start the executable built in this derivation.
              preCheck = ''
                export PATH="$PWD/dist/build/himitsu-bako:$PATH"
              '';
              doCheck = stdenv.isLinux;
              homepage = "https://github.com/shichirouji21/himitsu-bako";
              description = "Encrypted clipboard-backed secret storage using age";
              # BSD-2-Clause; Windows path functions ported from Go (BSD-3-Clause).
              license = [ lib.licenses.bsd2 lib.licenses.bsd3 ];
              mainProgram = "himitsu-bako";
            })
          { inherit (pkgs) age; };

      # The installed program: only the executable, wrapped so that its
      # runtime tools are on PATH. `runtimeDeps` is a parameter so tests can
      # build the same wrapper over controlled substitutes.
      mkHimitsuBakoWith = pkgs: runtimeDeps:
        (pkgs.haskell.lib.justStaticExecutables (haskellPackageFor pkgs)).overrideAttrs (old: {
          nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ pkgs.makeBinaryWrapper ];
          postInstall = (old.postInstall or "") + ''
            wrapProgram $out/bin/himitsu-bako \
              --prefix PATH : ${pkgs.lib.makeBinPath runtimeDeps}
            # The binary includes code ported from Go: ship both notices.
            install -Dm644 -t $out/share/licenses/himitsu-bako LICENSE LICENSE-GO
          '';
          meta = (old.meta or { }) // {
            mainProgram = "himitsu-bako";
            platforms = pkgs.lib.platforms.unix;
          };
        });

      mkHimitsuBako = pkgs: mkHimitsuBakoWith pkgs (runtimeDepsFor pkgs);
    in
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        himitsu-bako = mkHimitsuBako pkgs;
      in {
        packages.default = himitsu-bako;
        packages.himitsu-bako = himitsu-bako;

        apps.default = flake-utils.lib.mkApp { drv = himitsu-bako; };

        devShells.default = pkgs.haskellPackages.shellFor {
          packages = _: [ (haskellPackageFor pkgs) ];
          nativeBuildInputs =
            [ pkgs.cabal-install pkgs.python3 ]
            ++ runtimeDepsFor pkgs
            ++ pkgs.lib.optionals pkgs.stdenv.isLinux [ pkgs.bubblewrap ];
        };
      }) // {
        overlays.default = final: _prev: {
          himitsu-bako = mkHimitsuBako final;
        };

        # Builds the production wrapper over a given tool closure (used by
        # the controlled package test; not needed for installation).
        lib.mkHimitsuBakoWith = mkHimitsuBakoWith;
      };
}
