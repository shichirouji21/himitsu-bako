# shellcheck shell=bash disable=SC2034
# Pinned inputs of the portable release archives. Sourced by the packaging
# scripts; every download is checked against the SHA-256 (or Git commit)
# below before it is used. Bumping an input means updating its line here.
# Whose code is inside them, and where the licence texts come from, is in
# components.toml, which also names the sources that were read for that.
#
# Versions follow the pinned nixpkgs of flake.lock where the Nix package
# has the same component (GHC 9.10.3, age 1.3.1, fzf 0.72.0, wl-clipboard
# 2.3.0, xclip 0.13), so the archives bundle what the Nix package wraps.

# The Haskell toolchain: official GHC and cabal-install binary distributions.
GHC_VERSION=9.10.3
GHC_URL_BASE=https://downloads.haskell.org/ghc/9.10.3
GHC_ASSET_macos_arm64=ghc-9.10.3-aarch64-apple-darwin.tar.xz
GHC_SHA256_macos_arm64=9f50ddd87be5cb994c719402778d6c7fdd341934fd4fbc0fcc3ecb40d49f860c
GHC_ASSET_linux_arm64=ghc-9.10.3-aarch64-alpine3_18-linux.tar.xz
GHC_SHA256_linux_arm64=4866d3b241c59860f2f6eaa2a5e96632113e57100b911ff8aa936665cc0045fe
GHC_ASSET_linux_x64=ghc-9.10.3-x86_64-alpine3_18-linux.tar.xz
GHC_SHA256_linux_x64=0253c087da23aabfb6521e741cd3a35d3fcde201d74e34cd293b2bbde722432d

CABAL_VERSION=3.16.1.0
CABAL_URL_BASE=https://downloads.haskell.org/~cabal/cabal-install-3.16.1.0
CABAL_ASSET_macos_arm64=cabal-install-3.16.1.0-aarch64-darwin.tar.xz
CABAL_SHA256_macos_arm64=e02f4561fbce72b198a3c6c81b9f211f9c7cbf40c073f8f2ee59f835dd1dd502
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
AGE_ASSET_linux_arm64=age-v1.3.1-linux-arm64.tar.gz
AGE_SHA256_linux_arm64=c6878a324421b69e3e20b00ba17c04bc5c6dab0030cfe55bf8f68fa8d9e9093a
AGE_ASSET_linux_x64=age-v1.3.1-linux-amd64.tar.gz
AGE_SHA256_linux_x64=bdc69c09cbdd6cf8b1f333d372a1f58247b3a33146406333e30c0f26e8f51377

# fzf: the upstream release archives (the binary alone).
FZF_VERSION=0.72.0
FZF_URL_BASE=https://github.com/junegunn/fzf/releases/download/v0.72.0
FZF_ASSET_macos_arm64=fzf-0.72.0-darwin_arm64.tar.gz
FZF_SHA256_macos_arm64=4cbf87e8e8a342614c1e3e74670ceb18c2af998c4d4d0c379cfee9b520774e90
FZF_ASSET_linux_arm64=fzf-0.72.0-linux_arm64.tar.gz
FZF_SHA256_linux_arm64=a0a5b50730f568c5f08b8dbba1e6e598db253e1856d371290086786b889b996b
FZF_ASSET_linux_x64=fzf-0.72.0-linux_amd64.tar.gz
FZF_SHA256_linux_x64=0e58e4bd0b3c5d68c56b54c460a6863d0de79633ed18d388575a960ab447b006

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
# version (components.toml); the check of the notices fails when Alpine's compiler is another.
GCC_RUNTIME_VERSION=15.2.0

# The bash that the smoke checklist runs in on macOS (test-bash.sh). Not shipped.
TEST_BASH_VERSION=5.2.37
TEST_BASH_URL='https://ftp.gnu.org/gnu/bash/bash-5.2.37.tar.gz https://mirrors.kernel.org/gnu/bash/bash-5.2.37.tar.gz https://ftpmirror.gnu.org/gnu/bash/bash-5.2.37.tar.gz'
TEST_BASH_SHA256=9599b22ecd1d5787ad7d3b7bf0c59f312b3396d1e281175dd1f8a4014da621ff
