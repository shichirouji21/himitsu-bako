# Portable release archives

`.github/workflows/release-binaries.yml` builds one archive per platform that runs without anything else
being installed. How a release is made with it, step by step, is in [`docs/releasing.md`](../../../docs/releasing.md).

| Archive | Runner | Program | Bundled tools |
| --- | --- | --- | --- |
| `himitsu-bako-vX.Y.Z-macos-arm64.tar.gz` | `macos-15` | links libraries of macOS only | age, age-keygen, fzf |
| `himitsu-bako-vX.Y.Z-linux-arm64.tar.gz` | `ubuntu-24.04-arm` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |
| `himitsu-bako-vX.Y.Z-linux-x64.tar.gz` | `ubuntu-24.04` | static (musl) | age, age-keygen, fzf, wl-copy, wl-paste, xclip |

`SHA256SUMS` covers the three. 2.0.2 is the last release with an archive for macOS on Intel.

Each archive unpacks to:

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
  get in. Shared libraries in the archive would need one archive per C library, which the names do not
  allow. A bundled loader does not work here: the clipboard cleaner is the program started again by the path that
  the system reports for it, and that would be the loader's. A static build from Nix leaves `/nix/store` paths in
  the X11 libraries.
- **Two builds of one commit can differ on Linux x86-64.** There the linker gets two of GHC's libraries, bytestring and
  containers, now in one order and now in the other. The program has the same parts then, in other places, and
  another checksum. On the other platforms every build of one program gave the same bytes.
- **age and fzf are the upstream executables**, by checksum.
- **A launcher sets PATH.** The program looks its tools up on PATH, as with the Nix package, whose wrapper does the
  same. The cleaner inherits it. PATH cannot express a directory with `:` in its name, so the launcher refuses to
  run from one. macOS brings `pbcopy` and `pbpaste`; on Linux the bundled `wl-copy` runs the system's `cat`.

The macOS executables are built for macOS 12, which is age's own minimum, and that minimum is checked in each file;
they are run on macOS 15. They are signed ad hoc and not notarized. The Linux archives are run on Ubuntu 24.04 and,
without a clipboard, in the containers that `pins.sh` lists.

## Whose code is inside

Four statements define what the archives say about code of other projects. `components.py`, the lists in `pins.sh` and
the build scripts carry them out. All of it is an engineering reading of the licences, not legal advice.

1. **Projects.** Every project whose code is inside a shipped executable is in `COMPONENTS.tsv` and `NOTICE.md`, with
   the licence file that the project ships or, for a file that has none, what the file says of itself. Inside means:
   linked; compiled into a library from another project's code files, as xtrans is into libX11; or generated from
   another project's descriptions, headers or data, as libxcb is from xcb-proto.
2. **Sources.** For xclip, wl-copy and wl-paste, which are under the GPL, the archive has the source of every project
   inside them and the scripts that built them. The compiler's runtime library is covered by its exception. GMP's
   source is there too (LGPL).
3. **Notices of single files.** A project's licence file stands for the project, and its files can have further
   notices of contributors. Where the source is in the archive, `NOTICES-IN-SOURCE.txt` beside the licence file holds
   the comments with a copyright line from that source. This is an extract by search and does not claim to be
   complete; the source is the authority. Where the source is not in the archive (GHC's libraries, libgcc, the modules
   inside age and fzf), the archive has the licence files alone, and for GHC's libraries the works of other projects
   that were found in them. For libffi as GHC brings it along, the extract comes from GHC's source release.
4. **How it is known, and where it ends.**
   - The build detects what the linker's maps, the compilers' records and the generators' logs show. It ends when
     nothing owns a file that was linked, when an observed project has no notice or a notice names something that is
     not inside, when a source that is owed is missing, and when an object of a library in the clipboard tools was
     made from something that the library's own source does not have and no entry says from what. That last check goes
     by the names of files and needs the source of every such library.
   - Works of other projects inside what is compiled here were found by reading. That is the program with GHC's
     libraries, xclip, wl-clipboard, libXau and libXt. `pins.sh` lists them (`INNER_WORKS`,
     `WL_CLIPBOARD_DESCRIPTIONS`) and has a pin for each of the five sources; the build ends when one changes without
     a new reading, and when a listed work is linked where its entry does not say so. It was a search by words and
     reading, not a proof: code copied without a word about it is not found. In GHC's libraries, phrases of origin
     ("taken from", "borrowed from") were searched only in the files of what is linked.
   - Works of other projects inside Alpine's libraries (`LIBRARY_WORKS`) were found by one search in December 2026:
     the source files of the linked objects, for phrases of origin and for code files included from elsewhere.
     Alpine's packages have no pin here, so a library can come in at a later version that nobody searched.
   - Headers of other projects that a file includes are not counted, unless code or a table is generated from them.

Alpine's licence files, sources and recipes come from Alpine's own repository at the commit of the installed package.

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
| `components.toml`, `record.py` | The record of whose code is inside each executable, where each text comes from and why; what reads it and checks its form. |
| `build-haskell.sh`, `build-linux.sh` | The program; everything that is compiled for Linux, and its notices. |
| `launcher.sh` | `bin/himitsu-bako`. |
| `archive.sh` | Packs a tree, unpacks an archive after checking it. |
| `components.py`, `checks.py`, `e2e.py`, `verify-installed.sh`, `other-linux.sh`, `blackbox.sh`, `selftest.py`, `controls.sh` | The checks above. |
| `documented.py` | Takes the commands under a heading out of a document. The verification of a release runs those under "Imperative (mise)" in the README, and under "mise (imperative)" and "Release archive (by hand)" in the installation guide. Every run first checks that the three are there. |
| `version.py` | Fails before anything is built when a declaration of the version, a documented command or the changelog was forgotten, wherever it is. |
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
