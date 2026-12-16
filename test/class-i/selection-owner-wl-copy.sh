# What real wl-copy writes while it owns the selection, and
# whether its buffer file goes where TMPDIR says. Headless sway-unwrapped;
# each copy runs under strace -f with a unique synthetic canary on stdin.

RT=$W/owner-run
mkdir -m 0700 "$RT"
mkdir -p "$W/owner-home"
TR=trace=%file,%desc,%process,memfd_create,bind,connect
hb_say "XDG_RUNTIME_DIR=$RT (mode $(stat -c '%a' "$RT"))"
hb_say "filesystem types inside the sandbox (not a desktop session's): /tmp $(stat -f -c %T /tmp), $NIX_BUILD_TOP $(stat -f -c %T "$NIX_BUILD_TOP"), XDG_RUNTIME_DIR $(stat -f -c %T "$RT")"
hb_say "wl-copy: $HB_WLCOPY ($(head -c 2 "$HB_WLCOPY" | grep -q '#!' && echo "a script: $(grep -a -E '^exec|PATH' "$HB_WLCOPY" | head -n 3 | tr '\n' ' ')" || echo binary))"

hb_start_sway "$RT" || hb_infra_fail "sway-unwrapped did not start headless"

envp=(env -i PATH="$PATH" HOME="$W/owner-home" XDG_RUNTIME_DIR="$RT" WAYLAND_DISPLAY="$HB_WAYLAND_DISPLAY")

# owner_copy label tmpdir|- input: start a traced wl-copy; sets Q_* for the case.
owner_copy() {
  Q_LABEL=$1
  Q_TMP=$2
  Q_CANARY=$3
  Q_TRACE=$out/traces/$Q_LABEL.trace
  local envc=("${envp[@]}") i p
  [ "$Q_TMP" != - ] && envc+=(TMPDIR="$Q_TMP")
  hb_say ""
  hb_say "==== case $Q_LABEL: TMPDIR=$([ "$Q_TMP" = - ] && echo unset || echo "$Q_TMP"); stdin ${#Q_CANARY} bytes: '$Q_CANARY'"
  hb_say "\$ printf %s <stdin> | ${envc[*]} $HB_STRACE -f -tt -y -s 64 -o $Q_TRACE -e $TR $HB_WLCOPY"
  printf '%s' "$Q_CANARY" | "${envc[@]}" "$HB_STRACE" -f -tt -y -s 64 -o "$Q_TRACE" -e "$TR" "$HB_WLCOPY" \
    > "$out/io/$Q_LABEL.copy.out" 2> "$out/io/$Q_LABEL.copy.err" &
  Q_SPID=$!
  hb_track "$Q_SPID"
  Q_P0=$(hb_wait_traced_exit "$Q_TRACE" "$Q_SPID" 20)
  Q_END=$(hb_trace_end "$Q_TRACE" "$Q_P0")
  hb_say "  wl-copy (pid $Q_P0) ended: ${Q_END:-NOT ENDED within 20 s}"
  hb_show "wl-copy stdout+stderr (strace passes them through)" "$out/io/$Q_LABEL.copy.err" 20
  Q_LIVE=$(hb_trace_live "$Q_TRACE" | tr '\n' ' ')
  hb_say "  traced processes still alive (the selection owner): [${Q_LIVE}]"
  for p in $Q_LIVE; do hb_say "    $p: $(hb_cmdline "$p")"; hb_track "$p"; done
  # Let the owner reach the compositor (at most 5 s); listing types moves no data.
  if [ -n "$Q_LIVE" ]; then
    for i in $(seq 50); do
      timeout 5 "${envp[@]}" "$HB_WLPASTE" --list-types > "$S/types" 2> /dev/null && break
      sleep 0.1
    done
  fi
}

# owner_owner_fds: the owner's open descriptors; regular files are checked for
# the canary through /proc (an unlinked file has no name a scan could find).
owner_owner_fds() {
  local p fd tgt has
  for p in $Q_LIVE; do
    hb_say "  open descriptors of the owner $p:"
    for fd in /proc/"$p"/fd/*; do
      tgt=$(readlink "$fd")
      hb_say "    fd ${fd##*/} -> $tgt"
      if [ -f "$fd" ]; then
        has=no
        [ -n "$Q_CANARY" ] && grep -qF -e "$Q_CANARY" "$fd" && has=yes
        hb_say "      $(stat -L -c 'regular file, %s bytes, %h links, mode %a, owner %U' "$fd"); sandbox filesystem $(stat -f -L -c %T "$fd"); holds the canary: $has"
      fi
    done
  done
}

