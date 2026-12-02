#!/usr/bin/env bash
# Run the CLI characterization/differential suite inside an isolated
# bubblewrap sandbox (Linux only).
#
#   tests/cli/run-isolated.sh --haskell PATH [--go PATH] [harness options]
#
# The sandbox has no network (so no abstract X11 socket), private /tmp and
# /run (so no X11 or Wayland socket), a cleared environment and a PATH that
# contains only substitute clipboard tools plus the tools named below. The
# real clipboard, the real secret store and $HOME are unreachable.
# Required on the host PATH: bwrap, python3, age, age-keygen, fzf.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
haskell=""
go=""
packaged=""
proc_mount=(--proc /proc)
shim=""
pwsh=""
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --haskell) haskell=$(readlink -f "$2"); shift 2 ;;
    --go) go=$(readlink -f "$2"); shift 2 ;;
    --packaged) packaged="$2"; shift 2 ;;
    # Real PowerShell (pwsh) for the PowerShell reader framing check; the
    # scenario is N/A without it.
    --pwsh) pwsh=$(readlink -f "$2"); args+=(--pwsh "$pwsh"); shift 2 ;;
    # Run without /proc (descriptor-isolation witness).
    --no-proc) proc_mount=(); args+=(--no-proc); shift ;;
    # Build an LD_PRELOAD shim whose close_range always fails with ENOSYS.
    --close-range-shim) shim=yes; shift ;;
    *) args+=("$1"); shift ;;
  esac
done
[ -n "$haskell" ] || [ -n "$go" ] || [ -n "$packaged" ] || { echo "need --haskell, --go or --packaged" >&2; exit 2; }

resolve() { local p; p=$(command -v "$1") || { echo "missing tool: $1" >&2; exit 2; }; readlink -f "$p"; }
bwrap=$(resolve bwrap)
python=$(resolve python3)
age=$(resolve age)
keygen=$(resolve age-keygen)
fzf=$(resolve fzf)

scratch=$(mktemp -d "${TMPDIR:-/tmp}/hb-cli.XXXXXX")
chmod 700 "$scratch"
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch/bin"
[ -n "$haskell" ] && cp "$haskell" "$scratch/bin/haskell-himitsu-bako"
[ -n "$go" ] && cp "$go" "$scratch/bin/go-himitsu-bako"
cp "$here/harness.py" "$scratch/harness.py"
cp "$here/../../scripts/go-rollback-check" "$scratch/go-rollback-check"
# POSIX tools for running shell scripts inside the sandbox.
posix_path=""
for tool in sh find grep id basename cat chmod mkdir cmp rm rmdir uname printf stat readlink; do
  d=$(dirname "$(resolve "$tool")")
  case ":$posix_path:" in *":$d:"*) ;; *) posix_path="${posix_path:+$posix_path:}$d" ;; esac
done

# Read-only fixture: an existing store whose permissive directories cannot
# be tightened inside the sandbox (synthetic identity and record).
fixture="$scratch/ro-store"
mkdir -p "$fixture/secrets"
"$keygen" 2>/dev/null | grep '^AGE-SECRET-KEY-1' > "$fixture/identity.txt"
chmod 600 "$fixture/identity.txt"
printf 'fixture\nread-only fixture value' | "$age" -e -r "$("$keygen" -y "$fixture/identity.txt")" > "$fixture/secrets/fixture.age"
chmod 755 "$fixture" "$fixture/secrets"

# An LD_PRELOAD shim whose readlink fails (EIO) for paths ending in
# $HB_FAIL_READLINK, so a test can make one symbolic link unreadable to
# the dependency scan while files stay readable through it.
cc=$(resolve cc)
printf '%s\n' '#define _GNU_SOURCE' '#include <dlfcn.h>' '#include <errno.h>' '#include <stdlib.h>' '#include <string.h>' '#include <unistd.h>' \
  'static int hit(const char *p) { const char *s = getenv("HB_FAIL_READLINK"); size_t n, m;' \
  '  if (!s || !*s || !p) return 0; n = strlen(p); m = strlen(s); return n >= m && strcmp(p + n - m, s) == 0; }' \
  'ssize_t readlink(const char *p, char *b, size_t z) { static ssize_t (*real)(const char *, char *, size_t);' \
  '  if (hit(p)) { errno = EIO; return -1; } if (!real) real = (ssize_t (*)(const char *, char *, size_t))dlsym(RTLD_NEXT, "readlink"); return real(p, b, z); }' \
  'ssize_t readlinkat(int d, const char *p, char *b, size_t z) { static ssize_t (*real)(int, const char *, char *, size_t);' \
  '  if (hit(p)) { errno = EIO; return -1; } if (!real) real = (ssize_t (*)(int, const char *, char *, size_t))dlsym(RTLD_NEXT, "readlinkat"); return real(d, p, b, z); }' \
  > "$scratch/readlink-shim.c"
"$cc" -shared -fPIC -o "$scratch/readlink-fail.so" "$scratch/readlink-shim.c" -ldl
args+=(--readlink-shim "$scratch/readlink-fail.so")

if [ -n "$shim" ]; then
  printf '%s\n' '#include <errno.h>' \
    'int close_range(unsigned int first, unsigned int last, int flags)' \
    '{ (void)first; (void)last; (void)flags; errno = ENOSYS; return -1; }' > "$scratch/shim.c"
  "$cc" -shared -fPIC -o "$scratch/close-range-enosys.so" "$scratch/shim.c"
  args+=(--close-range-shim "$scratch/close-range-enosys.so")
fi

binds=(--ro-bind /nix /nix)
for d in /usr /bin /lib /lib64 /etc/alternatives; do
  [ -e "$d" ] && binds+=(--ro-bind "$d" "$d")
done
# PowerShell looks up the current user; give it a synthetic one-line
# /etc/passwd (only in --pwsh mode; the host's file is not exposed).
if [ -n "$pwsh" ]; then
  printf 'hb:x:%s:%s::%s:/nonexistent\n' "$(id -u)" "$(id -g)" "$scratch/home" > "$scratch/passwd"
  binds+=(--ro-bind "$scratch/passwd" /etc/passwd)
fi

impl_args=()
[ -n "$haskell" ] && impl_args+=(--impl "haskell=$scratch/bin/haskell-himitsu-bako")
[ -n "$go" ] && impl_args+=(--impl "go=$scratch/bin/go-himitsu-bako")
# The packaged wrapper is used in place (it execs its store neighbour).
[ -n "$packaged" ] && impl_args+=(--impl "packaged=$packaged")

"$bwrap" --unshare-all --die-with-parent "${binds[@]}" \
  --tmpfs /tmp --tmpfs /run "${proc_mount[@]}" --dev /dev --bind "$scratch" "$scratch" --ro-bind "$fixture" "$fixture" \
  --chdir "$scratch" --clearenv \
  --setenv PATH /nonexistent --setenv HOME "$scratch/home" --setenv LANG C.UTF-8 \
  "$python" -I "$scratch/harness.py" --scratch "$scratch" \
  --python "$python" --age "$age" --age-keygen "$keygen" --fzf "$fzf" --ro-store "$fixture" \
  --posix-path "$posix_path" --rollback-check "$scratch/go-rollback-check" --bwrap "$bwrap" \
  "${impl_args[@]}" "${args[@]}"
