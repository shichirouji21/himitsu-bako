# Portable release archives

`.github/workflows/release-binaries.yml` builds one archive per platform that runs without anything else
being installed. How a release is made with it, step by step, is in [`docs/releasing.md`](../../../docs/releasing.md).

| Archive | Runner | Program | Bundled tools |
| --- | --- | --- | --- |
| `himitsu-bako-vX.Y.Z-macos-arm64.tar.gz` | `macos-15` | links libraries of macOS only | age, age-keygen, fzf |
| `himitsu-bako-vX.Y.Z-macos-x64.tar.gz` | `macos-15-intel` | links libraries of macOS only | age, age-keygen, fzf |
| `himitsu-bako-vX.Y.Z-linux-arm64.tar.gz` | `ubuntu-24.04-arm` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |
| `himitsu-bako-vX.Y.Z-linux-x64.tar.gz` | `ubuntu-24.04` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |

`SHA256SUMS` covers the four. Each archive unpacks to:

```text
bin/himitsu-bako                      launcher: puts tools/ ahead of PATH, runs the program
libexec/himitsu-bako/himitsu-bako     the program
libexec/himitsu-bako/tools/           the bundled tools
licenses/                             NOTICE.md, BUILD-INFO.txt, OBSERVED.tsv, COMPONENTS.tsv, licence texts, sources/
```

## How they are built, and why this way

- **The same compiler everywhere.** GHC and cabal-install are the official binary distributions, by checksum. The
  program needs only libraries that come with GHC, so it is built before any package index exists.
- **Linux is static.** The program, xclip and wl-clipboard are linked against musl in an Alpine container named by
  digest. One archive per architecture then serves glibc and musl systems, and nothing of the build machine can
  get in. Shared libraries in the archive would need one archive per C library, which the four names do not
  allow. A bundled loader does not work here: the clipboard cleaner is the program started again by the path that
  the system reports for it, and that would be the loader's. A static build from Nix leaves `/nix/store` paths in
  the X11 libraries.
- **Two builds of one commit can differ on Linux x86-64.** There the linker gets two of GHC's libraries, bytestring and
  containers, now in one order and now in the other. The program has the same parts then, in other places, and
  another checksum. On the other three platforms every build of one program gave the same bytes.
- **age and fzf are the upstream executables**, by checksum.
- **A launcher sets PATH.** The program looks its tools up on PATH, as with the Nix package, whose wrapper does the
  same. The cleaner inherits it. PATH cannot express a directory with `:` in its name, so the launcher refuses to
  run from one. macOS brings `pbcopy` and `pbpaste`; on Linux the bundled `wl-copy` runs the system's `cat`.
- **Notices are observed, as far as a build can show what is inside.** `components.py` reads the contents of each
  executable from the linker's map or, for an upstream executable, from the record its compiler wrote into it. The
  build fails when a component has no notice, when a notice names something that is not inside, when nothing owns a
  file that was linked, and when a library in one of the GPL tools has no source in the archive. GMP's source is there
  too (LGPL). The compiler's runtime library is covered by its exception. The texts and sources of Alpine's libraries
  come from Alpine's own recipes at the commit of the installed package. This is an engineering reading of the
  licences, not legal advice.
- **Works inside other works are found by reading.** A library can hold a file that its authors copied from another
  project, and neither the linker nor the compiler says so. For what is compiled here, the sources of GHC's libraries
  that are linked, of xclip and of wl-clipboard were read for them, and `pins.sh` lists the finds with their notices
  (`INNER_WORKS`, `WL_CLIPBOARD_DESCRIPTIONS`). It was a search by words and reading, not a proof: code copied without
  a word about it is not found. Phrases of origin ("taken from", "borrowed from") were searched only in the files of
  what 2.0.2 links; an object that a later version links for the first time was read for notices and not for such
  phrases. The build ends when one of the three sources changes without a new reading, when a library of GHC comes in
  that was not read, when a work is linked on a platform that its entry does not name or is missing on one that it
  names, and when wl-clipboard generates code from a description that is not listed.
  Alpine's libraries and the upstream executables were not read that way: the libraries come with the licence files of
  their sources, the executables with a notice for each of their modules.

The macOS executables are built for macOS 12, which is age's own minimum, and that minimum is checked in each file;
they are run on macOS 15. They are signed ad hoc and not notarized. The Linux archives are run on Ubuntu 24.04 and,
without a clipboard, in the containers that `pins.sh` lists.

## How they are verified

Each platform's job packs the archive first and verifies what it unpacks from it, so the file that was checked is the
file whose checksum is published:

1. `verify-installed.sh`: layout, modes, architecture, linkage, components, forbidden paths, versions, relocation
   (`checks.py`), and the everyday workflows through the launcher (`e2e.py`) in an environment built from nothing, with
   decoys for every bundled tool on PATH and a real clipboard: the pasteboard on macOS, a private Xvfb with xclip and a
   private headless sway with wl-clipboard on Linux.
2. On Linux, `other-linux.sh` in each of the containers.
3. The source's black-box suite and its smoke checklist, with the bundled tools (`blackbox.sh`,
   `test/smoke/check.py`). On Linux the suite is told that the program is linked against musl, whose words for some
   system errors differ.

The suite runs once, whole, and nothing that fails is run again to get a pass. What remains of timing control: the
suite runs with one job per CPU beyond the first, at most four, because some scenarios aim a signal at a moment
measured on the machine and an overloaded machine would distort it; those scenarios run one at a time; and the
end-to-end test waits for what it expects to see, up to a limit, not for a fixed time.

The checks are checked too: `selftest.py` plants faults that need no archive and runs first in every run;
`controls.sh` plants faults in copies of each platform's real archive, and every check must name its fault.

## Files

| File | Role |
| --- | --- |
| `../package-release-asset.sh` | Builds one archive tree natively. |
| `../verify-release-asset.sh` | Verifies an unpacked archive with its source at hand. |
| `../verify-mise-install.sh` | Verifies what mise installed. |
| `pins.sh` | Every external input: versions, URLs, checksums, commits. |
| `build-haskell.sh`, `build-linux.sh` | The program; everything that is compiled for Linux, and its notices. |
| `launcher.sh` | `bin/himitsu-bako`. |
| `archive.sh` | Packs a tree, unpacks an archive after checking it. |
| `components.py`, `checks.py`, `e2e.py`, `verify-installed.sh`, `other-linux.sh`, `blackbox.sh`, `selftest.py`, `controls.sh` | The checks above. |
| `documented.py` | Takes the commands under a heading out of a document. The verification of a release runs those under "Imperative (mise)" in the README, and under "mise (imperative)" and "Release archive (by hand)" in the installation guide. Every run first checks that the three are there. |
| `test-bash.sh` | Builds the bash that the smoke checklist runs in on macOS. Not shipped. |
| `release.py` | Finds the draft release, attaches the files, compares them after a new download. |
| `lib.sh` | Downloads, notices. |

To change an input, change its lines in `pins.sh` and let the pull request build. The versions follow the pinned
nixpkgs where the Nix package has the same component.

Locally, on a Mac:

```bash
SOURCE_SHA=$(git -C SRC rev-parse HEAD) bash .github/scripts/package-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
bash .github/scripts/verify-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
```

SRC is a clean checkout that declares X.Y.Z. Anywhere but on a hosted runner a file stands in
for the clipboard: the end-to-end test refuses a real one there. The Linux build needs Docker and a Linux machine.