# owner_observe: (a) scan while the owner holds the selection, (b) paste back.
owner_observe() {
  local st match=no
  hb_scan "$Q_LABEL, owner alive" "$Q_CANARY" "$NIX_BUILD_TOP" /tmp
  owner_owner_fds
  hb_say "\$ timeout 10 ${envp[*]} $HB_STRACE -f -y -o $out/traces/$Q_LABEL.paste.trace -e $TR $HB_WLPASTE --no-newline"
  timeout 10 "${envp[@]}" "$HB_STRACE" -f -y -s 64 -o "$out/traces/$Q_LABEL.paste.trace" -e "$TR" \
    "$HB_WLPASTE" --no-newline > "$out/io/$Q_LABEL.paste.out" 2> "$out/io/$Q_LABEL.paste.err"
  st=$?
  cmp -s <(printf '%s' "$Q_CANARY") "$out/io/$Q_LABEL.paste.out" && match=yes
  hb_say "  wl-paste exit status: $st; pasted $(wc -c < "$out/io/$Q_LABEL.paste.out") bytes; equal to stdin of the copy: $match"
  hb_show "wl-paste stdout" "$out/io/$Q_LABEL.paste.out" 3
  hb_show "wl-paste stderr" "$out/io/$Q_LABEL.paste.err" 6
  grep -E 'mkdir|O_CREAT|O_TMPFILE|unlink|rmdir|rename|memfd_create' "$out/traces/$Q_LABEL.paste.trace" > "$S/paste.create"
  hb_show "wl-paste's own creates/removes" "$S/paste.create" 10
  timeout 10 "${envp[@]}" "$HB_WLPASTE" --list-types > "$out/io/$Q_LABEL.types.out" 2> "$out/io/$Q_LABEL.types.err"
  hb_say "  wl-paste --list-types exit status: $?; types: $(tr '\n' ' ' < "$out/io/$Q_LABEL.types.out")$(tr '\n' ' ' < "$out/io/$Q_LABEL.types.err")"
  Q_PASTE_ST=$st
  Q_MATCH=$match
}

# owner_buffers when: every wl-copy buffer directory under the scanned roots.
owner_buffers() {
  find "$NIX_BUILD_TOP" /tmp -xdev -path '*wl-copy-buffer*' -printf '%M %u %s %p\n' 2> /dev/null | sort -k4 > "$S/buffers"
  hb_show "wl-copy buffer entries ($1)" "$S/buffers" 20
}

# owner_end how: end the owner (SIGTERM unless how=self), then the trace.
owner_end() {
  local how=$1 p i sst
  if [ "$how" = self ]; then
    for p in $Q_LIVE; do
      if hb_wait_gone "$p" 10; then hb_say "  owner $p ended by itself"; else hb_say "  owner $p did NOT end by itself within 10 s"; hb_stop "$p" "owner"; fi
    done
  else
    for p in $Q_LIVE; do hb_stop "$p" "selection owner"; done
  fi
  for i in $(seq 100); do hb_alive "$Q_SPID" || break; sleep 0.1; done
  if hb_alive "$Q_SPID"; then hb_stop "$Q_SPID" strace; fi
  wait "$Q_SPID" 2> /dev/null
  sst=$?
  hb_say "  strace for $Q_LABEL exited with $sst"
  for p in $(grep -oE '^[0-9]+' "$Q_TRACE" | sort -un); do
    hb_say "    traced pid $p: $(hb_trace_end "$Q_TRACE" "$p")"
  done
  owner_buffers "after the owner ended"
  owner_named_window
  hb_trace_summary "$Q_LABEL" "$Q_TRACE" "$Q_CANARY"
}

# owner_named_window: how long the buffer file had a name (creat to unlink).
owner_named_window() {
  local c u
  c=$(grep -E 'creat\(.*wl-copy-buffer.*= [0-9]+' "$Q_TRACE" | head -n1)
  u=$(grep -E 'unlink\(.*wl-copy-buffer.*= 0' "$Q_TRACE" | head -n1)
  if [ -n "$c" ] && [ -n "$u" ]; then
    hb_say "  buffer file named from creat to unlink: $(printf '%s\n%s\n' "$c" "$u" | awk '{split($2,t,":"); s=t[1]*3600+t[2]*60+t[3]; if (NR==1) a=s; else printf "%.3f s", s-a}')"
    hb_say "    $(echo "$c" | cut -c1-160)"
    hb_say "    $(echo "$u" | cut -c1-160)"
    grep -E '(openat|dup2)\(.*wl-copy-buffer' "$Q_TRACE" | head -n 8 > "$S/held"
    hb_show "opens of the buffer (cat writing it, xdg-mime's mimetype, wl-copy keeping it) and the paste server's dup2 of the deleted file" "$S/held" 8
  else
    hb_say "  buffer file: no successful creat/unlink pair in the trace"
  fi
}

# ---------------------------------------------------------------- the cases

# A: TMPDIR unset (wl-copy's fallback; the usual state of a desktop session).
owner_copy A-unset - "hbcanary-$(hb_hex)"
owner_observe
A_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST match=$Q_MATCH"
owner_end kill

