# Portable release archives

`.github/workflows/release-binaries.yml` builds, for an existing release tag, four archives that
mise's github backend installs without anything else (`mise use -g github:shichirouji21/himitsu-bako`):

| Archive | Runner | Program | Bundled tools |
| --- | --- | --- | --- |
| `himitsu-bako-vX.Y.Z-macos-arm64.tar.gz` | `macos-15` | GHC build, system libraries only | age, age-keygen, fzf |
| `himitsu-bako-vX.Y.Z-macos-x64.tar.gz` | `macos-15-intel` | GHC build, system libraries only | age, age-keygen, fzf |
| `himitsu-bako-vX.Y.Z-linux-arm64.tar.gz` | `ubuntu-24.04-arm` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |
| `himitsu-bako-vX.Y.Z-linux-x64.tar.gz` | `ubuntu-24.04` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |

plus `SHA256SUMS` over the four. Each archive unpacks to:

```text
bin/himitsu-bako                      launcher: puts tools/ ahead of PATH, runs the program
libexec/himitsu-bako/himitsu-bako     the program
libexec/himitsu-bako/tools/           the bundled tools
licenses/                             NOTICE.md, COMPONENTS.tsv, BUILD-INFO.txt, licence texts, sources
```

The launcher does what the Nix package's wrapper does: the program finds its tools on PATH, so the
bundled ones come first, and the clipboard cleaner, which is the program started again, inherits that
PATH. macOS supplies `pbcopy` and `pbpaste`; on Linux the bundled `wl-copy` runs the system's `cat`,
as it does everywhere. A display server (X11 or Wayland) is the user's, as always.

Supported systems: macOS 12 or later (age 1.3.1's own minimum), on Apple silicon or Intel; any Linux
on arm64 or x86-64 (the executables are static and need no C library).

## Scripts

| File | Role |
| --- | --- |
| `package-release-asset.sh` | Template adapter: builds one archive tree natively. |
| `verify-release-asset.sh` | Template adapter: verifies a staged tree before it is archived. |
| `verify-mise-install.sh` | Template adapter: verifies a real mise installation after upload. |
| `release/pins.sh` | Every external input: versions, URLs, SHA-256 or Git commits. |
| `release/build-haskell.sh` | GHC and cabal-install from their official binary distributions; builds the program from the tag's source with only the libraries that come with GHC, runs the unit tests, collects the Haskell licences. |
| `release/build-linux.sh` | Inside the pinned Alpine container: the program (static), libXau and libXt (Alpine has no static copies), xclip and wl-clipboard from their pinned sources, and the licence texts and copyleft sources of every Alpine library that was linked in. |
| `release/launcher.sh` | `bin/himitsu-bako`. |
| `release/checks.py` | Layout, modes, architecture, linkage, forbidden paths, versions, relocation, licences. |
| `release/blackbox.py` | Runs the release's black-box suite; reruns failed signal-timing scenarios alone (below). |
| `release/e2e.py` | Workflows through the launcher in an environment built from nothing, with decoys for every bundled tool name on PATH; real clipboards (macOS pasteboard; Linux: private Xvfb with xclip, private headless sway with wl-clipboard). |

`verify-release-asset.sh` also runs the release's own black-box suite (`test/harness`, class S, through
`release/blackbox.py`) and smoke checklist (`test/smoke/check.py`, class S) against the bundled program
with the bundled age and fzf. The smoke checklist needs bash 4 or later (`HB_SMOKE_BASH`; the macOS
runners install one for the test).

`release/blackbox.py` runs the whole suite once. A failed scenario of the signal-timing family (tag
`lifetime`) is run again alone, up to twice, and must then pass; at most three are retried, and any
other failure fails the run. The reason: such a scenario aims a signal at a moment measured on the
machine; on a small shared runner the signal can end a harness substitute while it is between fork
and exec of the real `age`, and that substitute's own child then outlives the program for a moment
(the program ends its children by process id, as the contract requires; a real `age` has no child).
The first failure and every rerun are printed.

## Running it

- Pull requests that touch these files run every build and verification for the latest published
  release with nothing uploaded.
- `gh workflow run release-binaries.yml --ref master -f release_tag=vX.Y.Z` does the same for a chosen
  tag; `-f upload_to_release=true` then attaches the verified archives and `SHA256SUMS` to that
  release (refusing an immutable release or any existing asset name, never overwriting), downloads
  them again to compare, and installs the release with mise on all four platforms.

Locally, on a Mac (no Linux build without Docker):

```bash
PACKAGE_WORK_DIR=/some/cache bash .github/scripts/package-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
bash .github/scripts/verify-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
```

SRC must be a clean checkout of the tag. Outside CI the end-to-end test keeps the real pasteboard
alone and uses a file in its place (`HB_E2E_BACKENDS=macos` uses the real one).

## Updating an input

Change its lines in `release/pins.sh` (version, URL and checksum together) and let the pull request's
builds run. The versions follow the pinned nixpkgs where the Nix package has the same component.
