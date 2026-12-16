# E10 at real-tool level, class I: the installed package saves, reveals and
# auto-clears through the real clipboard tools of one backend in a throwaway
# display server: HB_E10_BACKEND=x11 (Xvfb, real xclip, no Wayland socket) or
# wayland (headless sway, real wl-clipboard, no DISPLAY). The clipboard is
# always read back with the tool itself, never through himitsu-bako. Also the
# wrapped package's cleaner: the pending cleaner of the wrapped package is the package's own executable
# with the wrapper's environment (its PATH), so it finds the same tools. On
# Wayland, D15: the reveal's wl-copy keeps its buffer file in XDG_RUNTIME_DIR;
# the cleaner's clear runs wl-copy without that override.

B=${HB_E10_BACKEND:?}
E=$W/e10-$B
mkdir -p "$E/home" "$E/tmp" "$E/empty-path"
mkdir -m 0700 "$E/run"
STORE=$E/store
fail=0
check() { # check label condition-status
  if [ "$2" = 0 ]; then hb_say "  ok: $1"; else hb_say "  FAILED: $1"; fail=1; fi
}

if [ "$B" = x11 ]; then
  hb_start_xvfb || hb_infra_fail "Xvfb did not start"
  display=(DISPLAY="$HB_DISPLAY")
  tool_env=(env -i PATH="$PATH" HOME="$E/home" "${display[@]}")
  put() { printf '%s' "$1" | timeout 10 "${tool_env[@]}" "$HB_XCLIP" -selection clipboard -in; }
  get() { timeout 10 "${tool_env[@]}" "$HB_XCLIP" -selection clipboard -out; }
  owners() { hb_pids_matching "$HB_XCLIP" | tr '\n' ' '; }
else
  hb_start_sway "$E/run" || hb_infra_fail "sway-unwrapped did not start headless"
  display=(WAYLAND_DISPLAY="$HB_WAYLAND_DISPLAY")
  tool_env=(env -i PATH="$PATH" HOME="$E/home" XDG_RUNTIME_DIR="$E/run" "${display[@]}")
  put() { printf '%s' "$1" | timeout 10 "${tool_env[@]}" "$HB_WLCOPY"; }
  get() { timeout 10 "${tool_env[@]}" "$HB_WLPASTE" --no-newline; }
  owners() { hb_pids_matching "$HB_WLCOPY" | tr '\n' ' '; }
fi

# The installed wrapper prefixes PATH with its tools; the session's own PATH
# holds coreutils only (nixpkgs wl-copy runs cat, as in any desktop session).
app=(env -i PATH="$HB_COREUTILS/bin" HOME="$E/home" TMPDIR="$E/tmp" XDG_RUNTIME_DIR="$E/run"
     SECRET_STORE_DIR="$STORE" "${display[@]}" "$HB_WRAPPED")
hb_say "backend $B; session: ${display[*]}; XDG_RUNTIME_DIR=$E/run (entries: [$(ls -A "$E/run" | tr '\n' ' ')]); TMPDIR=$E/tmp"
hb_say "installed package: $HB_WRAPPED"

run_app() { # run_app label stdin args...: sets A_ST, A_OUT, A_ERR, A_END (seconds since the epoch)
  local label=$1 input=$2
  shift 2
  hb_say "\$ ${app[*]} $*  (stdin $(printf '%q' "$input"))"
  printf '%s' "$input" | "${app[@]}" "$@" > "$out/io/$label.out" 2> "$out/io/$label.err"
  A_ST=$?
  A_END=$(date +%s.%N)
  A_OUT=$(cat "$out/io/$label.out")
  A_ERR=$(cat "$out/io/$label.err")
  hb_say "  exit status $A_ST; stdout $(printf '%q' "$A_OUT"); stderr $(printf '%q' "$A_ERR")"
}

