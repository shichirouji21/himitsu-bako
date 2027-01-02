# Maintainer notes

How himitsu-bako is put together, what was traded for what, and how to check a change.

## Layout and boundaries

- `src/HimitsuBako/Core/*` is pure: argument interpretation, name rules, payload encoding, store location,
  tool selection, record ordering and duplicates, the clear decision and the cleaner's wire format, quoting and
  messages. Secrets are typed (`Secret`, `Payload`) and have no `Show` instance.
- `docs/contract.md` states the contract: what 2.0.0 keeps from 1.1.0, where it differs, and the rules and
  invariants the code and tests cite by label (C2, D15, CL4, R1, ...). `test/contract/check.py` fails on a
  label cited and not defined there.
- `src/HimitsuBako/Shell/*` does the effects, each in one place: `Files` is the only module that creates, writes,
  renames or removes files (R1; the one other write-open is the null device `Process.spawn` gives the cleaner as
  its stdout and stderr); `Process.spawn` is the only process start, without a shell (R2); `Process.endChildren` and
  `Signals.dieBy` are the only places that send signals, always to one process id (R3); `Platform` is the only
  module that asks at run time which system it is on. `test/e2/check.py` checks these rules mechanically
  (`nix flake check` runs it), with a planted violation per rule under `test/e2/plants`.
- Two forms of one module. `HimitsuBako.Shell.Store` decides where a command gets the store's identity. The one
  condition in the Cabal file takes it from `platform/linux`, which has 2.0.3's behaviour, or from `platform/macos`,
  which has the protected identity. Both have the same interface, and no source file has a preprocessor condition.
- Foreign code. The product has one foreign declaration on both systems, the C library's `signal` in `Signals`
  (below), used in `finish` only. macOS has three more, all in `HimitsuBako.Shell.Enclave`, for the functions of
  `cbits/enclave.m` (R5). The structural check admits exactly these declarations, and of the native file exactly the
  words, strings, headers and frameworks that `test/e2/product-profile.json` lists. It refuses any other foreign
  declaration, `Foreign` import, C source or entry point, and a second condition in the Cabal file.
- `Signals` owns the command's lifetime: one state under one lock decides that the command ends, either by the
  first caught SIGINT, SIGTERM or SIGHUP (close the spawner, stop every child, remove temporary files, end by
  that signal, print nothing more) or by the command's own end.
- The command's own end. After its cleanup and its final text, `finish` sets the kernel's disposition of SIGINT,
  SIGTERM and SIGHUP to the default with the C library's `signal`, waits 5 ms, and exits at once (during the
  runtime's own shutdown no handler would run). A signal that arrives after the reset is the kernel's: it ends
  the process by that signal. One that arrived just before was caught by the runtime, which hands it to the
  program's handler in a thread of its own a moment later; the wait gives that thread the time to end the
  command by the signal. The unix library's `installHandler` cannot do the reset: setting `Default` it also
  empties the runtime's dispatch entry, so a signal caught but not yet handed over would be dropped (measured:
  signals lost up to 5 ms before the exit; the mutant `c2-default-before-final-wait` keeps that build red).
  What remains: a signal caught but not handed to its handler within the 5 ms, and the kernel's own exit
  instant, where even SIGKILL finds the process already exiting. During the wait a later, different signal can
  end the process before the first one's handler does; the command still ends by a signal it was sent, with no
  output.
- The runtime's options. The executable is linked with `-with-rtsopts=-I0`: no garbage collection while the program
  waits. By default GHC's runtime collects once after 0.3 s without work, and on macOS a signal that comes after
  that can be without effect. It is not lost: a second signal, or stopping and continuing the program, releases it.
  Signals without effect on hosted Intel runners (macOS 15.8.3, GHC 9.10.3, the program idle for 0.25 s or more): 98
  of 89,234 with the default, 27 of 28,836 in 2.0.1, none of 67,868 with `-I0`, none of 26,740 with the collection
  put off by a very long delay, none of 35,256 in 1.1.0. Idle for less than 0.25 s: none of 29,850. On macOS ARM64
  it was seen once, in 1,808 signals during a handoff; on Linux never. A C program with the same sleeping threads
  did not show it in 119,222 signals on macOS. What the collection leaves behind in the runtime is not known, so
  this avoids the fault and does not explain it. Should it come back, a second signal still ends the command. The
  price is that the memory of a waiting command is not tidied: in the cleaner, copies of the secret stay in memory
  until its delay ends (they are never wiped in any case). The scenario `c2-no-collection-while-waiting` finds the
  option in the built program, as the string that its start code refers to, and fails without it. It cannot show that the option still prevents the fault with
  another GHC. `test/harness/idle.py` measures that, by hand, when the pinned GHC changes. While Intel Macs were
  supported it was run there, for half an hour or more: with one case in 1,000 signals, 20,000 signals without a case
  meant something. No platform is left on which "none" means as much. On Apple silicon the fault is too rare for that:
  a case would show that it is back, and none shows little. The measurement runs under the suite's own protection
  (class S): every clipboard tool it can reach is a substitute.
