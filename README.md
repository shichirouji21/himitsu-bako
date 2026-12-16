# Himitsu Bako

[![Version](https://img.shields.io/badge/version-2.0.0-blue)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-BSD--2--Clause-green)](LICENSE)

Encrypted clipboard-backed secret storage using [`age`](https://age-encryption.org/).

`himitsu-bako` is a small terminal helper for saving and retrieving text secrets quickly. It reads text from your clipboard, stores it encrypted on disk, and copies revealed secrets back to your clipboard.

Version 2.0.0 is written in Haskell and runs on macOS and Linux. Stores made by 1.1.0 work unchanged; see [CHANGELOG.md](CHANGELOG.md) for what changed and how to roll back.

## Install

### Nix

```bash
nix run github:shichirouji21/himitsu-bako
nix profile install github:shichirouji21/himitsu-bako
```

The Nix package wraps `himitsu-bako` so that `age`, `age-keygen` and `fzf` are available without separate installation, and on Linux also `wl-clipboard` and `xclip`. On macOS, `pbcopy` and `pbpaste` come from the system. The wrapper puts these tools ahead of your own `PATH`.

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

### From source

Build with Nix from a clone:

```bash
git clone https://github.com/shichirouji21/himitsu-bako.git
cd himitsu-bako
nix build
./result/bin/himitsu-bako --help
```

For development, the dev shell provides GHC, Cabal and the test libraries from nixpkgs (no Hackage access is needed):

```bash
nix develop -c cabal --offline build all
nix develop -c cabal --offline test all
nix flake check
```

`nix flake check` runs the unit tests, the structural check of the sources and the black-box suite. The comparison with 1.1.0 is a separate test; see [docs/maintainer.md](docs/maintainer.md). What 2.0.0 keeps from 1.1.0 and where it differs on purpose is listed in [docs/contract.md](docs/contract.md).

## Dependencies

| Tool | Purpose |
| --- | --- |
| `age` and `age-keygen` | Encrypt, decrypt and create the identity. Required at runtime (the Nix package includes them). Tested with age 1.3.1; no other version is claimed. |
| `fzf` | Interactive secret selection for reveal, delete, and rename. Exact-name reveal does not need `fzf`. |
| Clipboard tool | Reads and writes clipboard text. |

Without `age` or `age-keygen` a command that needs it stops with `age is not installed. Install age, for example: brew install age, apt install age, or dnf install age`. Revealing and deleting need only `age`.

Listing secrets (for `fzf`, and to find a name) decrypts every record with an `age` process, at most eight at a time, so it is slower than in 1.1.0, which decrypted in-process. With 100 secrets an exact-name reveal takes about 0.1 s.

Supported clipboard tools:

| Platform/session | Tools |
| --- | --- |
| macOS | `pbcopy` and `pbpaste`, already included with macOS. |
| Linux Wayland | `wl-copy` and `wl-paste` from `wl-clipboard`. |
| Linux X11 | `xclip` or `xsel`. |

The reader and the writer are chosen separately, each by the first available tool in this order: `pbpaste`/`pbcopy`, the `wl-clipboard` tool, `xclip`, `xsel` (found on `PATH`). There is one exception, so that an X11 session works when `wl-clipboard` is also installed: if the `wl-clipboard` tool and an X11 tool (`xclip`, else `xsel`) are both available, `WAYLAND_DISPLAY` is unset or empty, `DISPLAY` is not empty, and there is no socket named `wayland-0` in `XDG_RUNTIME_DIR`, the X11 tool is used. `pbpaste` and `pbcopy` always come first.

Example installs:

```bash
brew install age fzf
sudo apt install age fzf wl-clipboard
sudo apt install age fzf xclip
```

## Usage

```
Usage: himitsu-bako [--timeout=N] [-s|-d|-r|name]
```

```bash
himitsu-bako                  # reveal a secret with fzf and copy it to the clipboard
himitsu-bako azure-token      # reveal exact secret name without fzf
himitsu-bako -s               # save current clipboard as an encrypted secret
himitsu-bako -d               # delete a secret with fzf
himitsu-bako -r               # rename a secret with fzf
himitsu-bako --timeout=0 foo  # reveal without auto-clearing the clipboard
```

`--timeout=N` must come before the action or the name: arguments after the first name are not read as flags, so `himitsu-bako foo --timeout=0` looks up a secret called `foo`. Help (`--help`) is printed on standard error.

Save flow: `himitsu-bako -s` asks for a secret name, reads the current clipboard text, encrypts it, and saves it. Saving with an existing name overwrites that secret. Two saves or renames of the same secret at the same time are not locked against each other: the later one wins, and the file is never left damaged.

Reveal flow: `himitsu-bako` opens `fzf`, lets you pick a secret by name, and copies the decrypted value to your clipboard. If you already know the name, pass it directly: `himitsu-bako azure-token`.

Delete flow: `himitsu-bako -d` opens `fzf`, lets you pick a secret by name, and deletes the encrypted file.

Rename flow: `himitsu-bako -r` opens `fzf`, lets you pick a secret by name, asks for the new name, and rewrites the encrypted file with the same secret value under the new name.

### Auto-clear

After a reveal, `himitsu-bako` starts a background cleaner and prints `Clipboard will be cleared in 30s.` Override the delay with `--timeout=N` (seconds), or pass `--timeout=0` to disable auto-clear.

The cleaner is `himitsu-bako` itself, started in a session of its own so that closing the terminal does not stop it. The secret reaches it only through a pipe: never a file, an argument or an environment variable (1.1.0 wrote it to a temporary file). When the delay has passed, the cleaner reads the clipboard once and clears it only if it still holds exactly the revealed secret, so anything you copied in the meantime is kept. The clipboard tools it runs are given a few seconds each; a tool that hangs is stopped, nothing is cleared, and the cleaner ends at most about 8 seconds after the delay. Ctrl-C, SIGTERM or SIGHUP sent to the cleaner while it waits ends it without clearing. If the cleaner cannot be started, the reveal prints `Warning: could not schedule clipboard clear: …` instead of the notice and still succeeds.

What auto-clear cannot do:

- Reading and then clearing is not atomic: something copied in the instant between the two can be cleared.
- Clipboard managers and clipboard history keep their own copies; the cleaner does not touch them.
- If you reveal the same secret twice, the first reveal's cleaner may clear it at its own, earlier deadline.
- The delay may not advance while the computer sleeps.
- A cleaner that is killed clears nothing.
- A locale or tool that changes the text between writing and reading back means nothing is cleared.
- Secrets are not wiped from memory.
- While they own the selection, the clipboard tools hold the secret themselves, as they do for 1.1.0: `xclip` keeps it in memory, and `wl-copy` keeps it in a buffer file that it removes about 0.3 s after writing but keeps open. `himitsu-bako` starts `wl-copy` with `TMPDIR` set to your `XDG_RUNTIME_DIR` (when that is an absolute path to a directory you own and can write) so that this buffer lands in the session's runtime directory, which is usually in memory; the clear itself is written without that change. If the runtime directory cannot take the buffer, `wl-copy` fails and so does the reveal. Both tools may also keep the terminal's output open after the command ends.

## Storage

By default the tool stores data in:

| Platform | Directory |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/himitsu-bako` if `XDG_CONFIG_HOME` is set, else `~/.config/himitsu-bako`. A relative `XDG_CONFIG_HOME` is an error: `could not resolve user config directory: path in $XDG_CONFIG_HOME is relative`. |
| macOS | `~/Library/Application Support/himitsu-bako` (`XDG_CONFIG_HOME` is not used on macOS) |

Override the location with `SECRET_STORE_DIR`:

```bash
SECRET_STORE_DIR=/path/to/himitsu-bako himitsu-bako
```

## Encryption Files

The store contains:

| Path | Purpose |
| --- | --- |
| `identity.txt` | Local private age identity. Required to decrypt secrets. |
| `recipient.txt` | Public recipient derived from `identity.txt`, written for reference. New and updated secrets are encrypted to the recipient derived from `identity.txt` itself, whatever this file says. |
| `secrets/*.age` | Encrypted secret files. Each file contains the secret name and value after decryption. |

The first time you save a secret, `himitsu-bako` creates a local age identity. `identity.txt` is never modified or replaced afterwards. If `identity.txt` is missing while `secrets/` holds secrets, saving stops instead of creating a new identity that could not decrypt them: restore the identity file, or move the old secret files away to start a new store.

The store format is the same as in 1.1.0: either version reads and writes stores made by the other. Files named `.secret.*.age` that an interrupted 1.1.0 save left behind are still listed as records.

## Security And Backups

Keep `identity.txt` private. Anyone with `identity.txt` and your encrypted `secrets/*.age` files can decrypt your secrets.

Back up `identity.txt`. If you lose it, your saved secrets cannot be decrypted or recovered.

`recipient.txt` is not needed for decryption. `himitsu-bako` rewrites it from `identity.txt` when it saves.

A save or rename writes the new file next to the old one, checks that it decrypts to the intended value, and only then moves it into place, so an interrupted or failed save leaves the old secret intact.

## Limitations

`himitsu-bako` is text-only. It reads and writes clipboard text, not images or other binary clipboard content.

It is designed for local personal use. It does not sync secrets between machines or manage remote backups.

A Ctrl-C pressed in the first few milliseconds after the command starts, before it has done anything, ends it with status 252 and the line `himitsu-bako: interrupted` instead of silently; any later signal ends it silently, as in 1.1.0.

## Versioning

Print the current version with:

```bash
himitsu-bako --version
```

Release notes are tracked in [CHANGELOG.md](CHANGELOG.md).

## License

`himitsu-bako` is released under the BSD 2-Clause License. See [LICENSE](LICENSE) for the full text.
