# Installation and dependencies

## Install

### mise (imperative)

```bash
mise use -g github:shichirouji21/himitsu-bako
```

This release has an archive for each supported platform; mise picks the one for your machine and puts `himitsu-bako` on your `PATH`.

You need mise 2026.1.9 or later. An older one downloads the archive, stops with `failed to extract tar` and installs nothing: it misreads paths that begin with `./`, as those in the archives do. This holds for every release that has archives. It was tried on Apple silicon with 15 versions of mise from 2025.10.0 to 2026.12.15, and on Linux x86-64 with 2026.1.8, which fails, and 2026.1.9, which works. On Linux ARM64 only 2026.12.16 was tried, and it works.

By default mise offers a release only 24 hours after its publication (seen with mise 2026.12.14). To have it at once, or to stay on it, name the version:

```bash
mise use -g github:shichirouji21/himitsu-bako@2.0.3
```

### Release archive (by hand)

This downloads the archive for your machine from the [releases](https://github.com/shichirouji21/himitsu-bako/releases), checks it against the release's checksums and unpacks it into a directory of its own:

```bash
version=2.0.3
platform=$(uname -sm | sed -n 's/^Darwin arm64$/macos-arm64/p;s/^Linux aarch64$/linux-arm64/p;s/^Linux x86_64$/linux-x64/p')
[ "$(/usr/sbin/sysctl -n hw.optional.arm64 2> /dev/null)" != 1 ] || platform=macos-arm64
archive=himitsu-bako-v$version-$platform.tar.gz
release=https://github.com/shichirouji21/himitsu-bako/releases/download/v$version
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
[ -n "$platform" ] || echo "himitsu-bako $version has no archive for this machine: $(uname -sm)"
[ -n "$platform" ] && curl -fLO "$release/$archive" && curl -fLO "$release/SHA256SUMS" &&
  grep " $archive\$" SHA256SUMS | sha256 -c - &&
  mkdir -p ~/.local/opt/himitsu-bako-$version &&
  tar -xzf "$archive" -C ~/.local/opt/himitsu-bako-$version &&
  ~/.local/opt/himitsu-bako-$version/bin/himitsu-bako --version
```

On a machine without an archive the commands say so and download nothing. In a shell that runs under Rosetta on Apple silicon, which calls itself `x86_64`, they take the archive for Apple silicon.

To have it on your `PATH`, link it into a directory that is, for example:

```bash
mkdir -p ~/.local/bin
ln -sf ~/.local/opt/himitsu-bako-2.0.3/bin/himitsu-bako ~/.local/bin/himitsu-bako
```

Leave this out on a machine without an archive. On an Intel Mac, for example, the link would point to nothing and replace the one to an installed 2.0.2.

### What a release archive holds

The archives bring the program, `age`, `age-keygen` and `fzf`, and on Linux also `wl-copy`, `wl-paste` and `xclip`, so nothing else has to be installed. As with the Nix package, a launcher puts these tools ahead of your own `PATH`. Licence texts, and the source where a licence asks for it, are in `licenses/`.

| Platform | Tested on every release | Declared, not tested |
| --- | --- | --- |
| macOS, Apple Silicon | macOS 15 | macOS 12 to 14: the executables are built for 12 or later |
| Linux, ARM64 and x86-64 | Ubuntu 24.04 with X11 and Wayland; without a clipboard also Alpine 3.23, Debian 10 and Ubuntu 16.04 | other distributions: the executables are static and need no C library of the system |

- The archive can be unpacked anywhere, moved, and reached through symbolic links, with one exception: a directory whose path contains `:` is refused, because `PATH` cannot express it.
- The macOS executables are not notarized. Downloads with `curl` and with mise, as above, are tested on every release. A browser marks its downloads as quarantined, and macOS may then refuse to run them; that route is not tested.
- On Linux the program in the archive is linked against musl, which words some system errors differently: `symbolic link loop`, for example, where the Nix package says `too many levels of symbolic links`. The program's own text before that is the same.
- On Linux you need a running X11 or Wayland session, and `wl-copy` runs the system's `cat`.
- On macOS nobody can answer the system's question for Touch ID or the password on the machines that test a release. The release tests therefore use a store with an `identity.txt`, and check that a first save without a person is refused. [Security and limitations](security-and-limitations.md#what-was-tried) says what was tried by hand.

### Upgrading and the protected identity (macOS)

Upgrading changes nothing in an existing store. New stores get a [protected identity](usage.md#the-protected-identity-macos), and an existing one gets it when you run `himitsu-bako --migrate`. This needs no Apple developer signature, no entry in the Keychain and no other setup, in the Nix package and in the release archives alike. A protected store belongs to your Mac, not to one installation: after an upgrade or a rebuild, or with the archive in place of the Nix package, the same store opens.

Version 2.0.3 and older ones cannot use a protected store. [Going back](storage-and-encryption.md#going-back-to-an-unprotected-identity) needs the backup and a few commands. Do not use an old version on a protected store: 2.0.x refuses to save where there are secrets, but 1.1.0 creates a second identity and saves under it.

### Intel Macs

Intel Macs are not supported from version 2.0.3 on: there is no archive for them, and the flake has no package for `x86_64-darwin`. Version 2.0.2 is the last release with an archive for Intel Macs. It stays on its [release page](https://github.com/shichirouji21/himitsu-bako/releases/tag/v2.0.2) as it is and gets no corrections. Some licence notices in the archives of 2.0.2 are wrong: for most of the Haskell libraries they give the text of the compiler's licence. The stores of 2.0.2 and later versions are the same.

With mise, name version 2.0.2 on an Intel Mac, also before `mise upgrade`: `mise use -g github:shichirouji21/himitsu-bako@2.0.2`. This was tried on an Intel Mac with macOS 15 and mise 2026.12.16.

Without a version, or with a later one, mise ends with an error on an Intel Mac and installs nothing. No version of mise installs the archive for Apple silicon there:

- From 2026.1.3 on, mise refuses with `No matching asset found for platform macos-x64`. This was seen on an Intel Mac with 2026.12.16; that it began with 2026.1.3 is read from mise's source.
- An older mise chooses the archive for Apple silicon and cannot extract it. This was seen on an Intel Mac with 2026.1.2.

By mise's source, an upgrade that fails in this way leaves an installed 2.0.2 in place on the Intel Mac. That was not tried.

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
| `age` and `age-keygen` | Encrypt, decrypt and create the identity. Required at runtime (the Nix package and the release archives include them). Tested with age 1.3.1; no other version is claimed. |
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