clip_is() { # clip_is label expected: the tool's read succeeded (exit 0) and gave exactly the expected bytes
  local got st
  get > "$out/io/$1.clip" 2> "$out/io/$1.clip.err"
  st=$?
  got=$(cat "$out/io/$1.clip")
  hb_say "  clipboard read with the tool: exit $st, $(wc -c < "$out/io/$1.clip") bytes $(printf '%q' "$got"); stderr $(tr '\n' ' ' < "$out/io/$1.clip.err")"
  [ "$st" = 0 ] && cmp -s <(printf '%s' "$2") "$out/io/$1.clip"
}

cleaner_pid() { hb_pids_matching "--internal-clipboard-cleaner" | head -n1; }

wait_cleaner_gone() { # wait_cleaner_gone pid seconds: sets GONE_AFTER (seconds after A_END) or empty
  local pid=$1 t=$2 i
  GONE_AFTER=
  for i in $(seq $((t * 20))); do
    if ! hb_alive "$pid"; then GONE_AFTER=$(awk -v a="$(date +%s.%N)" -v b="$A_END" 'BEGIN { printf "%.3f", a - b }'); return 0; fi
    sleep 0.05
  done
  return 1
}

V=hbe10-$(hb_hex)
hb_say "synthetic value $V"

hb_say "== 1. save: the value is put on the clipboard with the tool, then himitsu-bako -s"
put "$V"
check "the tool put the value" $?
run_app save $'name\n' -s
check "save exits 0 with C3's lines" "$([ "$A_ST" = 0 ] && [ "$A_ERR" = "Creating local age identity at $STORE/identity.txt
Secret name: Saved \"name\"." ] && echo 0 || echo 1)"
f=$(find "$STORE/secrets" -name 'secret.*.age' | head -n1)
"$HB_AGE" -d -i "$STORE/identity.txt" "$f" > "$out/io/neutral.out" 2> "$out/io/neutral.err"
cmp -s <(printf 'name\n%s' "$V") "$out/io/neutral.out"
check "plain age -d of the new record gives name LF value" $?

