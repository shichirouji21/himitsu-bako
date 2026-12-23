# shellcheck shell=bash disable=SC2034
# Pinned inputs of the portable release archives. Sourced by the packaging
# scripts; every download is checked against the SHA-256 (or Git commit)
# below before it is used. Bumping an input means updating its line here.
#
# Versions follow the pinned nixpkgs of flake.lock where the Nix package
# has the same component (GHC 9.10.3, age 1.3.1, fzf 0.72.0, wl-clipboard
# 2.3.0, xclip 0.13), so the archives bundle what the Nix package wraps.

# The Haskell toolchain: official GHC and cabal-install binary distributions.
GHC_VERSION=9.10.3
GHC_URL_BASE=https://downloads.haskell.org/ghc/9.10.3
GHC_ASSET_macos_arm64=ghc-9.10.3-aarch64-apple-darwin.tar.xz
GHC_SHA256_macos_arm64=9f50ddd87be5cb994c719402778d6c7fdd341934fd4fbc0fcc3ecb40d49f860c
GHC_ASSET_macos_x64=ghc-9.10.3-x86_64-apple-darwin.tar.xz
GHC_SHA256_macos_x64=01e4ff9530c124408db0b0f9ec7e4be35b300a6aee939c5758d1acf22d51693f
GHC_ASSET_linux_arm64=ghc-9.10.3-aarch64-alpine3_18-linux.tar.xz
GHC_SHA256_linux_arm64=4866d3b241c59860f2f6eaa2a5e96632113e57100b911ff8aa936665cc0045fe
GHC_ASSET_linux_x64=ghc-9.10.3-x86_64-alpine3_18-linux.tar.xz
GHC_SHA256_linux_x64=0253c087da23aabfb6521e741cd3a35d3fcde201d74e34cd293b2bbde722432d

CABAL_VERSION=3.16.1.0
CABAL_URL_BASE=https://downloads.haskell.org/~cabal/cabal-install-3.16.1.0
CABAL_ASSET_macos_arm64=cabal-install-3.16.1.0-aarch64-darwin.tar.xz
CABAL_SHA256_macos_arm64=e02f4561fbce72b198a3c6c81b9f211f9c7cbf40c073f8f2ee59f835dd1dd502
CABAL_ASSET_macos_x64=cabal-install-3.16.1.0-x86_64-darwin.tar.xz
CABAL_SHA256_macos_x64=e09fec9aa6379d79a749d337446fa72f03f880a577d149c7b039592860bea095
CABAL_ASSET_linux_arm64=cabal-install-3.16.1.0-aarch64-linux-alpine3_22.tar.xz
CABAL_SHA256_linux_arm64=9a49d42a0d4962c960feab3ec2bcf6956bcc4ef04699237e4c0ab50037341f68
CABAL_ASSET_linux_x64=cabal-install-3.16.1.0-x86_64-linux-alpine3_12.tar.xz
CABAL_SHA256_linux_x64=5ebe58932e7856dd08e5617414597c5d07799d72796faf24d23f2355ca37b3df

# Hackage snapshot for the unit tests' libraries (tasty, QuickCheck). The
# executable itself links only the libraries that come with GHC.
HACKAGE_INDEX_STATE=2026-12-01T00:00:00Z

# Oldest macOS the archives are built for: age 1.3.1's binaries need 12.0,
# so the program is built for the same.
MACOS_DEPLOYMENT_TARGET=12.0

# Linux builds run in this Alpine image (musl, static linking), by digest.
ALPINE_IMAGE=docker.io/library/alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2

# Systems the unpacked Linux archive is run on besides the build machine: a current musl one and two old
# glibc ones (2.28 and 2.23), by digest.
OTHER_LINUX_IMAGES='
docker.io/library/alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2
docker.io/library/debian:10@sha256:58ce6f1271ae1c8a2006ff7d3e54e9874d839f573d8009c20154ad0f2fb0a225
docker.io/library/ubuntu:16.04@sha256:1f1a2d56de1d604801a9671f301190704c25d604a416f59e03c04f5c6ffee0d6
'

