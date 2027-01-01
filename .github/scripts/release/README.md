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
licenses/                             NOTICE.md, BUILD-INFO.txt, COMPONENTS.tsv, OBSERVED.tsv, licence texts, sources/
```

## How they are built, and why this way

- **The same compiler everywhere.** GHC and cabal-install are the official binary distributions, by checksum. The
  program needs only libraries that come with GHC, so it is built before any package index exists.
- **Linux is static.** The program, xclip and wl-clipboard are linked against musl in an Alpine container named by
  digest. One archive per architecture then serves glibc and musl systems, and nothing of the build machine can
  get in. The image's own packages are upgraded before others are added. Otherwise, once Alpine has rebuilt musl, the
  container has the new musl beside the image's older musl-utils, and the notices cannot name one version. Shared
  libraries in the archive would need one archive per C library, which the names do not allow. A bundled loader does
  not work here: the clipboard cleaner is the program started again by the path that the system reports for it, and
  that would be the loader's. A static build from Nix leaves `/nix/store` paths in the X11 libraries.
- **Two builds of one commit can differ on Linux x86-64.** There the linker gets two of GHC's libraries, bytestring and
  containers, now in one order and now in the other. The program has the same parts then, in other places, and
  another checksum. On the other platforms every build of one program gave the same bytes.
- **age and fzf are the upstream executables**, by checksum.
- **A launcher sets PATH.** The program looks its tools up on PATH, as with the Nix package, whose wrapper does the
  same. The cleaner inherits it. PATH cannot express a directory with `:` in its name, so the launcher refuses to
  run from one. macOS brings `pbcopy` and `pbpaste`; on Linux the bundled `wl-copy` runs the system's `cat`.
- **Every path in an archive begins with `./`.** That is why mise needs to be 2026.1.9 or later, and it is also what stops
  a mise before 2026.1.3 from installing the archive for Apple silicon on an Intel Mac: it chooses that archive there and
  cannot extract it.

The macOS executables are built for macOS 12, which is age's own minimum, and that minimum is checked in each file;
they are run on macOS 15. They are signed ad hoc and not notarized. The Linux archives are run on Ubuntu 24.04 and,
without a clipboard, in the containers that `pins.sh` lists.

## Whose code is inside

`components.toml` is the record: one entry for each project whose code is inside a shipped executable, with what shows that, the
source of its licence text, how that source is authenticated, what the licence asks for, and the reasons where a judgement was
made. `notices.py` writes the notices from it, and `provenance.py` checks them. Four statements define what the archives say. All of
it is an engineering reading of the licences, not legal advice.

1. **Projects.** Every project whose code is inside a shipped executable has an entry, on the platforms where it is inside.
   Inside means: linked; compiled in from another project's code file, as xtrans is into libX11; generated from another project's
   descriptions, headers or data, as libxcb is from xcb-proto; or carried over from another project's source into a component's own
   or into the program's, where that source says so or a comparison shows it. Constants and layouts that the compilers' libraries
   took from the headers of kernels and C libraries, to talk to them, are not counted. A table whose content is more than an
   interface is, as the key names of X11 are.
2. **Texts.** A licence text is the file that the project's own source of the shipped version gives as its licence, chosen by that
   source's own metadata where it has some; for a work without a licence file, what its file says of itself. It comes from a
   source that is authenticated: by a checksum, a commit, or the hash that an executable records for a module. It never comes from an
   installed compiler's documentation, where the libraries have the compiler's licence, and never from another project's copy of
   the same words. Where a version cannot be known, the entry says which source was taken and why.
3. **Notices of single files.** A licence file stands for its project and does not name every holder in its files. For GHC's
   libraries, the upstream executables and their modules, and every project whose source is in the archive,
   `NOTICES-IN-SOURCE.txt` beside the licence has the lines that name a holder, each with a file that has it, and the terms beside
   them. This is an extract by search and does not claim to be complete; the source is the authority. The check asks that each
   holder's line stands somewhere in the extract and that a cited file has it. It does not ask that every file with the same line
   is cited, nor whether the number of further files is right.
4. **Materials.** The archive has the source of every project inside xclip, wl-copy and wl-paste, which are under the GPL. The
   compiler's runtime library is covered by its exception. It has GMP's source (LGPL), and what linking the program with
   another GMP needs besides: the program's own source and every script that the build of an archive reads. `NOTICE.md` names the
   compiler and the container that are needed too.

How the set is known, and where that ends:

| Projects | Two routes that must agree | Found by neither |
| --- | --- | --- |
| GHC's libraries and runtime system | the linker's map; the build plan | |
| the modules, compilers and projects of age, age-keygen and fzf | the record that the compiler wrote into each; the packages in its table of functions | |
| Alpine's libraries, libXau, libXt | the linkers' maps; Alpine's package database, the build itself | with which versions of xtrans, xcb-proto and xorgproto Alpine built its libraries |
| protocol descriptions | the generators' log; the files of the build | |
| works inside a component | reading and searching the sources; the object or file that brings the work in | code that was copied without a word about it |

The search for works inside a component (`marks.py`) reads the comments of the sources of what is inside: GHC's libraries and
runtime system, the files that the upstream executables name, and xclip, wl-clipboard, libXau, libXt and GHC's libffi. It
looks for licence files and vendored directories below a project's own top, terms of a licence, the names of other projects'
data, and phrases of origin. Every hit is explained by an entry or by a line of the reviewed list `dismissed` in the record; a
line that explains nothing any more is a fault. It cannot show that no work is missing. Two works in the record have no word
that it finds, and rest on reading, on the build's own evidence and on the pins alone: `gtk-shell`, and `ryu`, which is not
linked. The record lists them (`search`), and a search that finds fewer works, or more, fails. A file with another holder
under the same terms is no hit either, as `plugin/client.go` in age; the extracts show such holders. The sources that were
read are named in the record (`reviewed`), and another version fails until it was read too. For Alpine's other libraries the
build checks that each linked object was made from the library's own source, by the names of files, or that the record says
from what; their sources were searched once, in December 2026, and a later version can come in that nobody searched.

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
4. `provenance.py`: every notice against its project's own source, at the two levels below.

The suite runs once, whole, and nothing that fails is run again to get a pass. What remains of timing control: the
suite runs with one job per CPU beyond the first, at most four, because some scenarios aim a signal at a moment
measured on the machine and an overloaded machine would distort it; those scenarios run one at a time; and the
end-to-end test waits for what it expects to see, up to a limit, not for a fixed time.

The checks are checked too: `selftest.py` plants faults that need no archive and runs first in every run;
`controls.sh` and, for the notices, `provenance_controls.py` plant faults in copies of each platform's real archive, and every
check must name its fault.

### The notices, at two levels

`provenance.py` takes from the packaging the record, the pins, the words of `NOTICE.md` and of an extract's head
(`record.py`), and two modules that both use: `sources.py`, which fetches and authenticates, and `readers.py`, which reads
linkers' maps and executables' records and is tested on both in every run. What is filled into the words, which text belongs
to which component and which version is inside it works out itself. It runs nothing from the archive, so one machine can check
the archives of all platforms.

- **Archive only** needs the archive and the network. The check works out from the authenticated sources what `licenses/` must
  hold, and compares the whole in both directions: each text, chosen by the project's own metadata where it has some; every
  line of `COMPONENTS.tsv` and `OBSERVED.tsv`; `NOTICE.md` and `BUILD-INFO.txt` word for word; the head, the holders and the
  quotations of each extract; the sources and scripts that are carried, by name and content. Versions, and licence names where
  the metadata has one, are those that the sources, Alpine's recipes and the upstream executables state themselves, and these
  executables are upstream's. Nothing is there that no entry explains.

  This level cannot tell whether the executable `himitsu-bako` and the Linux tools were built from the sources beside them,
  nor in which of these executables a linked library or work lies. A component that neither the archive nor the record names
  it finds only when an upstream executable records it.
- **With build evidence** adds what the tools of the build and the job wrote: the libraries and objects in the linkers' maps,
  the build plan with its versions and the generators' log are those of the entries, in both directions; the compiler is built
  from the source release that the texts come from; Alpine's versions and commits and the list of the container's packages are
  those of its package database; the commits of the program and of the scripts, and whether a tag or a candidate was built,
  are what the job was given. The evidence is bound to its archive and program by their checksums, which the same job wrote.

Everything that an archive says under `licenses/`, and every choice that the record makes, rests on one of three things:

- **Worked out and compared.** A component of its own says itself what it is: a module in its own file and by the hash that
  the executables record, a toolchain by its version file, a library of GHC and the program by their Cabal files, an Alpine
  package by its recipe, GMP, libffi, libXau, libXt, xclip and wl-clipboard by the file from which they are configured. For
  these the record's version, its source, the number by which it calls that source, the files that it takes as the licence,
  and whether there is an extract are compared with what the component or its source says. A Cabal file names its licence
  file; elsewhere every licence file at the top of the source has to be among the texts, and nothing else. What several
  upstream executables record of one component has to be alike. In which executables a component or work is, is compared in
  both directions: with what age, age-keygen and fzf record and with their tables of functions, and for what is linked here,
  with the evidence, with the linkers' maps. An executable that has it and is not named is a fault, and so is one that is
  named and shows nothing of it. That a tool under the GPL needs the source of everything inside it, and GMP what linking it
  again needs, is compared too.
- **The record's reviewed word**, where nothing else says it. For a work inside another component: its name, `source`, `text`
  and `licence`. For any component whose own metadata names no licence: `licence`. For a source that does not state its
  version, as a single file from a repository: `what`, the words that name it; the checksum beside them is checked. Without
  the evidence: in which of `himitsu-bako`, `xclip`, `wl-copy` and `wl-paste` something linked is (`inside`). Everywhere:
  `place`, `asks` beyond the two rules above, `why`, `notice` and `elsewhere`. Besides the entries: `excluded`, `dismissed`,
  `reviewed`, `rests_on_reading`, `own_objects`, `build_scripts` (the self-test looks whether a listed script uses one that is
  not listed), and the words of `NOTICE.md` and of an extract's head but for what is filled in. The terms of GCC's library
  come from GCC's repository on its mirror, by checksum, with the version in the address.
- **The archive's own word**, because nothing else says it: the number of Alpine's build of gcc without the evidence, and the
  run that built it. Without the evidence also the commits of the program and of the scripts, whether a tag or a candidate was
  built, the commit of each Alpine package's recipe, and what the list of the container's packages has.

With `--archive` the unpacked tree is compared with the packed file, and the receipt names that file with its checksum.
Without it the receipt says that a tree was checked and names no archive. A source that was fetched before is checked again
before it is used: files by their checksum, modules by the hash over their files, repositories by Git's own check of every
object.

What the comparison does not ask: a commit counts as a project's when the project's address answers for it, and GitHub answers
for the commits of forks under the address of their parent; for Alpine's recipes the evidence names the commit, and for the
program the tag does at a release. The modes of files and the place that a link leads to are not compared between tree and
archive; `checks.py` looks at them in the tree. An extract may give fewer of the terms than the file has, but none that it
does not have.

A control holds only when the check reports exactly the kinds of fault that were planted, and about nothing else. For each way
in which a source is authenticated there is one that serves a changed source.

The build job runs both and keeps their receipts (`notice-receipts-*`) and the evidence (`build-evidence-*`). For a downloaded archive:

```bash
python3 .github/scripts/release/provenance.py --root UNPACKED --archive ARCHIVE --platform linux_x64 --work WORK_DIR --receipt RECEIPT
```

A receipt names the record that the check went by and says whether the archive carries the same one. A newer record may judge an
older archive.

A fault is never repaired by changing the record or a pin to what the archive has: the source is read again first.

## Files

| File | Role |
| --- | --- |
| `../package-release-asset.sh` | Builds one archive tree natively. |
| `../verify-release-asset.sh` | Verifies an unpacked archive with its source at hand. |
| `../verify-mise-install.sh` | Verifies what mise installed. |
| `pins.sh` | Every external input of the build: versions, URLs, checksums, commits. |
| `components.toml`, `record.py` | The record of whose code is inside; what reads it and checks its form. |
| `notices.py` | Writes the notices from the record. |
| `provenance.py`, `marks.py`, `provenance_controls.py` | The check of the notices against their sources; the search for marks of another origin; the faults that the check must find. |
| `sources.py`, `readers.py` | Fetching and authenticating sources; reading linkers' maps and executables' records. |
| `build-haskell.sh`, `build-linux.sh` | The program; everything that is compiled for Linux, and the sources of its libraries. |
| `launcher.sh` | `bin/himitsu-bako`. |
| `archive.sh` | Packs a tree, unpacks an archive after checking it. |
| `components.py`, `checks.py`, `e2e.py`, `verify-installed.sh`, `other-linux.sh`, `blackbox.sh`, `selftest.py`, `controls.sh` | The checks above. |
| `documented.py` | Takes the commands under a heading out of a document. The verification of a release runs those under "Imperative (mise)" in the README, and under "mise (imperative)" and "Release archive (by hand)" in the installation guide. Every run first checks that the three are there. |
| `version.py` | Fails before anything is built when a declaration of the version, a documented command or the changelog was forgotten, wherever it is. |
| `test-bash.sh` | Builds the bash that the smoke checklist runs in on macOS. Not shipped. |
| `release.py` | Finds the draft release, attaches the files, compares them after a new download. |
| `lib.sh` | Downloads, and the platforms of a release. |

To change an input, change its lines in `pins.sh` and let the pull request build. The versions follow the pinned
nixpkgs where the Nix package has the same component.

Locally, on a Mac:

```bash
SOURCE_SHA=$(git -C SRC rev-parse HEAD) bash .github/scripts/package-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
bash .github/scripts/verify-release-asset.sh SRC STAGE macos arm64 vX.Y.Z himitsu-bako
```

SRC is a clean checkout that declares X.Y.Z. Anywhere but on a hosted runner a file stands in
for the clipboard: the end-to-end test refuses a real one there. The Linux build needs Docker and a Linux machine.
