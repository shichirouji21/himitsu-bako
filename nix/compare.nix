# E3 (comparison with the baseline) and E4 (interoperability chains): both
# unwrapped binaries in one harness. Opt-in through
# legacyPackages.<system>.hbtest.compare; a plain `nix flake check` neither
# builds nor fetches anything here. Linux runs it inside the sandbox in
# class I (SAFE-9 first).
{ pkgs, harness, baseline, himitsu-bako }:
let
  lib = pkgs.lib;
  py = "${harness.python}/bin/python3";
  common = lib.concatStringsSep " " ([
    (lib.optionalString pkgs.stdenv.isLinux "--class-i")
    (lib.escapeShellArgs harness.toolArgs)
    "--baseline ${baseline.unwrapped}/bin/himitsu-bako"
    "--port ${himitsu-bako.executable}/bin/himitsu-bako"
  ]);
in
pkgs.runCommand "himitsu-bako-compare" { } ''
  mkdir -p $out
  cd ${harness.src}
  set +e
  ${py} -I -B main.py ${common} --compare --jobs 4 --work "$TMPDIR/cmp" \
    --report $out/compare.json > $out/compare.txt 2>&1
  compare=$?
  ${py} -I -B main.py ${common} --only '^e4-' --jobs 4 --work "$TMPDIR/interop" \
    --report $out/interop.json > $out/interop.txt 2>&1
  interop=$?
  set -e
  cat $out/compare.txt $out/interop.txt >&2
  echo "compare exit status: $compare; interop exit status: $interop" | tee -a $out/compare.txt >&2
  [ "$compare" = 0 ] && [ "$interop" = 0 ]
''
