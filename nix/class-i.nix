# Class-I runs (docs/contract.md, Test safety): sandboxed Nix builds on Linux that
# use real clipboard tools against display servers they start themselves.
#
# Every builder first runs the SAFE-9 inside check (test/class-i/lib.sh) and
# stops if a host path is reachable; then it starts its own Xvfb or headless
# sway, runs the probe with environments built by `env -i`, stops everything
# it started, and leaves its evidence in $out/report.txt (also in the log).
# The outputs hold random canaries and pids, so `nix build --rebuild` reports
# a difference by design; a rebuild needs a changed derivation.
{ pkgs, baseline, harness, himitsu-bako, mutants, overlayed, src }:
let
  probe = name: script: tools:
    pkgs.runCommand "hb-class-i-${name}"
      (tools // {
        hbLib = ../test/class-i/lib.sh;
        hbHostPaths = ../test/harness/safe9-host-paths.txt;
        hbScript = script;
        preferLocalBuild = true;
        allowSubstitutes = false;
      })
      ''
        source "$hbLib"
        # Called directly, not in a subshell: the pass is recorded in this shell.
        hb_safe9 > "$TMPDIR/hb-safe9.msg" || { cat "$TMPDIR/hb-safe9.msg" >&2; exit 1; }
        cat "$TMPDIR/hb-safe9.msg" >&2
        hb_begin ${name} "$(cat "$TMPDIR/hb-safe9.msg")"
        source "$hbScript"
        hb_finish
      '';

  strace = { HB_STRACE = "${pkgs.strace}/bin/strace"; };
  xvfb = { HB_XVFB = "${pkgs.xvfb}/bin/Xvfb"; };
  sway = { HB_SWAY = "${pkgs.sway-unwrapped}/bin/sway"; };
  xclip = { HB_XCLIP = "${pkgs.xclip}/bin/xclip"; };
  wl = {
    HB_WLCOPY = "${pkgs.wl-clipboard}/bin/wl-copy";
    HB_WLPASTE = "${pkgs.wl-clipboard}/bin/wl-paste";
  };
