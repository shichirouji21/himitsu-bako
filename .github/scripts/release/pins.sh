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

# Licence texts for what the fzf binary links in: fzf itself, its language
# runtime and standard library (toolchain 1.23.12, per the binary's build
# information), and its modules. age's archive ships its own complete
# LICENSE (age and its runtime), which is copied as it is.
# Each line: file name | SHA-256 | URL [| b64 when the server returns base64].
FZF_NOTICES='
fzf.LICENSE|a296f423c0d30ce3581435e78e7e36c5fe73984a882d8720c72e713b4593588b|https://raw.githubusercontent.com/junegunn/fzf/v0.72.0/LICENSE
runtime-1.23.12.LICENSE|2d36597f7117c38b006835ae7f537487207d8ec407aa9d9980794b2030cbc067|https://go.googlesource.com/go/+/refs/tags/go1.23.12/LICENSE?format=TEXT|b64
x-sys-v0.35.0.LICENSE|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/sys/+/refs/tags/v0.35.0/LICENSE?format=TEXT|b64
x-term-v0.34.0.LICENSE|911f8f5782931320f5b8d1160a76365b83aea6447ee6c04fa6d5591467db9dad|https://go.googlesource.com/term/+/refs/tags/v0.34.0/LICENSE?format=TEXT|b64
fastwalk-v1.0.14.LICENSE|2433a04efb9330946ad8c198790cf595af15ac04c7a5e58f3b951ee3f253dba0|https://raw.githubusercontent.com/charlievieth/fastwalk/v1.0.14/LICENSE
shellwords-2aa3b3277741.LICENSE|dce57e2906b8ebfc7a0978105aac3082ddceb8a1f673bec71b9c8dc5df51c5d7|https://raw.githubusercontent.com/junegunn/go-shellwords/2aa3b3277741/LICENSE
isatty-v0.0.20.LICENSE|08eab1118c80885fa1fa6a6dd7303f65a379fcb3733e063d20d1bbc2c76e6fa1|https://raw.githubusercontent.com/mattn/go-isatty/v0.0.20/LICENSE
uniseg-v0.4.7.LICENSE|a59885f5f0f3b3c07cf9444db5fe399b6f0791eac82055f7b85cc65500551039|https://raw.githubusercontent.com/rivo/uniseg/v0.4.7/LICENSE.txt
'

# GMP 6.3.0 as GHC 9.10.3's macOS distribution links it in (its in-tree
# copy: the GMP 6.3.0 release without its documentation, with GHC's
# gmpsrc.patch, from gmp-tarballs at the commit GHC 9.10.3 records). The
# release and the patch are shipped as the LGPL's corresponding source on
# macOS. On Linux GMP comes from Alpine and is collected with the other
# Alpine sources. Several URLs: the first that gives the checksum is used.
GHC_GMP_SOURCE_URLS='https://gmplib.org/download/gmp/gmp-6.3.0.tar.xz https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz'
GHC_GMP_SOURCE_SHA256=a3c2b80201b89e68616f4ad30bc66aee4927c3ce50e33929ca819d5c43538898
GHC_GMP_PATCH_URLS=https://gitlab.haskell.org/ghc/gmp-tarballs/-/raw/01149ce3471128e9fe0feca607579981f4b64395/gmpsrc.patch
GHC_GMP_PATCH_SHA256=f1af6ed279a5d960424083ef02e12d85b6f0943f89dc744526b4b17e64c94873

# libffi 3.4.6 as GHC 9.10.3's Linux distributions link it into the runtime
# system (libCffi; libffi-tarballs at the commit GHC 9.10.3 records holds the
# upstream 3.4.6 release, whose LICENSE this is).
GHC_LIBFFI_VERSION=3.4.6
GHC_LIBFFI_NOTICES='
LICENSE|67894089811f93fca47a76f85e017da6f8582d4ba0905963c6e0f1ad6df7a195|https://raw.githubusercontent.com/libffi/libffi/v3.4.6/LICENSE https://gitlab.haskell.org/ghc/libffi-tarballs/-/raw/89a9b01c5647c8f0d3899435b99df690f582e9f1/LICENSE
'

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
LIBXAU_VERSION=1.0.12
LIBXAU_URL=https://www.x.org/releases/individual/lib/libXau-1.0.12.tar.xz
LIBXAU_SHA256=74d0e4dfa3d39ad8939e99bda37f5967aba528211076828464d2777d477fc0fb
LIBXT_VERSION=1.3.1
LIBXT_URL=https://www.x.org/releases/individual/lib/libXt-1.3.1.tar.xz
LIBXT_SHA256=e0a774b33324f4d4c05b199ea45050f87206586d81655f8bef4dba434d931288

# The C compiler's runtime library (libgcc), linked into the static Linux
# executables, is under the GPL with the GCC Runtime Library Exception.
GCC_RUNTIME_NOTICES='
COPYING.RUNTIME|9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74|https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-15.2.0/COPYING.RUNTIME
COPYING3|8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903|https://raw.githubusercontent.com/gcc-mirror/gcc/releases/gcc-15.2.0/COPYING3
'