# age and age-keygen: the upstream release archives.
AGE_VERSION=1.3.1
AGE_URL_BASE=https://github.com/FiloSottile/age/releases/download/v1.3.1
AGE_ASSET_macos_arm64=age-v1.3.1-darwin-arm64.tar.gz
AGE_SHA256_macos_arm64=01120ea2cbf0463d4c6bd767f99f3271bbed1cdc8a9aa718a76ba1fe4f01998b
AGE_ASSET_macos_x64=age-v1.3.1-darwin-amd64.tar.gz
AGE_SHA256_macos_x64=2b233301ad21ab7b1eabd9ae1198a164005fa4928fcdd745d47c39f8593209d7
AGE_ASSET_linux_arm64=age-v1.3.1-linux-arm64.tar.gz
AGE_SHA256_linux_arm64=c6878a324421b69e3e20b00ba17c04bc5c6dab0030cfe55bf8f68fa8d9e9093a
AGE_ASSET_linux_x64=age-v1.3.1-linux-amd64.tar.gz
AGE_SHA256_linux_x64=bdc69c09cbdd6cf8b1f333d372a1f58247b3a33146406333e30c0f26e8f51377

# fzf: the upstream release archives (the binary alone) and its licence.
FZF_VERSION=0.72.0
FZF_URL_BASE=https://github.com/junegunn/fzf/releases/download/v0.72.0
FZF_ASSET_macos_arm64=fzf-0.72.0-darwin_arm64.tar.gz
FZF_SHA256_macos_arm64=4cbf87e8e8a342614c1e3e74670ceb18c2af998c4d4d0c379cfee9b520774e90
FZF_ASSET_macos_x64=fzf-0.72.0-darwin_amd64.tar.gz
FZF_SHA256_macos_x64=561c9db95cc1f75c8ad7e1d4461b2da0c8461189041f610ff1205f6303b84634
FZF_ASSET_linux_arm64=fzf-0.72.0-linux_arm64.tar.gz
FZF_SHA256_linux_arm64=a0a5b50730f568c5f08b8dbba1e6e598db253e1856d371290086786b889b996b
FZF_ASSET_linux_x64=fzf-0.72.0-linux_amd64.tar.gz
FZF_SHA256_linux_x64=0e58e4bd0b3c5d68c56b54c460a6863d0de79633ed18d388575a960ab447b006

# Licence texts of what the upstream executables have inside, besides age's own, which its archive
# carries. The compiler writes the list of modules and its own version into each executable;
# components.py reads it, and the build fails when this table and that list differ in either
# direction. "runtime" is the language runtime and standard library. The checksums are those of the
# licence files in the module archives whose hashes the executables record.
# Each line: tool | component | version | licence | SHA-256 | URL [URL...] [| b64 when a server returns base64].
# A second address is asked when the first one fails. It is another project's copy of the same text, as the
# checksum shows.
UPSTREAM_NOTICES='
age|edwards25519|v1.1.0|BSD-3-Clause|2d36597f7117c38b006835ae7f537487207d8ec407aa9d9980794b2030cbc067|https://raw.githubusercontent.com/FiloSottile/edwards25519/v1.1.0/LICENSE
age|hpke|v0.4.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE
age|nistec|v0.0.4|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://raw.githubusercontent.com/FiloSottile/nistec/v0.0.4/LICENSE
age|x/crypto|v0.45.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/crypto/+/refs/tags/v0.45.0/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
age|x/sys|v0.38.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/sys/+/refs/tags/v0.38.0/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
age|x/term|v0.37.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/term/+/refs/tags/v0.37.0/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
age|runtime|1.25.5|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/go/+/refs/tags/go1.25.5/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
fzf|fzf|0.72.0|MIT|a296f423c0d30ce3581435e78e7e36c5fe73984a882d8720c72e713b4593588b|https://raw.githubusercontent.com/junegunn/fzf/v0.72.0/LICENSE
fzf|charlievieth/fastwalk|v1.0.14|MIT and BSD-3-Clause|2433a04efb9330946ad8c198790cf595af15ac04c7a5e58f3b951ee3f253dba0|https://raw.githubusercontent.com/charlievieth/fastwalk/v1.0.14/LICENSE
fzf|charlievieth/fastwalk|v1.0.14|MIT and BSD-3-Clause|2d36597f7117c38b006835ae7f537487207d8ec407aa9d9980794b2030cbc067|https://raw.githubusercontent.com/charlievieth/fastwalk/v1.0.14/go.LICENSE
fzf|junegunn/go-shellwords|v0.0.0-20250127100254-2aa3b3277741|MIT|dce57e2906b8ebfc7a0978105aac3082ddceb8a1f673bec71b9c8dc5df51c5d7|https://raw.githubusercontent.com/junegunn/go-shellwords/2aa3b3277741/LICENSE
fzf|mattn/go-isatty|v0.0.20|MIT|08eab1118c80885fa1fa6a6dd7303f65a379fcb3733e063d20d1bbc2c76e6fa1|https://raw.githubusercontent.com/mattn/go-isatty/v0.0.20/LICENSE
fzf|rivo/uniseg|v0.4.7|MIT|a59885f5f0f3b3c07cf9444db5fe399b6f0791eac82055f7b85cc65500551039|https://raw.githubusercontent.com/rivo/uniseg/v0.4.7/LICENSE.txt
fzf|x/sys|v0.35.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/sys/+/refs/tags/v0.35.0/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
fzf|x/term|v0.34.0|BSD-3-Clause|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/term/+/refs/tags/v0.34.0/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/hpke/v0.4.0/LICENSE|b64
fzf|runtime|1.23.12|BSD-3-Clause|2d36597f7117c38b006835ae7f537487207d8ec407aa9d9980794b2030cbc067|https://go.googlesource.com/go/+/refs/tags/go1.23.12/LICENSE?format=TEXT https://raw.githubusercontent.com/FiloSottile/edwards25519/v1.1.0/LICENSE|b64
'

