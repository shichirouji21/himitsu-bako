# The black-box test harness: the recorder front of the substitutes and the
# pinned tools the harness binds. Test-only; never part of the package.
{ pkgs }:
let
  src = pkgs.lib.cleanSourceWith {
    src = ../test/harness;
    filter = path: type: !(pkgs.lib.hasSuffix ".pyc" path) && baseNameOf path != "__pycache__";
  };
  hb-rec = pkgs.runCommandCC "hb-rec" { } ''
    mkdir -p $out/bin
    $CC -O2 -Wall -Wextra -o $out/bin/hb-rec ${../test/harness/rec.c}
    $CC -O2 -Wall -Wextra -o $out/bin/hb-envexec ${../test/harness/envexec.c}
  '';
  python = pkgs.python3;
  # Arguments that bind the harness to the pinned tools.
  toolArgs = [
    "--rec" "${hb-rec}/bin/hb-rec"
    "--python" "${python}/bin/python3"
    "--age-dir" "${pkgs.age}/bin"
    "--fzf-dir" "${pkgs.fzf}/bin"
  ];
in
{
  inherit src hb-rec python toolArgs;
  inherit (pkgs) age fzf;
}