in
{
  # The SAFE-9 check refuses when a path it is given is reachable.
  safe9-refusal = probe "safe9-refusal" ../test/class-i/safe9-refusal.sh { };

  # The wrapped baseline in an X11-only session with wl-clipboard installed: it
  # fails to save and to reveal where 2.0.0 uses xclip (D3).
  x11-only-baseline = probe "x11-only-baseline" ../test/class-i/x11-only-baseline.sh
    (xvfb // xclip // strace // {
      HB_WRAPPED = "${baseline.wrapped}/bin/himitsu-bako";
      HB_UNWRAPPED = "${baseline.unwrapped}/bin/himitsu-bako";
      HB_AGE = "${harness.age}/bin/age";
      HB_COREUTILS = "${pkgs.coreutils}";
    });

  # The whole scenario catalogue against the unwrapped baseline inside the
  # sandbox, class-I scenarios included (PATH or HOME taken away). main.py runs
  # the SAFE-9 check first because of --class-i.
  harness-baseline = pkgs.runCommand "hb-class-i-harness-baseline"
    { preferLocalBuild = true; allowSubstitutes = false; } ''
      mkdir -p $out
      cd ${harness.src}
      set +e
      ${harness.python}/bin/python3 -I -B main.py --class-i ${pkgs.lib.escapeShellArgs harness.toolArgs} \
        --baseline ${baseline.unwrapped}/bin/himitsu-bako --jobs 4 --work "$TMPDIR/work" \
        --report $out/report.json > $out/log.txt 2>&1
      status=$?
      set -e
      cat $out/log.txt >&2
      echo "harness exit status: $status" | tee -a $out/log.txt >&2
      exit $status
    '';

  # E5-E7 system-call traces: the trace scenarios against the baseline (its
  # controls) and the port, then the trace red controls on their mutants.
  # Both steps run; the build fails if either does.
  traces = pkgs.runCommand "hb-class-i-traces" { preferLocalBuild = true; allowSubstitutes = false; } ''
    mkdir -p $out
    cd ${harness.src}
    set +e
    ${harness.python}/bin/python3 -I -B main.py --class-i ${pkgs.lib.escapeShellArgs harness.toolArgs} \
      --strace ${pkgs.strace}/bin/strace --only '^trace-' \
      --baseline ${baseline.unwrapped}/bin/himitsu-bako --port ${himitsu-bako.executable}/bin/himitsu-bako \
      --jobs 4 --work "$TMPDIR/work" --report $out/report.json > $out/log.txt 2>&1
    traces=$?
    ${harness.python}/bin/python3 -I -B redcontrols.py --class-i ${pkgs.lib.escapeShellArgs harness.toolArgs} \
      --strace ${pkgs.strace}/bin/strace --work "$TMPDIR/red" \
      ${pkgs.lib.concatMapStringsSep " " (n: "--mutant ${n}=${mutants.${n}}/bin/himitsu-bako")
          [ "w1-remove-before-rename" "w2-check-then-rename" "w2-truncate-identity" "c2-no-reset-before-final-wait" ]} \
      > $out/redcontrols.txt 2>&1
    red=$?
    set -e
    cat $out/log.txt $out/redcontrols.txt >&2
    echo "traces exit status: $traces; red controls exit status: $red" | tee -a $out/log.txt >&2
    [ "$traces" = 0 ] && [ "$red" = 0 ]
  '';

  # E9 on Linux: the installed wrapper and the overlay's package answer
  # --version inside the sandbox (their PATH holds the real clipboard tools,
  # which are class I only); the wrapper's PATH is read from the installed file.
  packaging = probe "packaging" ../test/class-i/packaging.sh {
    HB_WRAPPED = "${himitsu-bako}/bin/himitsu-bako";
    HB_OVERLAYED = "${overlayed}/bin/himitsu-bako";
    HB_PYTHON = "${harness.python}/bin/python3";
  };

  # E10 at real-tool level: the installed package saves, reveals and
  # auto-clears through real xclip (Xvfb, no Wayland socket) and real
  # wl-clipboard (headless sway, no DISPLAY); the wrapped package's pending
  # cleaner and D15 observed there.
  e10-x11 = probe "e10-x11" ../test/class-i/e10-real.sh (xvfb // xclip // {
    HB_E10_BACKEND = "x11";
    HB_WRAPPED = "${himitsu-bako}/bin/himitsu-bako";
    HB_AGE = "${harness.age}/bin/age";
    HB_COREUTILS = "${pkgs.coreutils}";
  });
  e10-wayland = probe "e10-wayland" ../test/class-i/e10-real.sh (sway // wl // {
    HB_E10_BACKEND = "wayland";
    HB_WRAPPED = "${himitsu-bako}/bin/himitsu-bako";
    HB_AGE = "${harness.age}/bin/age";
    HB_COREUTILS = "${pkgs.coreutils}";
  });

  # The smoke checklist as its reader runs it (docs/smoke-checklist.md, test/smoke/check.py): each
  # block pasted whole into interactive zsh and bash on a pseudo-terminal, for the three clipboard
  # tool choices of its setup, with substitutes. zsh runs here on Linux: outside the sandbox the
  # system's /etc/zshenv would replace the PATH the check builds, and the check refuses that.
  smoke = pkgs.runCommand "hb-class-i-smoke" { preferLocalBuild = true; allowSubstitutes = false; } ''
    mkdir -p $out
    cd ${src}
    set +e
    ${harness.python}/bin/python3 -I -B test/smoke/check.py --class-i \
      --binary ${himitsu-bako.executable}/bin/himitsu-bako \
      --shell zsh=${pkgs.zsh}/bin/zsh --shell bash=${pkgs.bash}/bin/bash --variants macos,wayland,x11 \
      --tools ${pkgs.coreutils}/bin --tools ${pkgs.findutils}/bin --tools ${pkgs.gnugrep}/bin \
      --age-dir ${harness.age}/bin --fzf-dir ${harness.fzf}/bin --work "$TMPDIR/smoke" \
      --transcripts $out/transcripts > $out/log.txt 2>&1
    status=$?
    set -e
    cat $out/log.txt >&2
    echo "smoke exit status: $status" | tee -a $out/log.txt >&2
    exit $status
  '';

  # What wl-copy and xclip write while they own the selection (D15, CL8).
  selection-owner-wl-copy = probe "selection-owner-wl-copy" ../test/class-i/selection-owner-wl-copy.sh (sway // wl // strace);
  selection-owner-xclip = probe "selection-owner-xclip" ../test/class-i/selection-owner-xclip.sh (xvfb // xclip // strace);
}
