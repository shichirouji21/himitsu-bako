# Helpers for the class-I probes of nix/class-i.nix (docs/contract.md, Test safety).
#
# Sourced by the builder of a sandboxed Nix build on Linux, never
# anywhere else. The builder calls hb_safe9 before anything else, then
# hb_begin; every tool is started by absolute path with an environment built
# by `env -i`; evidence goes to $out/report.txt and to the build log.

# SAFE-9: the host paths come from test/harness/safe9-host-paths.txt, the one
# list that test/harness/hbh/sandbox.py reads too ($hbHostPaths in the builder).
HB_HOST_PATHS=()
[ -n "${hbHostPaths-}" ] && [ -r "$hbHostPaths" ] && mapfile -t HB_HOST_PATHS < "$hbHostPaths"
# Entries without which the list cannot vouch for isolation.
HB_ESSENTIAL=(/home /root /run/user /run/current-system /usr/bin /tmp/.X11-unix)
HB_SAFE9_PASSED=

# hb_safe9 [extra path...]: status 1 (refusal) when the list is empty or lacks
# an essential entry, or when a host path, or an extra path given, is
# reachable from here (as os.path.lexists sees it). On success, and only when
# called directly in the builder shell (not in a subshell), it records the
# pass that hb_isolated requires.
hb_safe9() {
  local p e found
  if [ "${#HB_HOST_PATHS[@]}" = 0 ]; then
    echo "SAFE-9 refused: the host path list is empty or missing"
    return 1
  fi
  for e in "${HB_ESSENTIAL[@]}"; do
    found=
    for p in "${HB_HOST_PATHS[@]}"; do [ "$p" = "$e" ] && found=1; done
    if [ -z "$found" ]; then
      echo "SAFE-9 refused: the host path list lacks $e"
      return 1
    fi
  done
  for p in "${HB_HOST_PATHS[@]}" "$@"; do
    if [ -e "$p" ] || [ -L "$p" ]; then
      echo "SAFE-9 refused: $p is reachable; this is not an isolated build"
      return 1
    fi
  done
  echo "SAFE-9 ok (${#HB_HOST_PATHS[@]} host paths checked)"
  HB_SAFE9_PASSED=$$
  return 0
}

# hb_isolated: true only in the builder of a sandboxed build that passed
# SAFE-9 itself: the pass was recorded by the builder shell (a pass in a
# subshell does not reach it), the builder is PID 1 of its own PID namespace
# (never true outside a sandbox; $$ keeps that value in subshells), and the
# build's top directory exists. Everything below that starts, stops or sweeps
# processes refuses unless this holds.
hb_isolated() {
  [ -n "${HB_SAFE9_PASSED-}" ] && [ "$HB_SAFE9_PASSED" = "$$" ] && [ "$$" = 1 ] \
    && [ -n "${NIX_BUILD_TOP-}" ] && [ -d "$NIX_BUILD_TOP" ]
}

hb_require_isolation() {
  if ! hb_isolated; then
    echo "class-I library: refusing $1: SAFE-9 did not pass in this shell, or this is not the builder (PID 1) of a sandboxed build" >&2
    return 1
  fi
}

# ------------------------------------------------------------------ report