# GHC's source release. It carries the libraries that GHC's binary distributions bring along, as GHC
# built them: GMP (its release without the documentation, and GHC's patch), which the macOS
# distributions link into every program and whose licence asks for this source; and libffi, which the
# Linux distributions link into the runtime system. (On Linux GMP is Alpine's.)
GHC_SOURCE_ASSET=ghc-9.10.3-src.tar.xz
GHC_SOURCE_SHA256=d266864b9e0b7b741abe8c9d6a790d7c01c21cf43a1419839119255878ebc59a
GHC_GMP_VERSION=6.3.0
GHC_LIBFFI_VERSION=3.4.6

# Linux clipboard tools, built from source as static musl executables.
WL_CLIPBOARD_VERSION=2.3.0
WL_CLIPBOARD_GIT=https://github.com/bugaevc/wl-clipboard.git
WL_CLIPBOARD_TAG=v2.3.0
WL_CLIPBOARD_COMMIT=67a7b937895bceec1ae5ccebb10216f63f70ca1b
XCLIP_VERSION=0.13
XCLIP_GIT=https://github.com/astrand/xclip.git
XCLIP_TAG=0.13
XCLIP_COMMIT=9aa7090c3b8b437c6489edca32ae43d82e0c1281
# Alpine 3.23 ships libXau and libXt without static libraries (xclip needs
# both, through libxcb and libXmu); they are built here, at Alpine's versions.
# When X.Org's server does not answer, Alpine's copy of the same file is taken.
XORG_MIRROR=https://distfiles.alpinelinux.org/distfiles/v3.23
LIBXAU_VERSION=1.0.12
LIBXAU_URL=https://www.x.org/releases/individual/lib/libXau-1.0.12.tar.xz
LIBXAU_SHA256=74d0e4dfa3d39ad8939e99bda37f5967aba528211076828464d2777d477fc0fb
LIBXT_VERSION=1.3.1
LIBXT_URL=https://www.x.org/releases/individual/lib/libXt-1.3.1.tar.xz
LIBXT_SHA256=e0a774b33324f4d4c05b199ea45050f87206586d81655f8bef4dba434d931288

# The C compiler's runtime library (libgcc), linked into the static Linux
# executables, is under the GPL with the GCC Runtime Library Exception. The texts are of this
# version; the build fails when Alpine's compiler is another.
GCC_RUNTIME_VERSION=15.2.0
GCC_RUNTIME_NOTICES='
COPYING.RUNTIME|9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74|https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-15.2.0/COPYING.RUNTIME
COPYING3|8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903|https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-15.2.0/COPYING3
'

# The bash that the smoke checklist runs in on macOS (test-bash.sh). Not shipped.
TEST_BASH_VERSION=5.2.37
TEST_BASH_URL='https://ftp.gnu.org/gnu/bash/bash-5.2.37.tar.gz https://mirrors.kernel.org/gnu/bash/bash-5.2.37.tar.gz https://ftpmirror.gnu.org/gnu/bash/bash-5.2.37.tar.gz'
TEST_BASH_SHA256=9599b22ecd1d5787ad7d3b7bf0c59f312b3396d1e281175dd1f8a4014da621ff

