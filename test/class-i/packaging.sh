# E9 on Linux, class I: the installed wrapper and the package built through
# overlays.default answer --version with an environment built from nothing;
# the wrapper's PATH is read from the installed file. Their PATH holds the
# real clipboard tools, so they run only here; --version starts no tool.

e9_fail=0
mkdir -p "$W/e9-home"
for label in wrapped overlayed; do
  if [ "$label" = wrapped ]; then exe=$HB_WRAPPED; else exe=$HB_OVERLAYED; fi
  hb_say "\$ env -i HOME=$W/e9-home $exe --version"
  env -i HOME="$W/e9-home" "$exe" --version > "$out/io/e9-$label.out" 2> "$out/io/e9-$label.err"
  st=$?
  hb_say "  exit status: $st; stdout: $(cat "$out/io/e9-$label.out"); stderr bytes: $(wc -c < "$out/io/e9-$label.err")"
  if [ "$st" = 0 ] && [ "$(cat "$out/io/e9-$label.out")" = "himitsu-bako 2.0.3" ] && [ ! -s "$out/io/e9-$label.err" ]; then
    hb_say "VERDICT E9 $label: answers --version as himitsu-bako 2.0.3"
  else
    hb_say "VERDICT E9 $label: FAILED"
    e9_fail=1
  fi
done

hb_say "the installed wrapper's PATH entries (store paths ending in /bin, read from $HB_WRAPPED):"
"$HB_PYTHON" -I -B -c '
import re, sys
data = open(sys.argv[1], "rb").read()
for p in sorted(set(re.findall(rb"/nix/store/[a-z0-9]{32}-[^/\x00:]+/bin", data))):
    print("  " + p.decode())
' "$HB_WRAPPED" > "$S/e9-path"
st=$?
hb_show "wrapper PATH entries" "$S/e9-path" 20
if [ "$st" != 0 ] || [ ! -s "$S/e9-path" ]; then
  hb_say "VERDICT E9 wrapper PATH: could not be read"
  e9_fail=1
fi

if [ "$e9_fail" != 0 ]; then
  hb_cleanup
  hb_say "BUILD RESULT: an E9 check failed"
  exit 1
fi
