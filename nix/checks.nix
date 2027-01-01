# Suites run by `nix flake check`.
{ pkgs, harness, himitsu-bako, substitute, substituteMutants, src }:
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

  # The protected identity of macOS, on the build with a stand-in for the Secure Enclave: results of that build, not of
  # the product. First, that the two cannot be confused: the harness refuses each in the place of the other.
  protected = pkgs.runCommand "himitsu-bako-protected" { } ''
    mkdir -p $out
    cd ${harness.src}
    run() { ${py} -I -B main.py ${lib.escapeShellArgs harness.toolArgs} --jobs 4 --work "$TMPDIR/work" "$@"; }
    for wrong in "--port ${substitute}/bin/himitsu-bako" "--substitute ${himitsu-bako.executable}/bin/himitsu-bako"; do
      status=0
      run $wrong --only pi-new-store > "$TMPDIR/refused.txt" 2>&1 || status=$?
      cat "$TMPDIR/refused.txt"
      if [ "$status" -ne 2 ] || ! grep -q "the stand-in for the Secure Enclave" "$TMPDIR/refused.txt"; then exit 1; fi
    done
    # What is shipped: on macOS the system's own frameworks, on Linux no native part at all.
    shipped() { grep -aq "$1" ${himitsu-bako.executable}/bin/himitsu-bako; }
    shipped "identity.enclave"
    ${if pkgs.stdenv.isDarwin then ''
      shipped "/LocalAuthentication.framework/"
      if grep -aq "/LocalAuthentication.framework/" ${substitute}/bin/himitsu-bako; then exit 1; fi
    '' else ''
      if shipped "hb_enclave" || shipped "LocalAuthentication"; then exit 1; fi
    ''}
    status=0
    # Those with "older" are for programs without protected identities: blackbox and the isolated runs have them.
    run --substitute ${substitute}/bin/himitsu-bako --only ^pi- --skip ^pi-older- --report $out/report.json > $out/log.txt 2>&1 || status=$?
    cat $out/log.txt >&2
    exit $status
  '';

  # Each wrong build of the protected side is red where it must be.
  protectedRed = pkgs.runCommand "himitsu-bako-protected-red" { } ''
    cd ${harness.src}
    ${py} -I -B redcontrols.py ${lib.escapeShellArgs harness.toolArgs} --work "$TMPDIR/work" \
      ${lib.concatStringsSep " " (lib.mapAttrsToList (n: m: "--mutant ${n}=${m}/bin/himitsu-bako") substituteMutants)} > "$TMPDIR/log.txt" 2>&1 || { cat "$TMPDIR/log.txt" >&2; exit 1; }
    cat "$TMPDIR/log.txt" >&2
    cp "$TMPDIR/log.txt" $out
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
