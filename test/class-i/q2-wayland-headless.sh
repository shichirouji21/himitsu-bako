# Q2: can real wl-copy/wl-paste run against a throwaway headless compositor
# inside the Nix sandbox? The compositor is sway-unwrapped, headless.

RT=$W/q2-run
mkdir -m 0700 "$RT"
mkdir -p "$W/q2-home"
hb_say "XDG_RUNTIME_DIR=$RT (mode $(stat -c '%a' "$RT"), owner $(stat -c '%U' "$RT"))"
hb_say "wl-clipboard: $HB_WLCOPY, $HB_WLPASTE"

hb_start_sway "$RT" || hb_infra_fail "sway-unwrapped did not start headless"

envw=(env -i PATH="$PATH" HOME="$W/q2-home" XDG_RUNTIME_DIR="$RT" WAYLAND_DISPLAY="$HB_WAYLAND_DISPLAY")
V=hbq2-$(hb_hex)
hb_say "synthetic value: $V"

hb_say "\$ printf %s <value> | ${envw[*]} $HB_WLCOPY"
printf '%s' "$V" | "${envw[@]}" "$HB_WLCOPY" > "$out/io/q2-copy.out" 2> "$out/io/q2-copy.err"
copy_st=$?
hb_say "  exit status: $copy_st"
hb_show "wl-copy stderr" "$out/io/q2-copy.err" 20
sleep 0.5
owners=$(hb_pids_matching wl-copy | tr '\n' ' ')
hb_say "  wl-copy processes owning the selection: [$owners]"
for p in $owners; do hb_say "    $p: $(hb_cmdline "$p")"; hb_track "$p"; done

hb_say "\$ timeout 10 ${envw[*]} $HB_WLPASTE --list-types"
timeout 10 "${envw[@]}" "$HB_WLPASTE" --list-types > "$out/io/q2-types.out" 2> "$out/io/q2-types.err"
hb_say "  exit status: $?"
hb_show "offered types" "$out/io/q2-types.out" 10
hb_show "stderr" "$out/io/q2-types.err" 10

hb_say "\$ timeout 10 ${envw[*]} $HB_WLPASTE --no-newline"
timeout 10 "${envw[@]}" "$HB_WLPASTE" --no-newline > "$out/io/q2-paste.out" 2> "$out/io/q2-paste.err"
paste_st=$?
hb_say "  exit status: $paste_st"
hb_show "wl-paste stdout" "$out/io/q2-paste.out" 5
hb_show "wl-paste stderr" "$out/io/q2-paste.err" 10
match=no
cmp -s <(printf '%s' "$V") "$out/io/q2-paste.out" && match=yes
hb_say "  pasted bytes equal the value: $match"

hb_say "== teardown"
for p in $owners; do hb_stop "$p" "wl-copy owner"; done
hb_stop "$HB_SWAY_PID" sway

if [ "$copy_st" = 0 ] && [ "$paste_st" = 0 ] && [ "$match" = yes ]; then
  hb_say "VERDICT Q2: yes. Real wl-copy/wl-paste round-trip a value through a headless sway-unwrapped inside the sandbox."
else
  hb_say "VERDICT Q2: no, the round trip did not work (see above)."
fi