- How the black-box suite treats the loss of a signal at the command's own end. In every reading, a caught signal lost
  there looks like one that a program dropped: the status, the output, the children and the kernel's record are the
  same. Only the rate differs. The exit sweeps (`lt-exit-sweep-*`) send each signal while the command is stopped, and
  only once its own end is all that remains: the final text is out and no child is left. Most calls are steered to the
  moment of the reset. Of the signals that were still caught there, a sweep may lose one in ten; it fails above that,
  and when it met fewer than 25 of them. Measured on hosted runners without load, on the three platforms and on macOS on Intel: the program
  lost none of 1,692, the mutant `c2-default-before-final-wait` 1,325 of 1,798 (74 %). The mutant's single sweeps vary
  more than chance explains, from 50 % to 98 %. With 24 busy processes on 4 processors the program lost 1 of 1,231 at
  its own end, and 17 of 735 (2.3 %) when signals went to the running command in whatever state. Every such loss is
  printed; the random series counts them too. A signal lost in any other state fails the case. The mutant is a
  dependable control only on a machine without load, because its rate falls under load.
- `App` wires the commands; the hidden cleaner entry is `himitsu-bako --internal-clipboard-cleaner`, recognised
  before argument interpretation (an undefined flag for the public grammar).

## Trade-offs

- **age as executables (A1-A9).** Encryption, decryption and identity creation run the official `age` and
  `age-keygen` (tested with 1.3.1, the version in the pinned nixpkgs that the package uses; no other version is claimed). Only the identity's first key line reaches `age`, on its standard input, never a file
  or an argument; a line that is not an X25519 key is refused before `age` sees it, because `age -d -i -` would
  start an `age-plugin-*` from PATH for a plugin line. Every new ciphertext is decrypted again before it is
  committed. The price is speed: listing decrypts each record with its own `age` process (at most eight at a
  time), about 0.1 s for 100 records.
- **The cleaner (CL1-CL8).** The cleaner is the running executable (the path the system reports, never argv[0]
  or PATH), in a session of its own, stdin a pipe, stdout and stderr the null device. The parent writes
  `HBC1 <delay ms> <length>\n` and the secret, closes the pipe, and only then removes the cleaner from its set of
  children (detaches it); the "will be cleared" notice comes after that. Before detachment a signal's cleanup or
  a failed write ends the cleaner, so no cleaner is ever left with part of a secret; after it, neither the
  command's end nor a signal reaches it. The cleaner reads to end of file, waits the delay in full (in chunks of
  at most an hour), reads the clipboard once and writes empty content only if the read exited 0 and returned
  exactly the non-empty secret. Given an empty secret it ends at once.
- **The cleaner's bounds (CL4).** After the deadline the reader may run 4.5 s and reader and writer together 6 s;
  a tool past either bound gets SIGTERM, 1 s, SIGKILL and 1 s to be reaped, and that stop cannot be interrupted;
  each tool is stopped at most once, and a stopped reader leaves no writer. Worst case 8 s after the deadline
  (a writer that starts just before 4.5 s and hangs is stopped at 6 s and gone by 8 s), inside the 10 s ceiling;
  measured: about 7.1 s on Linux, 7.4 s on macOS.
  A tool that has not finished within its bound counts as failed and nothing is cleared: on a machine slowed
  down for longer than that, the clipboard keeps the secret. (3 s per tool proved too short under load.)
- **wl-copy's buffer (D15).** `wl-copy` keeps the copied text in a buffer file while it owns the selection; for a
  non-empty secret it is started with `TMPDIR` set to `XDG_RUNTIME_DIR` when that is an absolute directory the
  user owns and can write. The clear is written without that change. When the override applies, the
  environment is rebuilt from its variables, so an entry without `=` (which no variable lookup sees) does not
  reach that `wl-copy`.

