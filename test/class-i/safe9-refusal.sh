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

if [ "$ok" = 1 ]; then
  hb_say "VERDICT safe9-refusal: the check passes in this sandbox and refuses a reachable path (exit status 1 captured above)"
else
  hb_say "VERDICT safe9-refusal: FAILED, a control did not behave as expected"
  HB_INFRA_FAIL=1
fi
