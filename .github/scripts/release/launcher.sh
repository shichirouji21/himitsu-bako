#!/bin/sh
# himitsu-bako, as installed from a portable release archive.
#
# The archive keeps the program and the tools it runs side by side:
#   bin/himitsu-bako                    this launcher
#   libexec/himitsu-bako/himitsu-bako   the program
#   libexec/himitsu-bako/tools/         age, age-keygen, fzf (and on Linux
#                                       wl-copy, wl-paste, xclip)
# Like the Nix package's wrapper, the launcher puts the bundled tools ahead
# of PATH and starts the program with the arguments unchanged; nothing else
# in the environment is touched. The program looks its tools up on PATH
# (absolute entries only), so it uses these copies; its clipboard cleaner
# inherits the same PATH. pbcopy and pbpaste come from macOS itself.
#
# The archive may be moved anywhere and this file reached through symbolic
# links: the real location is resolved first. When PATH is unset, the shell's
# own default search path follows the bundled tools.

self=$0
case $self in
  */*) ;;
  *) self=./$self ;;
esac
while [ -L "$self" ]; do
  link=$(readlink -- "$self") || exit 127
  case $link in
    /*) self=$link ;;
    *) self=${self%/*}/$link ;;
  esac
done
dir=${self%/*}
[ -n "$dir" ] || dir=/
root=$(CDPATH='' cd -P -- "$dir/.." && pwd -P) || exit 127

case $root in
  *:*)
    printf '%s\n' "himitsu-bako: the installation directory must not contain ':' ($root)" >&2
    exit 127
    ;;
esac

libexec=$root/libexec/himitsu-bako
# shellcheck disable=SC2123 # PATH is meant
PATH=$libexec/tools${PATH:+:$PATH}
export PATH
exec "$libexec/himitsu-bako" "$@"