# hb_say text: one report line, also in the build log. The builder's PATH,
# printed once by hb_begin, is abbreviated as <builder PATH>.
hb_say() {
  local m="$*"
  [ -n "${HB_BPATH-}" ] && m=${m//"$HB_BPATH"/<builder PATH>}
  printf '%s\n' "$m" >> "$REPORT"
  printf '%s\n' "$m" >&2
}

# hb_show label file [max lines]: a file's content, indented.
hb_show() {
  local label=$1 file=$2 max=${3:-40} n
  if [ ! -e "$file" ]; then
    hb_say "  [$label: no file]"
    return
  fi
  n=$(wc -l < "$file")
  if [ ! -s "$file" ]; then
    hb_say "  [$label: empty]"
    return
  fi
  if [ "$n" -gt "$max" ]; then
    hb_say "  [$label: $(wc -c < "$file") bytes, $n lines, first $max shown]"
  else
    hb_say "  [$label: $(wc -c < "$file") bytes, $n lines]"
  fi
  head -n "$max" "$file" | sed 's/^/  | /' | while IFS= read -r line; do hb_say "$line"; done
}

hb_hex() { od -An -N8 -tx1 /dev/urandom | tr -d ' \n'; }

# hb_begin name safe9-message: switch off stdenv's errexit, make $out.
hb_begin() {
  hb_require_isolation hb_begin || exit 1
  set +e +u
  set +o pipefail
  HB_NAME=$1
  mkdir -p "$out/io" "$out/traces"
  REPORT=$out/report.txt
  : > "$REPORT"
  # W: work directories, inside the build's temp dir. S: the probe's own
  # scratch files (listings, excerpts), kept out of every scanned directory.
  W=$NIX_BUILD_TOP/w
  S=$out/scratch
  mkdir -p "$W" "$S"
  HB_TRACKED=()
  HB_INFRA_FAIL=0
  hb_say "== class-I probe: $HB_NAME =="
  hb_say "$2"
  hb_say "builder pid $$; $(id); $(uname -srm)"
  hb_say "NIX_BUILD_TOP=$NIX_BUILD_TOP; builder TMPDIR=${TMPDIR-unset}; HOME=${HOME-unset}"
  hb_say "/tmp in the sandbox: $(stat -c '%A %U' /tmp 2>&1); entries: $(ls -A /tmp 2>&1 | tr '\n' ' ')"
  hb_say "builder PATH (the PATH given to tools below as <builder PATH>): $PATH"
  HB_BPATH=$PATH
  trap 'hb_st=$?; hb_cleanup; rm -rf "$S"; exit $hb_st' EXIT
}

# ---------------------------------------------------------------- processes

# hb_alive pid: the process exists and is not a zombie.
hb_alive() {
  local s
  [ -r "/proc/$1/stat" ] || return 1
  s=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  [ -n "$s" ] || return 1
  s=${s##*) }
  s=${s%% *}
  [ "$s" != Z ]
}

hb_cmdline() { tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null; }

# hb_procs: every live process of this sandbox but the builder itself.
hb_procs() {
  local d pid
  hb_require_isolation hb_procs || return 1
  for d in /proc/[0-9]*; do
    pid=${d#/proc/}
    [ "$pid" = "$$" ] && continue
    [ "$pid" = "$BASHPID" ] && continue
    hb_alive "$pid" || continue
    echo "$pid $(hb_cmdline "$pid")"
  done
}

# hb_pids_matching substring: live pids whose command line contains it.
hb_pids_matching() {
  local d pid
  hb_require_isolation hb_pids_matching || return 1
  for d in /proc/[0-9]*; do
    pid=${d#/proc/}
    [ "$pid" = "$$" ] && continue
    [ "$pid" = "$BASHPID" ] && continue
    hb_alive "$pid" || continue
    case "$(hb_cmdline "$pid")" in
      *"$1"*) echo "$pid" ;;
    esac
  done
}

hb_track() { HB_TRACKED+=("$@"); }

# hb_stop pid label: SIGTERM, up to 5 s, then SIGKILL; reap our own children.
hb_stop() {
  local pid=$1 label=${2:-process} i how=TERM
  hb_require_isolation hb_stop || return 1
  [ -n "$pid" ] || return 0
  if ! hb_alive "$pid"; then
    wait "$pid" 2>/dev/null
    return 0
  fi
  kill -TERM "$pid" 2>/dev/null
  for i in $(seq 50); do hb_alive "$pid" || break; sleep 0.1; done
  if hb_alive "$pid"; then
    how=KILL
    kill -KILL "$pid" 2>/dev/null
    for i in $(seq 50); do hb_alive "$pid" || break; sleep 0.1; done
  fi
  wait "$pid" 2>/dev/null
  if hb_alive "$pid"; then
    hb_say "  stop $label (pid $pid): STILL ALIVE after SIGKILL"
    return 1
  fi
  hb_say "  stopped $label (pid $pid) with SIG$how"
}

# hb_wait_gone pid seconds: wait for a process to end by itself.
hb_wait_gone() {
  local pid=$1 t=${2:-5} i
  for i in $(seq $((t * 10))); do hb_alive "$pid" || { wait "$pid" 2>/dev/null; return 0; }; sleep 0.1; done
  return 1
}

hb_cleanup() {
  local pid line left=0
  hb_require_isolation hb_cleanup || return 1
  [ -n "${HB_CLEANED-}" ] && return 0
  HB_CLEANED=1
  for pid in "${HB_TRACKED[@]}"; do
    hb_alive "$pid" && hb_stop "$pid" "tracked"
  done
  # Sweep: nothing this build started may outlive it.
  while read -r line; do
    [ -n "$line" ] || continue
    left=1
    hb_say "  leftover process: $line"
    hb_stop "${line%% *}" leftover
  done < <(hb_procs)
  if [ "$left" = 0 ]; then
    hb_say "processes left at the end: none"
  fi
}

# hb_finish: stop everything, report, exit 0 unless infrastructure failed.
hb_finish() {
  hb_cleanup
  if [ "$HB_INFRA_FAIL" != 0 ]; then
    hb_say "BUILD RESULT: infrastructure failure (see above); failing the build"
    exit 1
  fi
  hb_say "BUILD RESULT: probe completed"
  exit 0
}

hb_infra_fail() {
  hb_say "INFRASTRUCTURE FAILURE: $*"
  HB_INFRA_FAIL=1
  hb_finish
}

# ------------------------------------------------------------ display servers

# hb_start_xvfb: a throwaway Xvfb; sets HB_DISPLAY and HB_XVFB_PID.
hb_start_xvfb() {
  local fdfile=$W/xvfb.displayfd i
  : > "$fdfile"
  env -i PATH="$PATH" HOME="$W/xvfb-home" \
    "$HB_XVFB" -displayfd 3 -nolisten tcp -screen 0 320x240x24 \
    3> "$fdfile" > "$out/xvfb.log" 2>&1 &
  HB_XVFB_PID=$!
  hb_track "$HB_XVFB_PID"
  for i in $(seq 150); do [ -s "$fdfile" ] && break; hb_alive "$HB_XVFB_PID" || break; sleep 0.1; done
  if [ ! -s "$fdfile" ]; then
    hb_say "Xvfb did not report a display (pid $HB_XVFB_PID)"
    hb_show xvfb.log "$out/xvfb.log" 60
    return 1
  fi
  HB_DISPLAY=":$(tr -dc 0-9 < "$fdfile")"
  hb_say "Xvfb started: pid $HB_XVFB_PID, DISPLAY=$HB_DISPLAY ($HB_XVFB)"
  hb_say "  /tmp/.X11-unix now: $(ls -la /tmp/.X11-unix 2>&1 | tr '\n' ' ')"
}

# hb_wayland_socket dir: the name of the first wayland-N socket in dir.
hb_wayland_socket() {
  local f
  for f in "$1"/wayland-*; do
    case "$f" in
      *.lock) ;;
      *) if [ -S "$f" ]; then echo "${f##*/}"; return 0; fi ;;
    esac
  done
}

# hb_start_sway runtime-dir: a throwaway headless sway; sets HB_WAYLAND_DISPLAY
# and HB_SWAY_PID.
hb_start_sway() {
  local rt=$1 i s=
  mkdir -p "$W/sway-home"
  printf 'xwayland disable\n' > "$W/sway.conf"
  hb_say "sway config: $(tr '\n' ';' < "$W/sway.conf")"
  env -i PATH="$PATH" HOME="$W/sway-home" XDG_RUNTIME_DIR="$rt" \
    WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman \
    "$HB_SWAY" -c "$W/sway.conf" -d > "$out/sway.log" 2>&1 &
  HB_SWAY_PID=$!
  hb_track "$HB_SWAY_PID"
  for i in $(seq 150); do
    s=$(hb_wayland_socket "$rt")
    [ -n "$s" ] && break
    hb_alive "$HB_SWAY_PID" || break
    sleep 0.1
  done
  if [ -z "$s" ] || ! hb_alive "$HB_SWAY_PID"; then
    hb_say "sway did not come up (pid $HB_SWAY_PID, alive: $(hb_alive "$HB_SWAY_PID" && echo yes || echo no))"
    grep -n -i -E 'error|fail|unable|cannot|could not' "$out/sway.log" | head -n 40 > "$S/sway.err"
    hb_show "sway.log error lines" "$S/sway.err" 40
    tail -n 40 "$out/sway.log" > "$S/sway.tail"
    hb_show "sway.log tail" "$S/sway.tail" 40
    return 1
  fi
  sleep 1
  if ! hb_alive "$HB_SWAY_PID"; then
    hb_say "sway exited right after creating its socket"
    tail -n 40 "$out/sway.log" > "$S/sway.tail"
    hb_show "sway.log tail" "$S/sway.tail" 40
    return 1
  fi
  HB_WAYLAND_DISPLAY=$s
  hb_say "sway started: pid $HB_SWAY_PID, WAYLAND_DISPLAY=$s in XDG_RUNTIME_DIR=$rt ($HB_SWAY)"
  grep -E 'Running compositor|Starting backend|Using renderer|Creating (pixman|renderer)|data.control|Loading config' "$out/sway.log" | head -n 12 > "$S/sway.key"
  hb_show "sway.log key lines" "$S/sway.key" 12
  hb_say "  XDG_RUNTIME_DIR now: $(ls -la "$rt" | tr '\n' ' ')"
}

# ------------------------------------------------------------------ evidence

# hb_scan label canary dir...: list every entry under the directories and
# name the files that contain the canary.
hb_scan() {
  local label=$1 canary=$2 d hits
  shift 2
  hb_say "-- scan [$label] of: $*"
  for d in "$@"; do
    if [ ! -e "$d" ]; then
      hb_say "  $d: does not exist"
      continue
    fi
    find "$d" -xdev -mindepth 1 -printf '%M %u %6s %p\n' 2>&1 | sort -k4 > "$S/scan.list"
    hb_show "entries under $d" "$S/scan.list" 120
  done
  if [ -n "$canary" ]; then
    hits=$(grep -rlF -D skip -e "$canary" "$@" 2>/dev/null)
    if [ -n "$hits" ]; then
      hb_say "  canary found in: $(echo "$hits" | tr '\n' ' ')"
    else
      hb_say "  canary found in: no file"
    fi
  fi
}

# hb_trace_first_pid trace: the pid of the traced command.
hb_trace_first_pid() {
  local l
  [ -s "$1" ] || return 0
  read -r l < "$1"
  echo "${l%% *}"
}

# hb_trace_end trace pid: "exited with N" or "killed by SIG..." once it ended.
# Lines are "PID [HH:MM:SS.usec] syscall..." (timestamps with strace -tt).
hb_trace_end() {
  grep -E "^$2 +([0-9:.]+ +)?\+\+\+ (exited with|killed by)" "$1" | head -n1 \
    | sed -E 's/^[0-9]+ +([0-9:.]+ +)?\+\+\+ (.*) \+\+\+$/\2/'
}

# hb_trace_live trace: traced processes still alive.
hb_trace_live() {
  local p
  for p in $(grep -oE '^[0-9]+' "$1" | sort -un); do
    [ -n "$(hb_trace_end "$1" "$p")" ] && continue
    hb_alive "$p" && echo "$p"
  done
}

# hb_wait_traced_exit trace strace-pid seconds: wait for the traced command
# itself (not its background children) to end; prints its pid.
hb_wait_traced_exit() {
  local tf=$1 spid=$2 t=${3:-20} i p0=
  for i in $(seq $((t * 10))); do
    [ -z "$p0" ] && p0=$(hb_trace_first_pid "$tf")
    if [ -n "$p0" ] && [ -n "$(hb_trace_end "$tf" "$p0")" ]; then
      echo "$p0"
      return 0
    fi
    hb_alive "$spid" || break
    sleep 0.1
  done
  echo "$p0"
  return 1
}

# hb_trace_summary label trace [canary]: the lines that create, remove or
# rename files, start programs, bind sockets, and those carrying the canary.
hb_trace_summary() {
  local label=$1 tf=$2 canary=${3-}
  hb_say "-- trace [$label]: $tf ($(wc -l < "$tf") lines)"
  grep -E 'execve\(.*= 0$|execve\(.*<unfinished' "$tf" > "$S/t.exec"
  hb_show "execve that succeeded" "$S/t.exec" 30
  grep -E 'execve\(.*= -1' "$tf" | sed -E 's/execve\(("[^"]*").*(= -1 [A-Z]+).*/execve(\1 ...) \2/' > "$S/t.execfail"
  hb_show "execve that failed (PATH search)" "$S/t.execfail" 30
  grep -E 'mkdir|O_CREAT|O_TMPFILE|creat\(|unlink|rmdir|rename|link\(|linkat|symlink|truncate|memfd_create|mknod|bind\(' "$tf" > "$S/t.create"
  hb_show "create/remove/rename/memfd/bind" "$S/t.create" 80
  grep -E '(open|openat|openat2)\(.*(O_WRONLY|O_RDWR)' "$tf" | grep -v -E 'O_CREAT|/dev/null|/dev/tty' > "$S/t.wr"
  hb_show "other opens for writing" "$S/t.wr" 30
  grep -E 'connect\(' "$tf" | grep -E 'AF_UNIX' > "$S/t.conn"
  hb_show "unix-socket connects" "$S/t.conn" 20
  grep -E '\+\+\+ (exited|killed)|--- SIG' "$tf" > "$S/t.exit"
  hb_show "signals and exits" "$S/t.exit" 30
  if [ -n "$canary" ]; then
    grep -F -e "${canary:0:14}" "$tf" > "$S/t.canary"
    hb_show "lines carrying the canary" "$S/t.canary" 30
  fi
}