- **The protected identity (W4–W6, P2).** macOS's Secure Enclave has no key of the kind `age` uses, so it cannot hold
  the identity itself. The identity stays an ordinary X25519 one and is encrypted to an Enclave key with user
  presence. The records, the `age` calls and the other platform do not change, and a backup works everywhere. The
  price is that the identity is in the program's memory while a command runs. The next section has the details.

## The protected identity on macOS

- Why it is not in the Keychain. The data-protection Keychain and permanent Enclave keys need an entitlement, and so a
  signing identity of Apple's: on macOS 26.5.1 they refuse an ad-hoc signed program with -34018, and a program that
  claims the entitlement is killed. An item of the older Keychain opens without a question, or asks in a dialog whose
  "Always Allow" ends the protection for that build. An Enclave key that is not permanent needs none of this. It lives
  in `identity.enclave`, in a form that only this Enclave can use, and no upgrade of the program touches it.
- The native file uses an undocumented name. `SecKeyCopyAttributes` gives the bytes of such a key under `toid`, and
  the key is made from them again the same way. CryptoKit's documented `dataRepresentation` has the same bytes: a key
  and a text that the native file had encrypted were opened once through CryptoKit's public interface alone. CryptoKit
  was not used for the program because its ready-made public-key encryption begins with macOS 14, and the archives are
  built for macOS 12.
- Encryption: `kSecKeyAlgorithmECIESEncryptionCofactorVariableIVX963SHA256AESGCM` to a P-256 key with
  `kSecAccessControlPrivateKeyUsage`, `kSecAccessControlUserPresence` and
  `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`.
- The file: the line `himitsu-bako protected identity 1`, the lengths of two parts in two bytes each, the higher byte
  first, then the Enclave's key and the encrypted key line. A change of the format takes another number in that line;
  the program then says that the file is another version's.
- Errors are told apart by their domain first. `com.apple.LocalAuthentication`: -2 is cancelled, -1004 is no question
  possible, anything else is not authorized. `CryptoTokenKit`: -3, -6 and -8 say that this Enclave cannot use the key.
  `NSOSStatusErrorDomain` -50 after an answered question: the content does not decrypt. The program draws no
  conclusion from any other error and gives no advice, because moving a good file aside would be the wrong one.
- Durable files. On macOS `fsync` does not ask the disk to write its cache, so the protected file, the backup and
  their directories are flushed with `F_FULLFSYNC`. On a file system that does not have it a backup is flushed with
  `fsync`, and a protected identity is not created.
- The environment (D22). CoreFoundation sets `__CF_USER_TEXT_ENCODING` before `main`, and a process started by the
  program would inherit it. A constructor in the native file removes it when it was not given. The harness checks this
  on every child.
- The overlay builds with its user's nixpkgs. Besides the pinned one (SDK 14.4), three revisions were tried on ARM64,
  and the native part built and passed its unattended checks with each: nixos-unstable `0a961f2b`,
  nixpkgs-25.11-darwin `0921fdb3` and nixpkgs-26.05-darwin `2709090f`.

How it is tested. No test can answer macOS, so there are three kinds of evidence, and one never stands for another:

- `nix flake check` runs the check `protected`: the macOS form of the program with `test/substitute/Enclave.hs` in
  place of the native part (E15). The stand-in answers as the scenario says, stops at a chosen step and counts the
  questions. It runs on Linux too. It protects nothing; the harness, the release checks and the archive's checks
  refuse a program that has its marker. `legacyPackages.<system>.hbtest.protectedRed` runs the scenarios that have to
  fail on deliberately wrong builds of this form.
- `test/native` tries the native file on a real Mac without a question (E16). The release workflow does this on its
  macOS machine.
- A person at a Mac (E17). When the native file, the sequence of W4 or the linking changes, or a new macOS comes out,
  run the section "The protected identity (macOS)" of [the smoke checklist](smoke-checklist.md).

When you start a build by hand, give it an empty environment with `HOME` and `SECRET_STORE_DIR` in a new directory.
The program takes a word that it does not know for the name of a secret: with your own environment it then opens your
own store to look for it.

## Concurrency

