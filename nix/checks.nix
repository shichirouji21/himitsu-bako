# Suites run by `nix flake check`.
{ pkgs, harness, himitsu-bako, src }:
let
  lib = pkgs.lib;
  py = "${harness.python}/bin/python3";
in
{
  e2 = pkgs.runCommand "himitsu-bako-e2" { } ''
    cd ${src}
    ${py} -I -B test/e2/check.py test/e2/product-profile.json --cabal himitsu-bako.cabal --native cbits \
      $(find src app tests platform -name '*.hs' | sort)
    ${py} -I -B test/e2/test_plants.py
    ${py} -I -B test/mutants/make.py --check
    ${py} -I -B test/contract/check.py
    ${py} -I -B test/contract/check.py --plants
    touch $out
  '';

  blackbox = pkgs.runCommand "himitsu-bako-blackbox" { } ''
    mkdir -p $out
    cd ${harness.src}
    set +e
    ${py} -I -B main.py ${lib.optionalString pkgs.stdenv.isLinux "--class-i"} \
      ${lib.escapeShellArgs harness.toolArgs} \
      --port ${himitsu-bako.executable}/bin/himitsu-bako --jobs 4 --work "$TMPDIR/work" \
      --report $out/report.json > $out/log.txt 2>&1
    status=$?
    set -e
    cat $out/log.txt >&2
    exit $status
  '';
}
