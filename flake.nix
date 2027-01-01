{
  description = "Himitsu Bako: encrypted clipboard-backed secret storage";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    let
      mkHimitsuBako = pkgs: import ./nix/package.nix { inherit pkgs; };
    in
    flake-utils.lib.eachSystem [ "aarch64-darwin" "aarch64-linux" "x86_64-linux" ] (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        himitsu-bako = mkHimitsuBako pkgs;
        harness = import ./nix/harness.nix { inherit pkgs; };
        protectedSide = import ./nix/substitute.nix { inherit pkgs himitsu-bako; };
        suites = import ./nix/checks.nix {
          inherit pkgs harness himitsu-bako;
          inherit (protectedSide) substitute;
          substituteMutants = protectedSide.mutants;
          src = self;
        };
      in {
        packages.default = himitsu-bako;
        packages.himitsu-bako = himitsu-bako;

        apps.default = flake-utils.lib.mkApp { drv = himitsu-bako; };

        devShells.default = pkgs.mkShell {
          packages = [
            (pkgs.haskellPackages.ghcWithPackages (p: [ p.QuickCheck p.tasty p.tasty-hunit p.tasty-quickcheck ]))
            pkgs.cabal-install
            pkgs.python3
          ] ++ himitsu-bako.runtimeDeps;
        };

        # The suites a plain `nix flake check` runs: unit and property tests
        # (E1, inside the package build), the structural check (E2) and the
        # black-box suite against the Haskell executable alone.
        checks = {
          unit = himitsu-bako.unwrapped;
          inherit (suites) e2 blackbox protected;
        };

        # Test-only attributes, outside `checks` and `packages`: a plain
        # `nix flake check` neither builds nor fetches anything here.
        legacyPackages.hbtest = rec {
          baseline = import ./nix/baseline.nix { inherit pkgs; };
          inherit harness;
          mutants = import ./nix/mutants.nix { inherit pkgs himitsu-bako; };
          # The macOS form with a stand-in for the Secure Enclave, and its mutants.
          inherit (protectedSide) substitute;
          substituteMutants = protectedSide.mutants;
          inherit (suites) protectedRed;
          # The native part on a real Mac (test/native/README.md).
          nativeTest = pkgs.lib.optionalAttrs pkgs.stdenv.isDarwin (import ./nix/native-test.nix { inherit pkgs himitsu-bako; });
          # E3 and E4, opt-in: the baseline is built (and fetched) only here; a
          # baseline that cannot be built fails this attribute, never skips it.
          compare = import ./nix/compare.nix { inherit pkgs harness baseline himitsu-bako; };
          # E9: overlays.default applied to the pinned nixpkgs.
          overlayed = (import nixpkgs { inherit system; overlays = [ self.overlays.default ]; }).himitsu-bako;
          # Class-I runs (docs/contract.md, Test safety): Linux sandboxed builds only.
          classI = pkgs.lib.optionalAttrs pkgs.stdenv.isLinux
            (import ./nix/class-i.nix { inherit pkgs baseline harness himitsu-bako mutants overlayed; src = self; });
        };
      }) // {
        overlays.default = final: _prev: {
          himitsu-bako = mkHimitsuBako final;
        };
      };
}
