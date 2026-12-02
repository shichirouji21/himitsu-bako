# Changelog

## Unreleased

Rewritten in Haskell. The command line, store location, and file formats are unchanged: existing `identity.txt` and `secrets/*.age` files are used as they are, and secrets saved by this version can be read by 1.1.0. The published AUR packages still provide the Go 1.1.0 release.

* Build with GHC 9.10 and `cabal`, or with the Nix flake (same package, app, dev shell, and overlay outputs). `go install` is no longer the build path.
* Use the official `age` and `age-keygen` executables (tested with age 1.3.1); they are now runtime dependencies and are included in the Nix package.
* The clipboard cleaner receives the revealed value through a private pipe instead of a temporary file, reports `Clipboard will be cleared in Ns.` only after it is ready, and is not started for empty values. Without a clipboard reader that matches the tool that wrote (for example `clip.exe` alone), reveal warns that the clipboard will not be cleared.
* `--timeout` values above 9223372036 seconds are rejected (1.1.0 wrapped them around).
* On Linux, Wayland tools are used only in a Wayland session (`WAYLAND_DISPLAY`, or the default `wayland-0` socket) and X11 tools only in an X11 session, so an X11 session with `wl-clipboard` installed works. A Wayland session available only through an inherited `WAYLAND_SOCKET` descriptor is no longer used (1.1.0 passed that descriptor on by accident); X11 or Windows tools are used instead, or none.
* A clipboard tool that exits successfully without reading the whole value is treated as a failure.
* The PowerShell clipboard reader (Windows, and `powershell.exe` from Linux) returns the clipboard text exactly. 1.1.0 printed it as a PowerShell result, which added a line ending: saved values gained a newline and an unchanged clipboard was not cleared. A failed read is now an error.
* `SECRET_STORE_DIR` is used literally (glob characters no longer match other directories).
* The picker can select secrets whose names contain tabs or carriage returns (shown as `\t` and `\r`; a backslash in a name is shown doubled, so `a<TAB>b` and the literal name `a\tb` look different) and files whose paths contain line breaks; delete and rename refuse a choice that changed after it was listed.
* Saving no longer creates a new identity when `identity.txt` is missing but secrets exist, or when the `secrets` directory is a symbolic link and no identity exists yet.
* Changes to the store require private directories (owned directories are tightened to mode 700; links are never changed) and a private `identity.txt`; they are serialized with a lock, written to private staging files that are verified before they are moved into place, and refused when they would break another entry that depends on the changed one through a symbolic link.
* `recipient.txt` is rewritten only when it is missing or stale, and never through a link.
* Secret files that are not regular files are skipped with a warning instead of blocking; errors reading the `secrets` directory or running `age` stop the operation instead of being ignored.
* Tools started by `himitsu-bako` no longer inherit its other open file descriptors.
* macOS and Windows support is implemented but not yet verified on those systems.

## 1.1.0

* Delete saved secrets with `-d` (`--delete`) instead of `-r`.
* Rename saved secrets with `-r` (`--rename`).
* Remove the old `--remove` flag.

## 1.0.0

* First release.
* Save the current clipboard text as an encrypted secret with a chosen name (`-s`, `--save`).
* Reveal a saved secret to the clipboard via `fzf` (no argument) or by exact name (`himitsu-bako name`).
* Remove a saved secret via `fzf` (`-r`, `--remove`).
* Encrypt secrets with `filippo.io/age` using a locally generated X25519 identity stored at `identity.txt`.
* Store secrets under the platform's user config directory by default; override with `SECRET_STORE_DIR`.
* Cross-platform clipboard support: `pbcopy`/`pbpaste` on macOS, `wl-copy`/`wl-paste` on Linux Wayland, `xclip` or `xsel` on Linux X11, PowerShell or `clip.exe` on Windows.
* Auto-clear the clipboard 30 seconds after a reveal; configurable with `--timeout=N`, disable with `--timeout=0`. The cleaner only clears if the clipboard still contains the revealed secret.
* Sort the `fzf` picker alphabetically by secret name.
* Print the version with `--version` (`-v`).
