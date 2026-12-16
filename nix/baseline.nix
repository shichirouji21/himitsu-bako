# The pinned 1.1.0 baseline (commit 46ffcb6), used by tests only.
#
# It is fetched by commit id and content hash when a test that needs it is
# built, never when the flake is evaluated, and it is not a flake input, so
# flake.lock and consumers of the overlay never see it.
{ pkgs }:
let
  rev = "46ffcb663fe17e85b259850c56b34d0529a7c406";

  src = pkgs.fetchFromGitHub {
    owner = "shichirouji21";
    repo = "himitsu-bako";
    inherit rev;
    # Equal to the flake narHash of the base commit.
    hash = "sha256-L4pYHvSQd7XxbPHTS5mQ6yfYoDGUPageSc1AICGEsec=";
  };

  runtimeDeps =
    [ pkgs.fzf ]
    ++ pkgs.lib.optionals pkgs.stdenv.isLinux [ pkgs.wl-clipboard pkgs.xclip ];

  # The executable exactly as the baseline flake builds it, without the
  # wrapper: comparison tests run this one.
  unwrapped = pkgs.buildGoModule {
    pname = "himitsu-bako-baseline";
    version = "1.1.0";
    inherit src;
    vendorHash = "sha256-jwQvAIS8XCWjZtP9pKt1RRSaKBZ9dgDc2SD6q0K+sEs=";
    ldflags = [ "-s" "-w" ];
    passthru = { inherit rev src; };
  };

  # A replica of the baseline flake's installed package, wrapper included.
  # Only class-I tests on the Linux venue run it beyond --help/--version.
  wrapped = pkgs.runCommand "himitsu-bako-baseline-wrapped-1.1.0"
    { nativeBuildInputs = [ pkgs.makeBinaryWrapper ]; } ''
      mkdir -p $out/bin
      makeWrapper ${unwrapped}/bin/himitsu-bako $out/bin/himitsu-bako \
        --inherit-argv0 \
        --prefix PATH : ${pkgs.lib.makeBinPath runtimeDeps}
    '';
in
{ inherit rev src unwrapped wrapped; }