Two updates of one record (two saves of a name, a save and a rename) are not locked: each commit is an atomic rename
of a complete, verified file, so the later one wins and the file is never damaged. Two first saves end with one
`identity.txt` (created by an exclusive temporary file and a hard link, never replaced) that decrypts both secrets. On
macOS the same holds for `identity.enclave`; the loser of two first saves is asked a second time, because the identity
it uses then is the other one. A save removes an older record of the same name only after decrypting it again and
finding the same name. Two new records could collide only if both picked the same random 8-character name. A 1.1.0
binary run at the same moment can still truncate `identity.txt` (its create-or-truncate).

## Known limitations

- A SIGINT in the first few milliseconds, while GHC's runtime is still starting and before any code of the
  program runs, ends the command with status 252 and `himitsu-bako: interrupted` (D18 in docs/contract.md). It cannot be closed in Haskell: the runtime's own handler runs before any Haskell code. The runtime
  switch that would remove that handler (`-with-rtsopts=--install-signal-handlers=no`, commit 299cc61) made every
  run on macOS abort at the first `installHandler` with `ACQUIRE_LOCK failed (rts/posix/Signals.c:376): 22` (the
  runtime then never initialises its signal mutex; glibc's zeroed mutex happens to work), and was reverted in
  1b6f56b. A C entry point that blocks SIGINT until the handler is installed would close it.
  The runtime takes a moment to end after such a SIGINT: 10 to 50 ms on hosted macOS runners, 0.1 to 13 ms on
  Linux (54 cases). A SIGTERM or SIGHUP in that time ends the command by that signal, with the line written whole,
  in part or not at all.
- A SIGINT or SIGHUP ignored when the command starts still ends it, and the tools it starts get the default
  disposition (D17 in docs/contract.md); 1.1.0 kept the ignore and passed it on.
- While a child is being started, the program handles no signal. The process library starts it in a call during
  which no other Haskell thread runs, and the call returns when the child's program has begun. A signal waits until
  then and is carried out; none was lost in 220 forced cases. Measured on hosted runners, 400 starts of each program:
  on Linux half a millisecond or less in the median, 1.7 ms at most; on macOS 1 to 6 ms in the median and 94 ms at
  most, and for a program file that runs for the first time up to 1.5 s.
- With descriptor 0, 1 or 2 closed at start, the runtime may reuse the number for its own files.
- A signal that lands while a line is being written may leave that line, which was decided before the signal. In
  particular, a signal caught while the command is already ending and still stopping a child can be followed by
  the one line the command had decided to print (an error, for example); the process still ends by the signal, as
  1.1.0's does when a signal lands just after its text.
- When a second, different signal comes before the first has reached the program's handler, the command can end by
  the second. The kernel can still be holding the first and then hands both over together; or the runtime has taken
  it and not yet run the handler (73 cases on Linux, the two signals 4 ms or less apart). Two signals sent almost at
  once can meet this at any moment. It lasts longest while a save or a rename waits for the disk to confirm a write:
  Linux does not interrupt the program's main thread then, and a signal stays pending until the wait is over. (A
  single signal ends the command at that point.) On a disk slowed to 1.5 s per synchronisation, 42 of 96 saves ended
  by the second signal; in 88 of the 96 the higher-numbered one won. None of them printed anything more or left a
  temporary file or a child. Only a save on Linux was measured; a rename synchronises in the same function. The
  cause is that the program catches the signals: a small program that does the same always ended by the
  higher-numbered signal, and one that left them at their default action always by the first (60 runs each). Letting
  another thread take the signals while the main thread waits could close the long case, but it is untried.
- After SIGKILL, `.hb-new-*` or `.hb-identity-*` files may remain in the store; they are never listed or used and may
  be deleted. On Linux, and after a save of an older version on macOS, `.hb-identity-*` can hold an identity as plain
  text. Where it is a second name of `identity.txt`, `--migrate` refuses until it is gone.
- The installed package's `wl-copy` (nixpkgs) runs `cat` and `xdg-mime` from the session's PATH, as for 1.1.0.
- A headless sway was seen to name its socket `wayland-1` (with no `wayland-0`); the X11 rule of D3 checks only
  `wayland-0`, so in such a session with `WAYLAND_DISPLAY` unset and `DISPLAY` set the X11 tool is used.

## Release archives

