# Does the baseline Nix package fail in an X11-only session because
# wl-clipboard is chosen? A throwaway Xvfb, WAYLAND_DISPLAY unset, an empty
# XDG_RUNTIME_DIR (no wayland-0). Never passes --clear-after; --timeout=0 on
# every reveal, so no cleaner is started.

Q=$W/x11
mkdir -p "$Q/home" "$Q/tmp" "$Q/xonly"
mkdir -m 0700 "$Q/run"
STORE=$Q/store
ln -s "$HB_XCLIP" "$Q/xonly/xclip"

hb_start_xvfb || hb_infra_fail "Xvfb did not start"

session=(HOME="$Q/home" XDG_RUNTIME_DIR="$Q/run" TMPDIR="$Q/tmp" SECRET_STORE_DIR="$STORE" DISPLAY="$HB_DISPLAY")
xenv=(env -i PATH="$PATH" HOME="$Q/home" DISPLAY="$HB_DISPLAY")
wrapped_env=(env -i PATH="$HB_COREUTILS/bin" "${session[@]}")
control_env=(env -i PATH="$Q/xonly" "${session[@]}")

hb_say "session: DISPLAY=$HB_DISPLAY; WAYLAND_DISPLAY unset; XDG_RUNTIME_DIR=$Q/run ($(stat -c '%a' "$Q/run"), entries: [$(ls -A "$Q/run")]); SECRET_STORE_DIR=$STORE"
hb_say "wrapped baseline: $HB_WRAPPED"
hb_say "  its wrapper's PATH prefix: $(grep -a -o -E '/nix/store/[a-z0-9]+-(fzf|wl-clipboard|xclip)[^:/]*/bin' "$HB_WRAPPED" | sort -u | tr '\n' ' ')"
hb_say "unwrapped baseline: $HB_UNWRAPPED"
hb_say "control PATH: $Q/xonly -> $(ls -l "$Q/xonly" | tail -n +2 | sed -E 's/.* (xclip -> .*)/\1/')"

# x11_run label stdin cmd...: run with the given stdin, outputs to files.
x11_run() {
  local label=$1 input=$2
  shift 2
  hb_say "\$ $*"
  hb_say "  stdin: $(printf '%q' "$input")"
  printf '%s' "$input" | "$@" > "$out/io/$label.out" 2> "$out/io/$label.err"
  Q_ST=$?
  hb_say "  exit status: $Q_ST"
  hb_show "$label stdout" "$out/io/$label.out" 10
  hb_show "$label stderr" "$out/io/$label.err" 20
}

# x11_xout label: what the X clipboard holds now, read with real xclip.
x11_xout() {
  x11_run "$1" "" timeout 10 "${xenv[@]}" "$HB_XCLIP" -selection clipboard -out
}

x11_owners() { hb_pids_matching xclip | tr '\n' ' '; }

x11_stop_owners() {
  local p
  for p in $(hb_pids_matching xclip); do hb_stop "$p" "xclip owner: $(hb_cmdline "$p")"; done
}

x11_traced() {
  local label=$1 input=$2 tf=$out/traces/$1.trace
  shift 2
  hb_say "\$ (traced) strace -f -s 256 -e trace=execve -o $tf $*"
  printf '%s' "$input" | "${wrapped_env[@]}" "$HB_STRACE" -f -s 256 -e trace=execve -o "$tf" "$@" \
    > "$out/io/$label.out" 2> "$out/io/$label.err"
  hb_say "  exit status: $?"
  grep -E 'execve\(.*= 0$' "$tf" | sed -E 's/^([0-9]+) +execve\("([^"]*)", (\[[^]]*\]).*/  \1 ran \2 argv=\3/' > "$S/$label.ran"
  hb_show "programs the traced run executed" "$S/$label.ran" 20
  hb_show "$label stderr" "$out/io/$label.err" 12
}

V=hbx11-$(hb_hex)
hb_say "synthetic value: $V; secret name: name"

hb_say "== S1: real xclip round trip"
x11_run s1-xclip-in "$V" "${xenv[@]}" "$HB_XCLIP" -selection clipboard -in
s1_in=$Q_ST
sleep 0.5
x11_xout s1-xclip-out
s1_out=$Q_ST
s1_match=no
cmp -s <(printf '%s' "$V") "$out/io/s1-xclip-out.out" && s1_match=yes
hb_say "  round trip matches the value: $s1_match; xclip owners now: $(x11_owners)"

