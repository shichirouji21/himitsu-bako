#!/bin/sh
# Runs an unpacked Linux archive on a system that has none of its tools, as
# that system's own sh and utilities see it (inside a container: no display).
#
#   other-linux.sh ARCHIVE_ROOT VERSION
#
# Shown: the launcher works under this sh; every bundled tool starts; and the
# program finds and uses the bundled age through the launcher, by reading a
# record that the bundled age wrote. The clipboard needs a display server and
# is not shown here.
set -eu
root=$1 version=$2
tools=$root/libexec/himitsu-bako/tools

# shellcheck disable=SC1091
. /etc/os-release
echo "on $PRETTY_NAME, sh is $(readlink -f /bin/sh)"
for t in age age-keygen fzf wl-copy wl-paste xclip himitsu-bako; do
  if command -v "$t"; then echo "FAIL: this system has $t itself"; exit 1; fi
done
[ "$("$root/bin/himitsu-bako" --version)" = "himitsu-bako $version" ]
# Each by itself: in a pipeline sh would take the last command's status for the tool's.
starts() { # TOOL OPTION
  said=$("$tools/$1" "$2" 2>&1) || { echo "FAIL: $1 does not start here (exit status $?): $said"; exit 1; }
  echo "starts: $1, $(echo "$said" | head -n 1)"
}
starts age --version
starts age-keygen --version
starts fzf --version
starts wl-copy --version
starts wl-paste --version
starts xclip -version

work=$(mktemp -d)
store=$work/store
mkdir -p "$store/secrets"
"$tools/age-keygen" 2> /dev/null | grep '^AGE-SECRET-KEY-' > "$store/identity.txt"
"$tools/age-keygen" -y "$store/identity.txt" > "$store/recipient.txt"
printf 'made-up\nmade-up value' | "$tools/age" -e -r "$(cat "$store/recipient.txt")" > "$store/secrets/secret.Made0001.age"
[ "$("$tools/age" -d -i "$store/identity.txt" "$store/secrets/secret.Made0001.age" | tail -n 1)" = "made-up value" ]

# Every record is decrypted to look for a name: this answer means that the program ran age on it.
said=$(SECRET_STORE_DIR=$store "$root/bin/himitsu-bako" absent 2>&1) && exit 1
[ "$said" = 'Error: secret "absent" was not found' ] || { echo "FAIL: $said"; exit 1; }
# The record itself is found and decrypted; only the clipboard is missing.
said=$(SECRET_STORE_DIR=$store DISPLAY=:9 "$root/bin/himitsu-bako" --timeout=0 made-up 2>&1) && exit 1
case $said in
  *"was not found"* | *age*) echo "FAIL: $said"; exit 1 ;;
esac
echo "a revealed secret stops at the clipboard: $said"
rm -rf "$work"
echo "ok   runs on $PRETTY_NAME"