The archives of a GitHub release are built by `.github/workflows/release-binaries.yml`;
[the packaging notes](../.github/scripts/release/README.md) say how and why, and [Releasing](releasing.md) is the
procedure. The program in them is the same source built by the official GHC distribution. On Linux it is static
and linked against musl, which has its own words for some system errors. The program prints the system's
description after its own text (D8), so those descriptions differ from the Nix package's. Compared are 24 errors that
reading or writing a file or starting a process is likely to give, from the three libraries' own tables (musl 1.2.5,
glibc 2.42, macOS 26):

| Error | musl (Linux archives) | glibc (Nix package on Linux) | macOS |
| --- | --- | --- | --- |
| `ELOOP` | Symbolic link loop | Too many levels of symbolic links | Too many levels of symbolic links |
| `ENAMETOOLONG` | Filename too long | File name too long | File name too long |
| `EIO` | I/O error | Input/output error | Input/output error |
| `EDQUOT` | Quota exceeded | Disk quota exceeded | Disc quota exceeded |
| `EMFILE` | No file descriptors available | Too many open files | Too many open files |
| `ENOMEM` | Out of memory | Cannot allocate memory | Cannot allocate memory |
| `EXDEV` | Cross-device link | Invalid cross-device link | Cross-device link |
| `EBUSY` | Resource busy | Device or resource busy | Resource busy |
| `ESTALE` | Stale file handle | Stale file handle | Stale NFS file handle |

The same in all three: `ENOENT`, `EACCES`, `EPERM`, `ENOTDIR`, `EISDIR`, `ENOSPC`, `EROFS`, `ENOEXEC`, `ETXTBSY`, `ENFILE`,
`EEXIST`, `ENOTEMPTY`, `EINVAL`, `EPIPE`, `EAGAIN`; the two that the contract fixes byte for byte (C3) are among them.
One scenario of the black-box suite names one that differs, `w3-recipient-link-loop`; it expects exactly the
text of the C library it is told about (`test/harness/main.py --libc`), and only the check of the Linux archives says musl.

## Checks

- `nix flake check`: the unit tests (built with the package), the structural check of the sources with its
  plants and a check that the mutant patches are current, and the black-box suite twice (the test harness against the
  port and against the build with the stand-in, environments built from nothing, substitutes for the clipboard tools).
- `nix develop -c cabal --offline build all` and `nix develop -c cabal --offline test all`.
- The test harness (`test/harness/main.py`) runs scenarios against one binary (`--port`, `--baseline`) or
  compares both (`--compare`, with the allowed differences as data in `test/harness/allowances.json`), or runs the
  scenarios of the protected identity against the build with the stand-in (`--substitute`); every run
  starts from an environment built from nothing and refuses to start a binary that could reach a real store or
  clipboard. `redcontrols.py` builds the mutants of `test/mutants` (`legacyPackages.<system>.hbtest.mutants`)
  and requires each listed scenario to fail on them. `ledger.py` writes the difference ledger from a comparison
  report. The harness's substitute of `age` becomes the real `age` by exec, so the process the program started, and
  ends by its id, is the tool itself.
- On Linux, `legacyPackages.<system>.hbtest.classI.*` run inside the Nix build sandbox: system-call traces of the
  store writes and of every reveal (E5 to E7), and the real-tool checks under a throwaway Xvfb (`xclip`) and a
  headless sway (`wl-clipboard`).

## The comparison with 1.1.0

`legacyPackages.<system>.hbtest.compare` builds 1.1.0 from commit `46ffcb663fe17e85b259850c56b34d0529a7c406` (fetched
from GitHub by commit and hash, with its Go modules by hash) and runs the comparison inside the build sandbox. Run it
on Linux: on macOS a first save differs on purpose (D19), and the allowed differences do not cover that. It needs
network access to GitHub and the Go module proxy and a nixpkgs whose Go toolchain still builds 1.1.0. It executes the
1.1.0 binary, which writes synthetic secrets to its temporary directory in plain text (the reason 2.0.0 exists); on
macOS that build is not sandboxed. A plain `nix flake check` neither fetches 1.1.0 nor builds the comparison. To
remove it, delete `nix/baseline.nix` and `nix/compare.nix`, the `baseline` and `compare` attributes of
`legacyPackages.hbtest` in `flake.nix`, and in `nix/class-i.nix` what takes `baseline` (`harness-baseline`,
`x11-only-baseline` and the baseline controls of `traces`); `flake.lock`, the package and `nix flake check` do not
depend on them.