hb_say "== S2: wrapped baseline, save (himitsu-bako -s, stdin 'name\\n'); the X clipboard holds the value"
x11_run s2-wrapped-save $'name\n' "${wrapped_env[@]}" "$HB_WRAPPED" -s
s2=$Q_ST
find "$STORE" -printf '%M %p\n' 2>&1 | sort -k2 > "$S/s2.store"
hb_show "store after S2" "$S/s2.store" 20
s2_secrets=$(find "$STORE/secrets" -name '*.age' 2>/dev/null | wc -l)
x11_traced s2t-wrapped-save-traced $'name\n' "$HB_WRAPPED" -s

hb_say "== S3: control, unwrapped baseline with PATH holding only xclip, saves the same clipboard"
x11_run s3-control-save $'name\n' "${control_env[@]}" "$HB_UNWRAPPED" -s
s3=$Q_ST
find "$STORE" -printf '%M %p\n' 2>&1 | sort -k2 > "$S/s3.store"
hb_show "store after S3" "$S/s3.store" 20
s3_file=$(find "$STORE/secrets" -name 'secret.*.age' 2>/dev/null | head -n1)
s3_payload=no
if [ -n "$s3_file" ]; then
  "$HB_AGE" -d -i "$STORE/identity.txt" "$s3_file" > "$out/io/s3-decrypt.out" 2> "$out/io/s3-decrypt.err"
  hb_say "  real age -d of $s3_file: exit $?"
  cmp -s <(printf 'name\n%s' "$V") "$out/io/s3-decrypt.out" && s3_payload=yes
fi
hb_say "  the secret exists with payload 'name\\n<value>': $s3_payload"

hb_say "== S4: the xclip owner is stopped; the X clipboard has no owner"
x11_stop_owners
x11_xout s4-xclip-out-empty

hb_say "== S5: wrapped baseline, reveal by name (himitsu-bako --timeout=0 name)"
x11_run s5-wrapped-reveal "" "${wrapped_env[@]}" "$HB_WRAPPED" --timeout=0 name
s5=$Q_ST
sleep 0.5
x11_xout s5-xclip-out
s5_out=$Q_ST
s5_match=no
cmp -s <(printf '%s' "$V") "$out/io/s5-xclip-out.out" && s5_match=yes
hb_say "  X clipboard holds the value after the wrapped reveal: $s5_match; xclip owners: [$(x11_owners)]; wl-copy processes: [$(hb_pids_matching wl-copy | tr '\n' ' ')]"
x11_traced s5t-wrapped-reveal-traced "" "$HB_WRAPPED" --timeout=0 name

hb_say "== S6: control, unwrapped baseline with PATH holding only xclip, reveals by name"
x11_run s6-control-reveal "" "${control_env[@]}" "$HB_UNWRAPPED" --timeout=0 name
s6=$Q_ST
sleep 0.5
x11_xout s6-xclip-out
s6_match=no
cmp -s <(printf '%s' "$V") "$out/io/s6-xclip-out.out" && s6_match=yes
hb_say "  X clipboard holds the value after the control reveal: $s6_match; xclip owners: [$(x11_owners)]"

hb_say "== S7: teardown"
x11_stop_owners
hb_stop "$HB_XVFB_PID" Xvfb

ran_wl=no
grep -q -E 'wl-paste' "$S/s2t-wrapped-save-traced.ran" 2>/dev/null \
  && grep -q -E 'wl-copy' "$S/s5t-wrapped-reveal-traced.ran" 2>/dev/null && ran_wl=yes
hb_say "SUMMARY: xclip round trip in=$s1_in out=$s1_out match=$s1_match; wrapped save exit=$s2 (secrets written: $s2_secrets); control save exit=$s3 payload=$s3_payload; wrapped reveal exit=$s5 (X clipboard got the value: $s5_match); control reveal exit=$s6 (X clipboard got the value: $s6_match); traced wrapped runs executed wl-paste and wl-copy: $ran_wl"
if [ "$s1_match" = yes ] && [ "$s2" != 0 ] && [ "$s2_secrets" = 0 ] && [ "$s3" = 0 ] && [ "$s3_payload" = yes ] \
  && [ "$s5" != 0 ] && [ "$s5_match" = no ] && [ "$s6" = 0 ] && [ "$s6_match" = yes ]; then
  hb_say "VERDICT: confirmed. In an X11-only session the wrapped baseline fails to save and to reveal while real xclip round-trips, and the same binary with only xclip on PATH succeeds."
else
  hb_say "VERDICT: NOT confirmed as stated; see the steps above."
fi
