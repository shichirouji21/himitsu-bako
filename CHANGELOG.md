# Changelog

## Unreleased

* New on macOS: the identity of a new store, the key to all its secrets, is protected by the Mac's Secure Enclave. It lies in `identity.enclave` in place of `identity.txt`, only this Mac can open it, and macOS asks for Touch ID or the password once for each command that needs it. No Apple signature, Keychain item or setup is needed, with Nix, mise or the archive.
* New on macOS: `--backup FILE` writes a backup of the identity, encrypted with a passphrase, which `age` alone can open on any machine; `--restore FILE` puts it into a store without an identity, on a new Mac for example; `--migrate` protects the identity of an existing store and then removes `identity.txt`. **Make a backup: if the Mac is lost, erased or repaired, a protected identity without a backup is lost, and all secrets with it.**
* Changed on macOS: the first save into a new store asks in the terminal whether to make a backup. A script can therefore no longer create a store there; saves into an existing store take the name from a pipe as before.
* Changed on macOS: in a store that has secrets and no identity, every command gives the same explanation. Reveal, rename and delete said `open <path>: no such file or directory` before.
* Upgrading: an existing store on macOS works as before, without a question, until you run `--migrate`. Do not migrate a store directory that several machines share. Copies of `identity.txt` in backups and snapshots still hold the key after a migration.
* Rolling back: a store with `identity.txt` works with both versions. A protected store does not open in 2.0.3 or earlier; `docs/storage-and-encryption.md` has the commands that turn a backup into an `identity.txt` again. Do not use 1.1.0 on a protected store: it creates a second identity there. A command of this version then refuses, and `--migrate` says how many secrets each of the two opens.
* Unchanged: Linux, in every respect; on macOS the secrets' files, the other commands and their messages.

## 2.0.3

* Fixed: licence notices in the release archives. In 2.0.2 the notices of 16 of GHC's libraries (`bytestring`, `containers`, `time` and others) held the text of the compiler's licence instead of the library's own, and `time` was named BSD-3-Clause where it is BSD-2-Clause.
* Added to the archives: notices of projects whose code is inside another component and that 2.0.2 did not name, among them works inside `age`, `age-keygen`, `fzf` and GHC's libraries; extracts of the holders named in single source files; the program's own source and the scripts of the build, beside the source of GMP, so that the program can be linked with another GMP.
* Every notice comes from its own project's source, and the release checks fetch these sources again and compare. `.github/scripts/release/README.md` says how, and what such a check cannot show.
* `age` and `age-keygen` for ARM64 contain a file of their language's standard library that names code of the Linux kernel under the GPL, version 2, as its basis. They are the official executables, as before; `licenses/NOTICE.md` in the archive has the details.
* macOS on Intel is retired. From this version on there is no release archive for it, and the flake has no output for `x86_64-darwin`; the package's metadata does not list it either. 2.0.2 is the last release with an archive for Intel Macs. It stays available as it is, with the notices described above, and is not supported. On an Intel Mac name version 2.0.2 before upgrading with mise: `mise use -g github:shichirouji21/himitsu-bako@2.0.2`. `docs/installation.md` has more.
* Installing with mise needs mise 2026.1.9 or later. An older one cannot extract the archives and stops with an error; nothing is installed. This holds for the archives of 2.0.2 as well.
* The commands for installing by hand say so when there is no archive for the machine.
* Three modules carry the notices of the projects whose code they follow: `src/HimitsuBako/Core/Bech32.hs` that of age's bech32 package (MIT), `src/HimitsuBako/Core/Args.hs` and `src/HimitsuBako/Shell/Files.hs` that of a standard library (BSD 3-Clause).
* Unchanged: the command line, the messages and the store format are those of 2.0.2. Upgrading or rolling back is installing the other version.

## 2.0.2

* Release archives: this and later releases carry one archive for each supported platform (macOS on Apple silicon and Intel, Linux on ARM64 and x86-64) with `SHA256SUMS`. An archive needs nothing else installed: it brings `age`, `age-keygen` and `fzf`, and on Linux `wl-clipboard` and `xclip`. `mise use -g github:shichirouji21/himitsu-bako` installs it; `docs/installation.md` has the commands for installing by hand, what was tested and the limits. Earlier releases have no such archives.
* The archives carry the licence text of everything inside them and the source where a licence asks for it.
* Fixed on macOS: a Ctrl-C, SIGTERM or SIGHUP sent to a command that had been waiting for a moment, at a prompt or for a tool, could be without effect until a second one came. On hosted Intel macOS machines it happened to about one signal in 1,000; 2.0.0 and 2.0.1 have it, 1.1.0 does not. It came after a garbage collection that the Haskell runtime does while the program waits; that collection is now turned off.
* Documentation: the README lists the supported platforms, the installation guide covers the archives, and `docs/releasing.md` describes how a release is made.
* Documentation: two limitations that 2.0.0 and 2.0.1 have too are now stated in `docs/contract.md` and `docs/maintainer.md`. When a second, different signal comes before the first has reached the program's handler, which a slow disk can cause during a save or a rename, the command can end by the second one. A signal that arrives while the command is starting another program waits until that program has begun. That is usually a few milliseconds; the longest measured was 1.5 s, on a hosted Intel macOS machine, for a program file run for the first time.
* Test tooling: the black-box suite's stand-in for `age` no longer starts the real `age` as a child, which a signal scenario could leave behind for a moment and count against the program.
* Unchanged: the command line, the messages and the store format are those of 2.0.1, with one exception in the Linux archives: they are linked against musl, which words some system errors differently (`symbolic link loop` for `too many levels of symbolic links`, for example). The program's own text is the same; the list is in `docs/maintainer.md`. Upgrading or rolling back is installing the other version.

