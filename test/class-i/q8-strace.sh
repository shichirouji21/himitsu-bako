# Q8: can a system-call trace run inside the venue's Nix sandbox?

hb_say "strace: $HB_STRACE ($("$HB_STRACE" -V 2>&1 | head -n1))"
mkdir -p "$W/q8"
tf=$out/traces/q8.trace
cmd="printf probe > $W/q8/f; cat $W/q8/f > /dev/null; ls $W/q8 > /dev/null"
hb_say "\$ env -i PATH=<builder PATH> HOME=$W/q8 strace -f -o $tf -e trace=%file,%desc,%process $BASH -c '$cmd'"
env -i PATH="$PATH" HOME="$W/q8" \
  "$HB_STRACE" -f -o "$tf" -e trace=%file,%desc,%process "$BASH" -c "$cmd" \
  > "$out/io/q8.out" 2> "$out/io/q8.err"
st=$?
hb_say "  exit status: $st"
hb_show "strace stderr" "$out/io/q8.err" 20

n_exec=$(grep -c 'execve(' "$tf" 2>/dev/null)
n_open=$(grep -c 'openat(' "$tf" 2>/dev/null)
n_lines=$(wc -l < "$tf" 2>/dev/null)
hb_say "  trace: ${n_lines:-0} lines, ${n_exec:-0} execve, ${n_open:-0} openat"
grep -E 'execve\(' "$tf" > "$S/q8.exec"
hb_show "execve lines" "$S/q8.exec" 10
grep -E "openat\(.*$W/q8" "$tf" > "$S/q8.open"
hb_show "openat lines on the probe's file" "$S/q8.open" 10
grep -E 'clone|fork|wait4|exit_group|\+\+\+' "$tf" > "$S/q8.proc"
hb_show "process lines" "$S/q8.proc" 12

if [ "$st" = 0 ] && [ "${n_exec:-0}" -gt 0 ] && [ "${n_open:-0}" -gt 0 ]; then
  hb_say "VERDICT Q8: yes, strace -f traces a command inside the sandbox (execve and openat recorded)"
else
  hb_say "VERDICT Q8: no, the trace did not run as expected (see above)"
fi