# B: TMPDIR set to a fresh directory of the build.
mkdir -p "$W/owner-tmp"
owner_copy B-tmpdir "$W/owner-tmp" "hbcanary-$(hb_hex)"
owner_observe
B_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST match=$Q_MATCH"
owner_end kill

# C: D15, TMPDIR set to XDG_RUNTIME_DIR. The owner is left running and is
# replaced by case E, the empty copy the program uses to clear.
owner_copy C-d15 "$RT" "hbcanary-$(hb_hex)"
owner_observe
C_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST match=$Q_MATCH"
C_LABEL=$Q_LABEL C_TRACE=$Q_TRACE C_SPID=$Q_SPID C_LIVE=$Q_LIVE C_CANARY=$Q_CANARY

# E: D15, empty stdin (the clear), replacing C's selection.
owner_copy E-d15-empty "$RT" ""
owner_observe
E_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST bytes=$(wc -c < "$out/io/E-d15-empty.paste.out")"
E_LABEL=$Q_LABEL E_TRACE=$Q_TRACE E_SPID=$Q_SPID E_LIVE=$Q_LIVE
hb_say ""
hb_say "==== case C after E replaced its selection"
Q_LABEL=$C_LABEL Q_TRACE=$C_TRACE Q_SPID=$C_SPID Q_LIVE=$C_LIVE Q_CANARY=$C_CANARY
owner_end self
hb_scan "after C's owner was replaced" "$C_CANARY" "$NIX_BUILD_TOP" /tmp
hb_say ""
hb_say "==== case E teardown"
Q_LABEL=$E_LABEL Q_TRACE=$E_TRACE Q_SPID=$E_SPID Q_LIVE=$E_LIVE Q_CANARY=""
owner_end kill

# D1: TMPDIR is a directory this user cannot write (mode 0500).
mkdir -p "$W/owner-ro"
chmod 0500 "$W/owner-ro"
mkdir "$W/owner-ro/probe" 2> "$S/ro.err"
ro_st=$?
hb_say ""
hb_say "precondition D1: $W/owner-ro mode $(stat -c '%a %U' "$W/owner-ro"); mkdir inside it as $(id -un): exit $ro_st ($(cat "$S/ro.err"))"
# A prior selection, so the failed copy's effect on it is visible.
owner_copy P-prior "$W/owner-tmp" "hbprior-$(hb_hex)"
P_LABEL=$Q_LABEL P_TRACE=$Q_TRACE P_SPID=$Q_SPID P_LIVE=$Q_LIVE P_CANARY=$Q_CANARY
owner_copy D1-tmpdir-0500 "$W/owner-ro" "hbcanary-$(hb_hex)"
owner_observe
prior_kept=no
cmp -s <(printf '%s' "$P_CANARY") "$out/io/D1-tmpdir-0500.paste.out" && prior_kept=yes
hb_say "  after the failed copy the clipboard still holds the prior value ($P_CANARY): $prior_kept"
D1_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST match=$Q_MATCH prior-kept=$prior_kept"
owner_end kill
hb_say ""
hb_say "==== case P (prior selection) teardown"
Q_LABEL=$P_LABEL Q_TRACE=$P_TRACE Q_SPID=$P_SPID Q_LIVE=$P_LIVE Q_CANARY=$P_CANARY
owner_end kill

# D2: TMPDIR names a directory that does not exist.
owner_copy D2-tmpdir-missing "$W/owner-missing" "hbcanary-$(hb_hex)"
owner_observe
D2_RES="exit=[$Q_END] owner=[$Q_LIVE] paste=$Q_PASTE_ST match=$Q_MATCH"
owner_end kill

hb_say ""
hb_say "== teardown"
hb_stop "$HB_SWAY_PID" sway
chmod 0700 "$W/owner-ro"

hb_say "SUMMARY wl-copy (exit = the wl-copy command's own end; owner = background pid; paste = wl-paste status; match = pasted bytes equal the canary):"
hb_say "  A TMPDIR unset:            $A_RES"
hb_say "  B TMPDIR=fresh dir:        $B_RES"
hb_say "  C TMPDIR=XDG_RUNTIME_DIR:  $C_RES"
hb_say "  E D15, empty stdin:        $E_RES"
hb_say "  D1 TMPDIR mode 0500:       $D1_RES"
hb_say "  D2 TMPDIR missing:         $D2_RES"
hb_say "  buffer locations from the traces (mkdir / creat of the buffer):"
for t in A-unset B-tmpdir C-d15 E-d15-empty D1-tmpdir-0500 D2-tmpdir-missing; do
  hb_say "    $t: $(grep -E 'mkdir\(|creat\(|unlink\(|rmdir\(' "$out/traces/$t.trace" | grep -v -E '/dev/|/proc/' | sed -E 's/^[0-9]+ +[0-9:.]+ +//' | tr '\n' ';' | cut -c1-700)"
done
