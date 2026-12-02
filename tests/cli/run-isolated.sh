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
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --haskell) haskell=$(readlink -f "$2"); shift 2 ;;
    --go) go=$(readlink -f "$2"); shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done
[ -n "$haskell" ] || [ -n "$go" ] || { echo "need --haskell and/or --go" >&2; exit 2; }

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

binds=(--ro-bind /nix /nix)
for d in /usr /bin /lib /lib64 /etc/alternatives; do
  [ -e "$d" ] && binds+=(--ro-bind "$d" "$d")
done

impl_args=()
[ -n "$haskell" ] && impl_args+=(--impl "haskell=$scratch/bin/haskell-himitsu-bako")
[ -n "$go" ] && impl_args+=(--impl "go=$scratch/bin/go-himitsu-bako")

"$bwrap" --unshare-all --die-with-parent "${binds[@]}" \
  --tmpfs /tmp --tmpfs /run --proc /proc --dev /dev --bind "$scratch" "$scratch" \
  --chdir "$scratch" --clearenv \
  --setenv PATH /nonexistent --setenv HOME "$scratch/home" --setenv LANG C.UTF-8 \
  "$python" -I "$scratch/harness.py" --scratch "$scratch" \
  --python "$python" --age "$age" --age-keygen "$keygen" --fzf "$fzf" \
  "${impl_args[@]}" "${args[@]}"
