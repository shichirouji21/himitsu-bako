# SAFE-9 control: the inside check refuses when a path it is given is
# reachable. Sourced by the builder after hb_safe9 passed and hb_begin ran.

ok=1

hb_say "-- control 1: the check with the standard list (expected: exit 0)"
msg=$(hb_safe9); st=$?
hb_say "  hb_safe9 -> exit $st: $msg"
[ "$st" = 0 ] || ok=0

hb_say "-- control 2: the check given an extra path that exists here, the build's temp dir $NIX_BUILD_TOP (expected: refusal, exit 1)"
msg=$(hb_safe9 "$NIX_BUILD_TOP"); st=$?
hb_say "  hb_safe9 $NIX_BUILD_TOP -> exit $st: $msg"
[ "$st" = 1 ] && [ "$msg" = "SAFE-9 refused: $NIX_BUILD_TOP is reachable; this is not an isolated build" ] || ok=0

hb_say "-- control 3: a dangling symbolic link counts as reachable, as os.path.lexists says (expected: refusal)"
ln -s /nonexistent-hb-safe9-target "$W/dangling"
msg=$(hb_safe9 "$W/dangling"); st=$?
hb_say "  hb_safe9 $W/dangling -> exit $st: $msg"
[ "$st" = 1 ] || ok=0

hb_say "-- control 4: an extra path that does not exist is no refusal (expected: exit 0)"
msg=$(hb_safe9 "$W/absent"); st=$?
hb_say "  hb_safe9 $W/absent -> exit $st: $msg"
[ "$st" = 0 ] || ok=0

hb_say "-- control 5: a builder prologue that is refused stops before its next step (expected: exit 1, nothing started)"
(
  m=$(hb_safe9 "$NIX_BUILD_TOP") || { echo "$m" > "$S/prologue.msg"; exit 1; }
  touch "$W/started"
)
st=$?
started=no
[ -e "$W/started" ] && started=yes
hb_say "  prologue -> exit $st; message: $(cat "$S/prologue.msg" 2>/dev/null); next step ran: $started"
[ "$st" = 1 ] && [ "$started" = no ] || ok=0

hb_say "-- control 6: the list was loaded and holds every essential entry (expected: ${#HB_HOST_PATHS[@]} > 0)"
hb_say "  host paths: ${HB_HOST_PATHS[*]}"
[ "${#HB_HOST_PATHS[@]}" -gt 0 ] || ok=0

hb_say "-- control 7: an emptied list refuses (expected: exit 1, 'list is empty')"
msg=$(HB_HOST_PATHS=(); hb_safe9); st=$?
hb_say "  hb_safe9 with HB_HOST_PATHS=() -> exit $st: $msg"
[ "$st" = 1 ] && [ "$msg" = "SAFE-9 refused: the host path list is empty or missing" ] || ok=0

hb_say "-- control 8: a list without an essential entry refuses (expected: exit 1, 'lacks /run/user')"
msg=$(HB_HOST_PATHS=(/home /root /run/current-system /usr/bin /tmp/.X11-unix); hb_safe9); st=$?
hb_say "  hb_safe9 without /run/user -> exit $st: $msg"
[ "$st" = 1 ] && [ "$msg" = "SAFE-9 refused: the host path list lacks /run/user" ] || ok=0

hb_say "-- control 9: the builder is isolated: pass recorded by this shell, PID 1 (expected: yes)"
if hb_isolated; then hb_say "  hb_isolated: yes (pid $$, pass recorded by $HB_SAFE9_PASSED)"; else hb_say "  hb_isolated: NO"; ok=0; fi

hb_say "-- control 10: without a recorded pass, begin, stop, sweep and listing refuse and act on nothing (expected: exit 1 each)"
sleep 60 &
victim=$!
hb_track "$victim"
st_begin=$(HB_SAFE9_PASSED=; ( hb_begin x y ) >/dev/null 2>&1; echo $?)
st_stop=$(HB_SAFE9_PASSED=; hb_stop "$victim" victim >/dev/null 2>&1; echo $?)
st_procs=$(HB_SAFE9_PASSED=; hb_procs >/dev/null 2>&1; echo $?)
st_clean=$(HB_SAFE9_PASSED=; HB_CLEANED=; hb_cleanup >/dev/null 2>&1; echo $?)
alive=no; hb_alive "$victim" && alive=yes
hb_say "  hb_begin -> $st_begin; hb_stop -> $st_stop; hb_procs -> $st_procs; hb_cleanup -> $st_clean; the process they were given still alive: $alive"
[ "$st_begin" = 1 ] && [ "$st_stop" = 1 ] && [ "$st_procs" = 1 ] && [ "$st_clean" = 1 ] && [ "$alive" = yes ] || ok=0

if [ "$ok" = 1 ]; then
  hb_say "VERDICT safe9-refusal: the check passes in this sandbox and refuses a reachable path (exit status 1 captured above)"
else
  hb_say "VERDICT safe9-refusal: FAILED, a control did not behave as expected"
  HB_INFRA_FAIL=1
fi
