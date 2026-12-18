# Installation and dependencies

Detailed installation, build, and runtime requirements for Himitsu Bako.

## Install

### mise (imperative)

```bash
mise use -g github:shichirouji21/himitsu-bako
```

This installation route requires platform-specific binaries attached to a GitHub release. Those assets are planned but not yet published; the Nix paths below are available today.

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

`nix flake check` runs the unit tests, the structural check of the sources and the black-box suite. The comparison with 1.1.0 is a separate test; see [docs/maintainer.md](maintainer.md). What 2.0.0 keeps from 1.1.0 and where it differs on purpose is listed in [docs/contract.md](contract.md).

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