## 2.0.1

* Documentation: the README is now a short overview (what the tool does, its dependencies, installing with mise or Nix, building from source and the everyday commands) that links to focused guides. The details it held before are kept there: `docs/installation.md` (Nix options, development commands, runtime dependencies and clipboard tools), `docs/usage.md` (commands, flags and versioning), `docs/storage-and-encryption.md` (store location, identity and encrypted files) and `docs/security-and-limitations.md` (auto-clear, backups and limitations).
* Version 2.0.1: `--version` prints `himitsu-bako 2.0.1`; the Cabal file, the Nix package, the README badge and the tests carry the new number.
* Unchanged: the command line, the messages and the store format are those of 2.0.0. Upgrading or rolling back between 2.0.0 and 2.0.1 is reinstalling the other version.

## 2.0.0

* Rewritten in Haskell. The command line, the messages and the store format are those of 1.1.0, apart from the differences below.
* Platforms: macOS and Linux. Windows is no longer supported (the PowerShell and `clip.exe` paths and `%AppData%` are gone); the messages naming clipboard tools now read `no clipboard reader found. Install pbpaste, wl-paste, xclip, or xsel` and `no clipboard writer found. Install pbcopy, wl-copy, xclip, or xsel`.
* Security: the auto-clear no longer writes the revealed secret to a temporary file. The cleaner receives it through a pipe only, and the hidden `--clear-after` entry of 1.1.0 is gone.
* `age` and `age-keygen` are now runtime dependencies (the Nix package includes them; tested with age 1.3.1). A command that needs one that is missing says `age is not installed. Install age, for example: brew install age, apt install age, or dnf install age`. A failing `age` ends the command with `Error: age failed: …`. Listing secrets is slower than in 1.1.0, since every record is decrypted by an `age` process.
* Clipboard tools: in an X11 session where `wl-clipboard` is also installed, the X11 tool is used (the exact rule is in the README); when the session's runtime directory (`XDG_RUNTIME_DIR`) is an absolute path to a directory the user owns and can write, `wl-copy` is started with `TMPDIR` set to it for a non-empty secret, so its buffer file stays out of the disk's temporary directory.
* Safer writes: a save or rename writes a new file, checks that it decrypts to the intended value and only then moves it into place, so an interrupted or failed save never damages a secret; `identity.txt` is created complete or not at all and is never replaced; a save refuses when `identity.txt` is missing but secrets exist, when `identity.txt` is a dangling link, or when `recipient.txt` and `identity.txt` are the same file.
* A save removes an older record of the same name only after decrypting it again and finding the same name, so a record renamed meanwhile survives.
* `fzf` results must name a secret that was offered; anything else is `invalid secret selection`. Equal names are listed in path order.
* The store path is no longer interpreted as a pattern (`*`, `?`, `[`, backslash).
* Wording: after a fixed message prefix, the system's description of an error (the operation, the path and the system message, or the name of a signal that ended a tool) can be worded differently, and `%q`-style quoting can differ for some recent Unicode characters. Stream and status are unchanged.
* The usage line reads `Usage: himitsu-bako [--timeout=N] [-s|-d|-r|name]`, the order that works.
* A hung clipboard tool in the cleaner is stopped within a few seconds; a `--timeout` too large for 1.1.0 (which then cleared at once) is waited out in full.
* Process-level: writing to a closed stdout or stderr ends the command with a non-zero status and no message (1.1.0 died of SIGPIPE); a directory entry in `secrets/` that is not a regular file (a FIFO, say) is unreadable instead of blocking; a SIGINT or SIGHUP that was ignored when the command started still ends it; a Ctrl-C in the first few milliseconds after the start ends it with status 252 and `himitsu-bako: interrupted`.
* Unchanged: help on standard error; flags after the first name are not read; `.secret.*.age` leftovers of interrupted 1.1.0 saves count as records; an earlier cleaner may clear a second reveal of the same secret at its own deadline; concurrent updates of one secret are not locked.
* Upgrading: install 2.0.0; the existing store and `identity.txt` work unchanged. Cleaners started by 1.1.0 finish on their own. If a 1.1.0 cleaner was ever killed, its `$TMPDIR/himitsu-bako-clear-*` file holds a revealed secret in plain text: delete such files.
* Rolling back: the store works with both versions, so rolling back is reinstalling 1.1.0: with Nix, `github:shichirouji21/himitsu-bako/46ffcb663fe17e85b259850c56b34d0529a7c406`, or the tag `v1.1.0`, which predates `overlays.default`.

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
