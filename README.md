# Himitsu Bako

[![Version](https://img.shields.io/badge/version-1.1.0-blue)](https://github.com/shichirouji21/himitsu-bako/releases/tag/v1.1.0)
[![AUR](https://img.shields.io/badge/AUR-himitsu--bako--bin-1793d1)](https://aur.archlinux.org/packages/himitsu-bako-bin)
[![License](https://img.shields.io/badge/license-BSD--2--Clause-green)](LICENSE)

Encrypted clipboard-backed secret storage using [`age`](https://age-encryption.org/).

`himitsu-bako` is a small terminal helper for saving and retrieving text secrets quickly. It reads text from your clipboard, stores it encrypted on disk, and copies revealed secrets back to your clipboard.

The program is written in Haskell (it was previously written in Go; the Go 1.1.0 release is still what the published packages below install). Stores created by either version work with the other; see [Upgrading and returning to the Go release](#upgrading-and-returning-to-the-go-release).

## Install

### Nix (any supported system)

```bash
nix run github:shichirouji21/himitsu-bako
nix profile install github:shichirouji21/himitsu-bako
```

The Nix package wraps `himitsu-bako` so `age`, `fzf`, `wl-clipboard`, and `xclip` are available without separate installation.

For NixOS, nix-darwin, or Home Manager flakes, add `himitsu-bako` as an input:

```nix
inputs.himitsu-bako.url = "github:shichirouji21/himitsu-bako";
```

Then install the package directly from the input:

```nix
environment.systemPackages = [
  inputs.himitsu-bako.packages.${pkgs.stdenv.hostPlatform.system}.default
];
```

Home Manager uses `home.packages` instead:

```nix
home.packages = [
  inputs.himitsu-bako.packages.${pkgs.stdenv.hostPlatform.system}.default
];
```

Or enable the overlay and install it as `pkgs.himitsu-bako`:

```nix
nixpkgs.overlays = [
  inputs.himitsu-bako.overlays.default
];

environment.systemPackages = with pkgs; [
  himitsu-bako
];
```

### Arch Linux

The AUR packages currently install the **Go 1.1.0 release**, not this Haskell version:

```bash
paru -S himitsu-bako-bin   # prebuilt Go 1.1.0 binary
paru -S himitsu-bako       # Go 1.1.0 built from source
```

Until those packages are updated, install the Haskell version with Nix or from source (below).

### From source

You need GHC 9.10 and `cabal` (for example from [GHCup](https://www.haskell.org/ghcup/)), plus the [runtime tools](#dependencies).

```bash
git clone https://github.com/shichirouji21/himitsu-bako.git
cd himitsu-bako
cabal update
cabal install exe:himitsu-bako --installdir="$HOME/.local/bin" --install-method=copy
himitsu-bako --help
```

With Nix you can use the pinned development shell instead, which provides GHC, `cabal`, and the runtime tools:

```bash
nix develop
cabal build exe:himitsu-bako
cabal run himitsu-bako -- --help
```

On Windows, build the same way from PowerShell and put `himitsu-bako.exe`, `age.exe`, `age-keygen.exe`, and `fzf.exe` on your `PATH`:

```powershell
cabal install exe:himitsu-bako --installdir="$env:USERPROFILE\bin" --install-method=copy
himitsu-bako.exe --help
```

## Dependencies

| Tool | Purpose |
| --- | --- |
| `age` and `age-keygen` | Encrypt and decrypt secrets; create and check the identity. Required at runtime. Tested with age 1.3.1. |
| `fzf` | Interactive secret selection for reveal, delete, and rename. Exact-name reveal does not need `fzf`. |
| Clipboard tool | Reads and writes clipboard text. |
| GHC 9.10 and `cabal` | Only for building from source. |

Supported clipboard tools:

| Platform/session | Tools |
| --- | --- |
| macOS | `pbcopy` and `pbpaste`, already included with macOS. |
| Linux Wayland session (`WAYLAND_DISPLAY` set, or the default `wayland-0` socket in `XDG_RUNTIME_DIR`) | `wl-copy` and `wl-paste` from `wl-clipboard`. |
| Linux X11 session (`DISPLAY` set) | `xclip` or `xsel`. |
| Windows | PowerShell clipboard APIs, with `clip.exe` as write fallback. |

When both a Wayland and an X11 session are available, the Wayland tools are used. A Wayland session that is reachable only through an inherited `WAYLAND_SOCKET` descriptor is not used, because the clipboard tools `himitsu-bako` starts do not receive that descriptor; the X11 or Windows tools are used instead if available, otherwise no clipboard tool is found. When only `clip.exe` is available, revealed secrets are copied but cannot be cleared automatically (a warning says so). Through PowerShell the clipboard text is read exactly as it is, including any trailing line break; the Go 1.1.0 release printed it as a PowerShell result, which added a line ending.

Tools are looked up the way Go's `exec.LookPath` does: a tool that would first be found through a relative or empty `PATH` entry (or, on Windows, in the current directory) is treated as not installed and is never started, so a file of the same name in the current directory never receives your identity or secrets. Install the tools in absolute `PATH` directories.

Example installs:

```bash
brew install age fzf
sudo apt install age fzf wl-clipboard
sudo apt install age fzf xclip
winget install FiloSottile.age junegunn.fzf
```

## Usage

```bash
himitsu-bako                  # reveal a secret with fzf and copy it to the clipboard
himitsu-bako azure-token      # reveal exact secret name without fzf
himitsu-bako -s               # save current clipboard as an encrypted secret
himitsu-bako -d               # delete a secret with fzf
himitsu-bako -r               # rename a secret with fzf
himitsu-bako --timeout=0 foo  # reveal without auto-clearing the clipboard
```

After a reveal, `himitsu-bako` starts a small background process that clears the clipboard 30 seconds later, and prints `Clipboard will be cleared in 30s.` once that process has confirmed it is ready. The cleaner only clears if the clipboard still contains exactly the revealed secret, so anything you copy in the meantime is preserved. Override the delay with `--timeout=N` (seconds, at most 9223372036), or pass `--timeout=0` to disable auto-clear. The revealed value is handed to the cleaner through a private pipe; it is never written to disk or passed in arguments or the environment.

Save flow:

```bash
himitsu-bako -s
```

The tool asks for a secret name, reads the current clipboard text, encrypts it, and saves it. Saving with an existing name overwrites that secret. Names must not be empty or contain tabs or line breaks; spaces and letter case are significant.

Reveal flow:

```bash
himitsu-bako
```

The tool opens `fzf`, lets you pick a secret by name, and copies the decrypted value to your clipboard. If you already know the name, pass it directly:

```bash
himitsu-bako azure-token
```

Put `--` before a name that starts with `-` (for example `himitsu-bako -- -d`), otherwise it is read as an option; the same holds for the Go release.

Delete flow:

```bash
himitsu-bako -d
```

The tool opens `fzf`, lets you pick a secret by name, and deletes the encrypted file.

Rename flow:

```bash
himitsu-bako -r
```

The tool opens `fzf`, lets you pick a secret by name, asks for the new name, and rewrites the encrypted file with the same secret value under the new name.

If the chosen secret changed after it was listed (for example another `himitsu-bako` saved it again), delete and rename stop without changing anything; run them again.

## Storage

By default the tool stores data in:

| Platform | Directory |
| --- | --- |
| Linux and other Unix systems | `$XDG_CONFIG_HOME/himitsu-bako` if `XDG_CONFIG_HOME` is set (it must be an absolute path), otherwise `~/.config/himitsu-bako` |
| macOS | `~/Library/Application Support/himitsu-bako` (`XDG_CONFIG_HOME` is not used) |
| Windows | `%AppData%\himitsu-bako` (`XDG_CONFIG_HOME` is not used) |

Override the location with `SECRET_STORE_DIR` (used literally; characters such as `*` or `[` have no special meaning):

```bash
SECRET_STORE_DIR=/path/to/himitsu-bako himitsu-bako
```

## Encryption Files

The store contains:

| Path | Purpose |
| --- | --- |
| `identity.txt` | Local private age identity. Required to decrypt secrets. |
| `recipient.txt` | Public recipient derived from `identity.txt`. |
| `secrets/*.age` | Encrypted secret files (binary age format). Each file contains the secret name and value after decryption. |

The first time you save a secret, `himitsu-bako` creates a local age identity (X25519). The first non-comment line of `identity.txt` is the identity; later lines are ignored. New secrets are always encrypted to the recipient derived from that identity; `recipient.txt` is only an informational copy that is rewritten when it is missing or stale.

## Security And Backups

Keep `identity.txt` private. Anyone with `identity.txt` and your encrypted `secrets/*.age` files can decrypt your secrets.

Back up `identity.txt`. If you lose it, your saved secrets cannot be decrypted or recovered. `himitsu-bako` never creates a new identity while encrypted secrets exist; restore your backup instead.

Before changing the store, `himitsu-bako` makes sure that the store and `secrets` directories and `identity.txt` are accessible only by you. It tightens directories it created or that you own (mode 700); it does not change permissions through a symbolic link or other redirect, and refuses instead. New files are written privately, checked, and moved into place, so a failed or interrupted save keeps the previous version readable. Saves, renames, and deletes take a lock on the `secrets` directory, so two `himitsu-bako` processes do not overwrite each other.

The clipboard is a shared, unencrypted resource. The automatic clear cannot remove copies kept by clipboard history managers, cannot be atomic (the clipboard can change between the check and the clear), and does not survive logging out on systems that end your processes at logout. Memory holding secrets is released by the garbage collector; it is not guaranteed to be erased.

## Limitations

`himitsu-bako` is text-only. It reads and writes clipboard text, not images or other binary clipboard content.

It is designed for local personal use. It does not sync secrets between machines or manage remote backups.

Changes are refused when a secret file, `identity.txt`, or `recipient.txt` depends on another entry through a symbolic link in a way the change would break; reading still works. Secret files that are not regular files (for example named pipes) are skipped with a warning. Editing the store with other programs while `himitsu-bako` runs is not supported.

An interrupted save (power loss, `kill -9`) can leave a file named `.himitsu-bako-*.stage` in the store. `himitsu-bako` never treats such a file as a secret by itself and never deletes one it did not just create. Do not delete such files either: leave them where they are, they do no harm. The name proves nothing about what the file holds or what depends on it. It can hold key or ciphertext material (a leftover from an interrupted first save can be a copy of the identity), and `identity.txt`, `recipient.txt` or a secret file can lead to it directly or through a chain of symbolic links, so removing it can make the identity or a secret unreadable.

### Platform verification

This version has been tested on Linux (x86_64). The macOS and Windows code paths are implemented but have **not yet been tested on macOS or Windows** themselves; treat them as unverified until a release says otherwise. On Linux, `himitsu-bako` needs the `close_range` system call (Linux 5.11 or later) or a readable `/proc/self/fd` to keep its file descriptors out of the tools it runs; if neither is available it refuses to run those tools rather than risk leaking them.

## Upgrading and returning to the Go release

**Upgrading** needs no conversion: install this version and keep using the same store. `identity.txt` is used as is, existing `secrets/*.age` files are read as is, and new or updated secrets remain readable by the Go 1.1.0 release.

**Returning to the Go 1.1.0 release** is possible because the file formats are the same. The reviewed Go version is commit `46ffcb6` (the `v1.1.0` release plus the Nix overlay):

```bash
go_bako() { nix run "github:shichirouji21/himitsu-bako/46ffcb663fe17e85b259850c56b34d0529a7c406" -- "$@"; }
go_bako --version
```

The Go release is less careful with unusual layouts, so before letting it change a store, check the store with (Linux only):

```bash
scripts/go-rollback-check ~/.config/himitsu-bako
```

Give the store as an absolute path without `.` or `..` components and without a trailing slash. The Go release reads a path like `store/link/..` as `store`, while the system resolves it to the directory above the link's target, so the script refuses such spellings rather than check one directory for a release that would use another. When the check passes, it prints the command that points the Go release at exactly the checked directory (`SECRET_STORE_DIR='…' himitsu-bako --timeout=0 -- SECRET-NAME`; the `--` keeps a name such as `-d` from being read as an option, which would start the Go picker); use that setting rather than relying on the Go release's default location, which depends on `XDG_CONFIG_HOME`. A pass covers the Go release's exact-name use only: revealing a secret by its name, and saving with `-s`. It does not cover the Go release's picker (no name, `-d`, `-r`): the check cannot read secret names, and the Go picker passes each record to fzf as one `name TAB path` line and acts on the text after the first tab, so for a name containing a tab (possible in older stores) it would delete or rename by a different path than the one listed. Delete and rename with this version.

The check passes only if the store path contains no glob characters (the Go release treats `* ? [ \` in the path as a pattern and can then read or change a sibling directory), both directories and `identity.txt` are private and owned by you, and `identity.txt`, `recipient.txt` (if present), and every `secrets/*.age` entry are ordinary files without symbolic or hard links, each a distinct file (compared by device and inode, so a file mounted over another counts too; the Go release writes `recipient.txt` and saved records in place, which destroys the identity or another record if they are the same file, and it can block on special files). A check that cannot be carried out (for example because a file's permissions cannot be read) counts as failed. It also refuses a `secrets` directory it cannot list completely, files it cannot read, and a line break in the store path or in a `secrets/*.age` file name (the Go release's picker puts each record's name and full path on one line; this holds even for a store with no secrets yet). A store refused for its path can still be copied with `--copy-to` to a path without one. Privacy is judged from the owner and the permission bits, which on Linux also bound POSIX ACL entries; other ACL systems (for example NFSv4 ACLs on network file systems) are not checked. If the check fails, keep using this version for that store, or make an independent copy for the Go release (it keeps the file names, so the Go release finds the same secret first when a name is duplicated; it leaves out only entries it has identified as not being regular files, such as named pipes or links that lead nowhere, and stops if an entry cannot be inspected; it removes the copy again if anything fails). The new directory follows the same path rule, must not exist yet, must leave the source store unchanged, and the script prints the command for it. Before creating anything the script refuses a new directory that would lie in the store, in the directory its `secrets` leads to, or in any directory below them (directories are compared by device and inode, so symbolic links and bind mounts count, also of subdirectories), and one that a source entry could come to lead to: a dangling `identity.txt`, `recipient.txt`, `secrets` or record link whose missing target lies in the new directory's parent, whatever its spelling (a file system may treat differently written names as one), or below the new directory. If it cannot establish independence, it refuses as well. Until the copy has passed every check, the new directory is marked as incomplete (a `.himitsu-bako-incomplete-copy` file in it); the marker is removed only after the last check, and removing it is the step that completes the copy. The script refuses a marked directory both as a store to check and as the source of a copy. An interruption that arrives once the marker is gone is reported, and the completed copy is kept as it is. If a step fails, or the script is interrupted with Ctrl-C, `SIGTERM` or `SIGHUP`, it stops the running copy step, removes the new directory and says so; if the removal itself fails, it says that the incomplete copy remains, which must not be used and should be deleted by hand (it can hold a copy of the identity). If the script is killed outright (`SIGKILL`), the marked directory remains; the script refuses such a directory, so delete it and copy again. These guarantees cover the script being stopped while the system keeps running. The script does not force the copy to disk, so after a power failure or system crash do not rely on a copy, marked or not, even one for which `OK` was printed, and do not judge it by comparing the files it still has (files can be missing): delete it and copy again from the intact store. Use a copy only after the script printed `OK`:

```bash
scripts/go-rollback-check ~/.config/himitsu-bako --copy-to ~/himitsu-bako-go
SECRET_STORE_DIR=~/himitsu-bako-go go_bako --timeout=0 -- some-secret
```

On macOS the script refuses to run, because extended ACLs can grant access that permission bits do not show, and new files and directories can inherit such entries from the directory they are created in. There, check by hand; these steps have not been tested on macOS. In every step, "private" means that `ls -led PATH` shows you as the owner, mode `drwx------` for a directory or `-rw-------` for a file, a link count of 1 for a file, and **no ACL entries** (no numbered lines below the entry; remove any with `chmod -N PATH` and look again). The path you give the Go release in `SECRET_STORE_DIR`, for the existing store and for a copy alike, must be the one you checked, written as an absolute path without `.` or `..` components, without a trailing slash, without the glob characters `* ? [ \` (the Go release treats those as a pattern: with a store at `store[1]` it can read and change a sibling `store1` instead), and without a line break (the Go release's picker puts each record's full path on one line, and a line break would make it act on part of a path). A store whose path breaks this rule can still be copied to a path that keeps it.

- Which entries count: the Go release uses every entry in `secrets` whose name ends in `.age`, including names that start with a dot and the name `.age` itself (its `*` also matches a leading dot and nothing at all). A plain `ls` or a shell `*.age` leaves those out; list them with `ls -Ab secrets` (`-b` shows a line break as `\n`). Below, "the records" means all of these entries.
- To use an existing store, the store directory and `secrets` must be real directories (not symbolic links), `identity.txt`, `recipient.txt` (if present) and every record must be regular files (not symbolic links), all of them private and each a distinct file (`stat -f '%d:%i'` prints a different value for each; a hard link or a mount of one file over another makes two names one file, and the Go release truncates `recipient.txt` in place), and no record name may contain a line break.
- To make a copy instead, first check that no record name contains a line break (`ls -Ab secrets`); if one does, stop and keep using this version. Choose a `NEW` path that does not exist yet and leaves the store unchanged. No directory on `NEW`'s path may be the store directory, the directory `secrets` leads to, or any directory inside them: compare `stat -L -f '%d:%i'` of every directory from `NEW`'s parent up to `/` with the values `find STORE/ STORE/secrets/ -type d -exec stat -f '%d:%i' {} +` prints (a path, a link or a mount can name the same directory). And no `identity.txt`, `recipient.txt`, `secrets` or record may be a symbolic link that leads to a missing path in `NEW`'s parent directory or below it, under any spelling (`ls -l` shows where each link leads; APFS can treat names that differ in case or Unicode form as one). Do not write any key or secret byte until its destination is proven private. Create it with `mkdir -m 700 NEW` (without `-p`). If that command fails, stop: something already exists there (for example an earlier backup) or its parent is missing; leave it untouched and choose another path. Only a `NEW` that this `mkdir` just created is yours. Then `mkdir -m 700 NEW/secrets`, and check both directories (an inherited ACL entry shows up here; remove it and check again). Then create every destination file empty and exclusively, so that an existing name is never reused: run `set -C` first (the shell then refuses `>` onto an existing file), then `: > NEW/identity.txt`, and `: > NEW/secrets/NAME` for each record that is a regular file, under exactly the same name, leading dot included. If any of these fails because the name already exists (for example `A.age` and `a.age` on a disk that ignores case), stop: the copy cannot keep every record. Leave out only records you have identified as something else, such as a named pipe or a link that leads nowhere; if you cannot tell what a record is, for example because a link leads into a directory you cannot read, stop instead of leaving it out. `chmod 600` the new files and check each one. Only then copy the contents (`cat SOURCE >| DESTINATION`), compare each pair (`cmp SOURCE DESTINATION`), check the files once more, and finally compare the whole inventory: `ls -Ab NEW/secrets` must list exactly the regular records of the source, name for name, and nothing else. If any step after the first `mkdir` fails or is interrupted, delete the `NEW` you created (`rm -r NEW`), nothing else, check that it is gone, and keep using this version.
- Either way, use the store with the Go release only by exact name, as described above for the script's pass; keep picker operations (no name, `-d`, `-r`) in this version.

On Windows and on other systems whose ACLs are not reflected in permission bits, the same requirement applies (only you may have access, in effect and not just by mode); there are no checked steps for them, so keep using this version unless you can establish that yourself.

Confirm with the Go release that it reveals the expected secrets in the copy by name before saving anything there. Do not delete or replace `recipient.txt` by hand while `identity.txt` or a secret file is a link to it; make the copy first. Secrets whose names contain a tab (only older stores can have them; this version does not create them) cannot be named on the Go release's command line, and its picker can act on the wrong file for them (see above); keep using this version for those secrets and for every picker operation. Do not run the Go release and this version on the same store at the same time (the Go release does not take the lock). Note that the Go release writes each revealed secret to a temporary file for its clipboard cleaner; use `--timeout=0` with it to avoid that.

## Development

See [docs/development.md](docs/development.md) for the design, the tests, and the verification setup.

## Versioning

Print the current version with:

```bash
himitsu-bako --version
```

Release notes are tracked in [CHANGELOG.md](CHANGELOG.md).

## License

`himitsu-bako` is released under the BSD 2-Clause License. See [LICENSE](LICENSE) for the full text.

The Windows path functions in `src/HimitsuBako/GoText.hs` are ported from Go 1.26.2 (`path/filepath` and `internal/filepathlite`, Copyright The Go Authors) and are covered by Go's BSD 3-Clause license in [LICENSE-GO](LICENSE-GO). The Nix package installs both files under `share/licenses/himitsu-bako`.