# ---------------------------------------------------------------- works of other projects inside a component
# README.md beside this file defines what is listed ("Whose code is inside"). The linker's map does not show
# that a library holds a file which its authors copied from elsewhere. For what is compiled here, such works
# were found by reading the sources that these lines name; the build ends when a pin above names another
# source, until that one was read too.
REVIEWED_GHC_SOURCE_SHA256=d266864b9e0b7b741abe8c9d6a790d7c01c21cf43a1419839119255878ebc59a
REVIEWED_XCLIP_COMMIT=9aa7090c3b8b437c6489edca32ae43d82e0c1281
REVIEWED_WL_CLIPBOARD_COMMIT=67a7b937895bceec1ae5ccebb10216f63f70ca1b
REVIEWED_LIBXAU_SHA256=74d0e4dfa3d39ad8939e99bda37f5967aba528211076828464d2777d477fc0fb
REVIEWED_LIBXT_SHA256=e0a774b33324f4d4c05b199ea45050f87206586d81655f8bef4dba434d931288
# GHC's libraries that are linked into the program. Only these were read; the build ends when another one comes in.
REVIEWED_GHC_LIBRARIES='base bytestring containers deepseq directory exceptions filepath ghc-bignum ghc-boot-th ghc-internal ghc-prim os-string process rts template-haskell time transformers unix'

# In what GHC brings along. The build looks for the objects of every entry on every platform. It ends when
# none is linked on a platform that the entry names, and when one is linked, with something of it left, on a
# platform that the entry does not name. The entries for "none" are works that are not linked today.
# Each line: archive | objects | platforms, all or none | other platforms: why the object is linked there without the
# work | component | version | licence | what it is | text.
# An object "symbol:PART" is known by a part of the name of its symbols: several have the same file name.
# Text: "ghc:PATH", a file of GHC's source release or of the libffi in it; "ghc:PATH:FIRST-LAST", those lines of it;
# or "SHA-256 URL".
INNER_WORKS='
libHSrts|Hash|all||xxHash|0.8.3|BSD-2-Clause|the hash function of GHC'"'"'s runtime system (rts/xxhash.h), by Yann Collet|ghc:rts/xxhash.h:1-34
libHSghc-internal|GeneralCategory SimpleLowerCaseMapping SimpleTitleCaseMapping SimpleUpperCaseMapping DerivedCoreProperties|all||unicode-character-database|15.1.0|Unicode-3.0|the Unicode Character Database 15.1.0, as tables in GHC'"'"'s library ghc-internal. Unicode, Inc. gives its data files out under the Unicode License v3; its text is taken from the licence list of SPDX, version 3.25.0|f7db81051789b729fea528a63ec4c938fdcb93d9d61d97dc8cc2e9df6d47f2a1 https://raw.githubusercontent.com/spdx/license-list-data/d685a936bed3dbdd9b668c51f5e0f467ed5d1bd5/text/Unicode-3.0.txt
libHSghc-internal|GeneralCategory SimpleLowerCaseMapping SimpleTitleCaseMapping SimpleUpperCaseMapping DerivedCoreProperties|all||unicode-data|ghc-9.10.3|BSD-3-Clause|the modules of GHC'"'"'s library ghc-internal around those tables, by Composewell Technologies and contributors|ghc:libraries/ghc-internal/tools/ucd2haskell/LICENSE
libHSghc-internal|UTF8|all||text|ghc-9.10.3|BSD-2-Clause|UTF-8 routines of the package text in GHC'"'"'s library ghc-internal, by Tom Harper, Bryan O'"'"'Sullivan and Duncan Coutts|ghc:libraries/text/LICENSE
libHSbase|Byte|all||primitive|ghc-9.10.3|BSD-3-Clause|byte arrays derived from the package primitive in GHC'"'"'s library base (Data.Array.Byte), by Roman Leshchinskiy|cd6b51ecce7bc97a7bbd8500797c350a72f2f9c8e3aaf9d7154b9064d16316ea https://raw.githubusercontent.com/haskell/primitive/0b64fae48295f566fc6fec8e86f268924eb27683/LICENSE
libHSghc-internal|md5|all||md5|ghc-9.10.3|public domain|the MD5 code in GHC'"'"'s library ghc-internal (cbits/md5.c), written by Colin Plumb; the text is the statement in that file|ghc:libraries/ghc-internal/cbits/md5.c:1-16
libHSrts|Elf|linux_arm64 linux_x64||llvm-elf-relocations|ghc-9.10.3|NCSA|the numbers of ELF relocations in GHC'"'"'s runtime system (rts/linker/ELFRelocs), from the LLVM project|ghc:rts/linker/ELFRelocs/LICENSE-LLVM.TXT
libHSunix|execvpe|macos_arm64|linux_arm64 linux_x64: the C library has execvpe, and the object is one jump to it|bsd-execvp|ghc-9.10.3|BSD-4-Clause-UC|a derivative of BSD'"'"'s execvp in the library unix (cbits/execvpe.c), by the Regents of the University of California. SPDX says of this licence that it "captures the retroactive deletion of the third (advertising) clause", which the file still prints, and names the notice of the University: ftp://ftp.cs.berkeley.edu/pub/4bsd/README.Impt.License.Change (its licence list 3.25.0, BSD-4-Clause-UC)|ghc:libraries/unix/cbits/execvpe.c:32-67
libHSghc-internal|Generics|linux_arm64 linux_x64 macos_arm64||singletons|ghc-9.10.3|BSD-3-Clause|class declarations copied from the package singletons in GHC'"'"'s library ghc-internal, by Richard Eisenberg|0570e5dff3a7f66dfdf19a9b59bc08fda5453f9a1a93ef2ddabd844ec7ad9038 https://raw.githubusercontent.com/goldfirere/singletons/fa0006a7984f84a97d9e17fbe02e7d3f4d5cdb0a/LICENSE
libCffi|closures|linux_arm64 linux_x64||dlmalloc-ghc|libffi-3.4.6|public domain|the memory allocator of Doug Lea in libffi (src/dlmalloc.c), as GHC'"'"'s runtime system brings libffi along; the text is the statement in that file|ghc:libffi-3.4.6/src/dlmalloc.c:2-5
libHScontainers|symbol:DataziIntMapziInternal_|none||lens|-|BSD-2-Clause|alterF of Data.IntMap, taken from the package lens (Control.Lens.At), by Edward Kmett|-
libHSunix|symbol:SystemziPosixziDynamicLinkerziModule symbol:SystemziPosixziDynamicLinkerziPrim_|none||c2hs|-|not read|the old interface to the dynamic linker, derived from a module of c2hs by M. Weber and M. Chakravarty|-
libHSbytestring|symbol:DataziByteStringziBuilderziRealFloat|none||ryu|-|not read|floating-point numbers as text by the algorithm Ryu, by Lawrence Wu|-
'

