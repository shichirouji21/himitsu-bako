# Q10 (xclip): what real xclip writes while it owns the selection. Throwaway
# Xvfb; the copy runs under strace -f with a unique synthetic canary on stdin.

Q=$W/q10x
mkdir -p "$Q/home" "$Q/tmp"
mkdir -m 0700 "$Q/run"
TR=trace=%file,%desc,%process,memfd_create,bind,connect

hb_start_xvfb || hb_infra_fail "Xvfb did not start"

envx=(env -i PATH="$PATH" HOME="$Q/home" XDG_RUNTIME_DIR="$Q/run" TMPDIR="$Q/tmp" DISPLAY="$HB_DISPLAY")
C=hbcanary-$(hb_hex)
tf=$out/traces/xclip-in.trace
hb_say "canary: $C"
hb_say "\$ printf %s <canary> | ${envx[*]} $HB_STRACE -f -y -s 64 -o $tf -e $TR $HB_XCLIP -selection clipboard -in"
printf '%s' "$C" | "${envx[@]}" "$HB_STRACE" -f -y -s 64 -o "$tf" -e "$TR" "$HB_XCLIP" -selection clipboard -in \
  > "$out/io/xclip-in.out" 2> "$out/io/xclip-in.err" &
spid=$!
hb_track "$spid"
p0=$(hb_wait_traced_exit "$tf" "$spid" 20)
hb_say "  xclip (pid $p0) ended: $(hb_trace_end "$tf" "$p0")"
hb_show "xclip stdout+stderr" "$out/io/xclip-in.err" 10
live=$(hb_trace_live "$tf" | tr '\n' ' ')
hb_say "  traced processes still alive (the selection owner): [$live]"
for p in $live; do hb_say "    $p: $(hb_cmdline "$p")"; hb_track "$p"; done
for i in $(seq 50); do
  timeout 5 "${envx[@]}" "$HB_XCLIP" -selection clipboard -out -target TARGETS > "$S/targets" 2> /dev/null && break
  sleep 0.1
done
hb_show "targets offered" "$S/targets" 10

hb_scan "xclip owner alive" "$C" "$NIX_BUILD_TOP" /tmp

ptf=$out/traces/xclip-out.trace
hb_say "\$ timeout 10 ${envx[*]} $HB_STRACE -f -y -o $ptf -e $TR $HB_XCLIP -selection clipboard -out"
timeout 10 "${envx[@]}" "$HB_STRACE" -f -y -s 64 -o "$ptf" -e "$TR" "$HB_XCLIP" -selection clipboard -out \
  > "$out/io/xclip-out.out" 2> "$out/io/xclip-out.err"
pst=$?
match=no
cmp -s <(printf '%s' "$C") "$out/io/xclip-out.out" && match=yes
hb_say "  xclip -out exit status: $pst; equal to the canary: $match"
hb_show "xclip -out stderr" "$out/io/xclip-out.err" 6
grep -E 'mkdir|O_CREAT|O_TMPFILE|unlink|rmdir|rename|memfd_create' "$ptf" > "$S/out.create"
hb_show "xclip -out's own creates/removes" "$S/out.create" 10

hb_say "== teardown"
for p in $live; do hb_stop "$p" "xclip owner"; done
for i in $(seq 100); do hb_alive "$spid" || break; sleep 0.1; done
hb_alive "$spid" && hb_stop "$spid" strace
wait "$spid" 2> /dev/null
hb_say "  strace exited with $?"
for p in $(grep -oE '^[0-9]+' "$tf" | sort -un); do hb_say "    traced pid $p: $(hb_trace_end "$tf" "$p")"; done
hb_scan "after the xclip owner ended" "$C" "$NIX_BUILD_TOP" /tmp
hb_trace_summary xclip-in "$tf" "$C"
hb_stop "$HB_XVFB_PID" Xvfb

creates=$(grep -E 'mkdir\(|O_CREAT|O_TMPFILE|creat\(|memfd_create|rename|link\(|bind\(' "$tf" | grep -v -E '= -1 ' | grep -c .)
hb_say "SUMMARY Q10 xclip: copy exited [$(hb_trace_end "$tf" "$p0")]; owner [$live]; paste exit $pst match $match; successful file-creating calls in the copy's trace: $creates"
