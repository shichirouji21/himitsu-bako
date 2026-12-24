<div align="center">

# Himitsu Bako

[![Version](https://img.shields.io/badge/version-2.0.3-blue)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-BSD--2--Clause-green)](LICENSE)

**Encrypted secrets, one clipboard away.**

A small Haskell CLI for macOS and Linux that stores clipboard text encrypted with [`age`](https://age-encryption.org/) and retrieves it when needed.

</div>

## ✨ Why Himitsu Bako?

- **Encrypted by default** — keep text secrets encrypted on disk using `age`.
- **Clipboard-first workflow** — save or reveal a secret without opening an editor.
- **Quick retrieval** — search interactively with `fzf` or reveal a secret by name.
- **Automatic cleanup** — clear a revealed secret after a configurable delay when the clipboard is unchanged.

## ⚙️ Tech Stack

- **Language:** Haskell
- **Toolchain:** GHC · Cabal
- **Build & packaging:** Nix

## 🔗 Dependencies

- **`age` and `age-keygen`** — encryption, decryption, and identity creation.
- **`fzf`** — interactive selection; not needed for exact-name reveal.
- **Clipboard tools** — built-in `pbcopy` / `pbpaste` on macOS; `wl-clipboard` or `xclip` / `xsel` on Linux.

The release archives (which mise installs) and the Nix package bundle the external tools. See [installation details](docs/installation.md) for other setups.

## 🖥️ Supported Platforms

- **macOS** — Apple Silicon (ARM64).
- **Linux** — ARM64 and x86-64.

Version 2.0.2 is the last one with an archive for Intel Macs; see [installation details](docs/installation.md#intel-macs).

## 📦 Install

### Imperative (mise)

```bash
mise use -g github:shichirouji21/himitsu-bako
```

mise 2026.1.9 or later is needed; an older one fails to extract the archive. This release has an archive for each platform above; to install one by hand, see [installation details](docs/installation.md#release-archive-by-hand).

### Declarative (Nix)

Add the flake input:

```nix
inputs.himitsu-bako.url = "github:shichirouji21/himitsu-bako";
```

Then, in a NixOS or nix-darwin module receiving `inputs`:

```nix
environment.systemPackages = [
  inputs.himitsu-bako.packages.${pkgs.stdenv.hostPlatform.system}.default
];
```

For Home Manager, overlays, and alternative Nix installs, see [installation details](docs/installation.md).

## 🛠️ Build from Source

```bash
git clone https://github.com/shichirouji21/himitsu-bako.git
cd himitsu-bako
nix build
```

## ⌨️ Usage

```bash
himitsu-bako               # select and reveal a secret
himitsu-bako my-secret     # reveal by name
himitsu-bako -s            # save clipboard text
himitsu-bako -r            # rename a secret
himitsu-bako -d            # delete a secret
```

**Important:** Back up `identity.txt` or stored secrets may become unrecoverable. Clipboard auto-clear is best-effort: it cannot erase clipboard-manager history. See [security and limitations](docs/security-and-limitations.md).

## 📚 Documentation

- [Installation and dependencies](docs/installation.md) — release archives, Nix options, development commands, runtime requirements.
- [Command reference](docs/usage.md) — complete workflows, flags, and version information.
- [Storage and encryption](docs/storage-and-encryption.md) — store location, identity, encrypted files.
- [Security and limitations](docs/security-and-limitations.md) — backups, clipboard cleanup, and caveats.
- [Compatibility contract](docs/contract.md) — preserved behavior and intentional differences from 1.1.0.
- [Maintainer notes](docs/maintainer.md) — architecture, trade-offs, and automated checks.
- [Manual smoke checklist](docs/smoke-checklist.md) — real-desktop verification procedure.
- [Changelog](CHANGELOG.md) — releases, upgrades, and rollback notes.

## ⚖️ License

`himitsu-bako` is released under the BSD 2-Clause License. See [LICENSE](LICENSE) for the full text. Three modules hold code derived from other projects and carry their notices: `src/HimitsuBako/Core/Bech32.hs` (from [age](https://github.com/FiloSottile/age), MIT), and `src/HimitsuBako/Core/Args.hs` and `src/HimitsuBako/Shell/Files.hs` (BSD 3-Clause).