# In the libraries that are linked into the clipboard tools for Linux. An entry applies where one of its objects is
# linked. Alpine's libraries have no pin, so this comes from one search of their sources and not from a reading of
# each version. But the build ends when an object of any of these libraries was made from something that the
# library's own source does not have, and no entry here names it.
# Each line: archive | objects | component | where it is from | licence | what it is.
# Where from: "package", an Alpine package that is installed for the build, with its own notice and source;
# "FILE~WORD", a file of the library's source, and a word of the comment in it whose first paragraph serves as the
# text. The comments that have the words after a further "~" are added whole.
# Component "-": the library made the object from its own source, which is no C file.
LIBRARY_WORKS='
libICE|icetrans|xtrans|package||the code for connections in libICE
libX11|xim_trans|xtrans|package||the code for connections in libX11
libX11|KeysymStr StrKeysym|xorgproto|package||the names of the keys in libX11, a table made from keysymdef.h
libxcb|xproto bigreq xc_misc|xcb-proto|package||the functions for the X protocol in libxcb, generated from its descriptions
libffi|closures|dlmalloc|dlmalloc.c~Doug Lea|public domain|the memory allocator of Doug Lea in libffi
libXdmcp|Wraphelp|des-eay|Wraphelp.c~eay~Export Requirements|none named in the file|DES routines written by eay@psych.psy.uq.oz.au, in a version derived from OpenBSD: the DES code of the X authorization XDM-AUTHORIZATION-1 in libXdmcp, whose own licence is in licenses/libxdmcp. The X.org Foundation gives the file out in libXdmcp with a notice on the export and import of cryptography, which is in the text
libXt|StringDefs|-|||
libwayland-client|meson-generated_.._wayland-protocol|-|||
'

# In wl-clipboard: protocol descriptions of other projects in its own source (src/protocol), from which its
# build generates code for wl-copy and wl-paste. The build ends when it uses one that is not listed here.
# Each line: file | component | licence | what it is | the lines of the file that hold its notice.
WL_CLIPBOARD_DESCRIPTIONS='
gtk-primary-selection.xml|gtk-primary-selection|MIT|a description of a Wayland protocol, by Red Hat|4-23
wlr-data-control-unstable-v1.xml|wlr-data-control|HPND-sell-variant|a description of a Wayland protocol, by Simon Ser and Ivan Molodetskikh|4-26
gtk-shell.xml|gtk-shell|LGPL-2.0-or-later (GTK'"'"'s; the file itself names none)|GTK'"'"'s description of its private Wayland protocol, byte for byte gdk/wayland/protocol/gtk-shell.xml of GTK 3.24.43 and of 4.16.0. The file carries no copyright line and no licence text, here or in GTK, so none is added. The LGPL allows use under the GPL, whose text is in licenses/wl-clipboard|
'