hb_say "== 2. reveal with --timeout=2 and the clear at its deadline"
put "something before"
run_app reveal $'' --timeout=2 name
check "reveal exits 0 with the notice" "$([ "$A_ST" = 0 ] && [ "$A_ERR" = 'Clipboard will be cleared in 2s.' ] && echo 0 || echo 1)"
clip_is reveal-read "$V"
check "the clipboard holds the value after the reveal" $?
cp=$(cleaner_pid)
if [ -n "$cp" ]; then
  hb_say "  pending cleaner pid $cp: argv [$(hb_cmdline "$cp")]"
  exe=$(readlink "/proc/$cp/exe")
  hb_say "  wrapped cleaner: its executable $exe"
  tr '\0' '\n' < "/proc/$cp/environ" | grep -E '^PATH=' > "$S/cleaner-path"
  hb_say "  wrapped cleaner: its $(cat "$S/cleaner-path")"
  read -r _ _ _ _ _ sid _ < <(cut -d' ' -f1-7 < "/proc/$cp/stat" | sed 's/([^)]*)/x/')
  hb_say "  its session $sid (its own: $([ "$sid" = "$cp" ] && echo yes || echo no)); descriptors: $(for d in /proc/$cp/fd/*; do printf '%s->%s ' "${d##*/}" "$(readlink "$d")"; done)"
  grep -qE "^PATH=/nix/store/.*/nix/store/[^:]*(xclip|wl-clipboard)[^:]*/bin.*:$HB_COREUTILS/bin\$" "$S/cleaner-path"
  check "wrapped cleaner: it runs with the wrapper's PATH (the wrapper's entries, then the session's)" $?
  target=$(grep -a -o -E '/nix/store/[a-z0-9]{32}-himitsu-bako[^/[:space:][:cntrl:]]*/bin/[^/[:space:][:cntrl:]]+' "$HB_WRAPPED" | grep -v -x "$HB_WRAPPED" | head -n1)
  hb_say "  wrapped cleaner: the wrapper execs $target"
  [ -n "$target" ] && [ "$exe" = "$(readlink -f "$target")" ]
  check "wrapped cleaner: it is the executable the installed wrapper runs" $?
  [ "$sid" = "$cp" ]
  check "CL2: the cleaner leads its own session" $?
  wait_cleaner_gone "$cp" 14
  check "the cleaner ended by itself" $?
  hb_say "  the cleaner ended ${GONE_AFTER:-never} s after the reveal ended"
  clip_is cleared ""
  check "the clipboard is empty after the deadline (cleared through the real tool)" $?
  if [ -n "$GONE_AFTER" ]; then
    awk -v t="$GONE_AFTER" 'BEGIN { exit !(t >= 2 && t <= 12) }'
    check "the clear came after the 2 s deadline and within CL4's 10 s" $?
  fi
else
  check "a pending cleaner exists after the reveal" 1
fi

hb_say "== 3. reveal, then the clipboard changed before the deadline: kept (CL3)"
run_app reveal-2 $'' --timeout=2 name
check "reveal exits 0 with the notice" "$([ "$A_ST" = 0 ] && [ "$A_ERR" = 'Clipboard will be cleared in 2s.' ] && echo 0 || echo 1)"
cp=$(cleaner_pid)
put "changed by the user"
if [ -n "$cp" ]; then
  wait_cleaner_gone "$cp" 14
  check "the cleaner ended by itself" $?
else
  check "a pending cleaner exists after the reveal" 1
fi
clip_is kept "changed by the user"
check "the changed clipboard was kept" $?

if [ "$B" = wayland ]; then
  hb_say "== 4. D15: where the reveal's wl-copy keeps its buffer, and the clear's wl-copy environment"
  run_app reveal-3 $'' --timeout=3 name
  sleep 0.5
  found=no
  for p in $(owners); do
    for d in /proc/"$p"/fd/*; do
      t=$(readlink "$d")
      case "$t" in "$E/run/"*) found=yes; hb_say "  wl-copy owner $p holds $t" ;; "$E/tmp/"*) hb_say "  wl-copy owner $p holds $t (in TMPDIR)" ;; esac
    done
  done
  [ "$found" = yes ]
  check "D15: the reveal's wl-copy keeps its buffer in XDG_RUNTIME_DIR" $?
  cp=$(cleaner_pid)
  [ -n "$cp" ] && wait_cleaner_gone "$cp" 15
  clip_is cleared-3 ""
  check "cleared at the deadline" $?
  # The clear's wl-copy keeps serving the (empty) selection: it is the newest owner.
  newest=$(for p in $(owners); do echo "$p"; done | sort -n | tail -n1)
  : > "$S/clear-tmpdir"
  if [ -n "$newest" ]; then
    tr '\0' '\n' < "/proc/$newest/environ" | grep -E '^TMPDIR=' > "$S/clear-tmpdir"
  fi
  hb_say "  the clear's wl-copy owner: ${newest:-none found} $(cat "$S/clear-tmpdir")"
  [ -n "$newest" ] && grep -qx "TMPDIR=$E/tmp" "$S/clear-tmpdir"
  check "D15 absent for the clear: its wl-copy (found) has the session's TMPDIR" $?
fi

hb_say "== teardown"
for p in $(owners); do hb_stop "$p" "clipboard owner"; done
left=$(hb_pids_matching "$HB_WRAPPED"; hb_pids_matching "--internal-clipboard-cleaner")
[ -z "$left" ]
check "no himitsu-bako process is left" $?
if [ "$B" = x11 ]; then hb_stop "$HB_XVFB_PID" Xvfb; else hb_stop "$HB_SWAY_PID" sway; fi

if [ "$fail" = 0 ]; then
  hb_say "VERDICT E10 $B: the installed package saved, revealed and auto-cleared through the real tools"
else
  hb_cleanup
  hb_say "BUILD RESULT: an E10 $B check failed"
  exit 1
fi
