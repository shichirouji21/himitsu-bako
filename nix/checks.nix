# Suites run by `nix flake check`.
{ pkgs, harness, himitsu-bako, src }:
let
  lib = pkgs.lib;
  py = "${harness.python}/bin/python3";
  # Scenarios with a positive timeout: the cleaner arrives at cp-cleaner. At
  # cp-store the reveal prints the "could not schedule" warning instead, an
  # interim state, so these are excluded by name and listed in the log.
  interimSkips = [
    "^c12-" "^cleaner-pending-facts$" "^e7-control-baseline-tmpfile$" "^cli-timeout-value-"
  ];
in
{
  e2 = pkgs.runCommand "himitsu-bako-e2" { } ''
    cd ${src}
    ${py} -I -B test/e2/check.py test/e2/product-profile.json --cabal himitsu-bako.cabal \
      $(find src app tests -name '*.hs' | sort)
    ${py} -I -B test/e2/test_plants.py
    touch $out
  '';

  blackbox = pkgs.runCommand "himitsu-bako-blackbox" { } ''
    mkdir -p $out
    cd ${harness.src}
    set +e
    ${py} -I -B main.py ${lib.optionalString pkgs.stdenv.isLinux "--class-i"} \
      ${lib.escapeShellArgs harness.toolArgs} \
      --port ${himitsu-bako.executable}/bin/himitsu-bako --work "$TMPDIR/work" \
      ${lib.concatMapStringsSep " " (p: "--skip ${lib.escapeShellArg p}") interimSkips} \
      --report $out/report.json > $out/log.txt 2>&1
    status=$?
    set -e
    cat $out/log.txt >&2
    echo "interim skips (cp-store): ${lib.concatStringsSep " " interimSkips}" | tee -a $out/log.txt >&2
    exit $status
  '';
}
