# Maintainer notes

How himitsu-bako 2.0.0 is put together, what was traded for what, and how to check a change.

## Layout and boundaries

- `src/HimitsuBako/Core/*` is pure: argument interpretation, name rules, payload encoding, store location,
  tool selection, record ordering and duplicates, the clear decision and the cleaner's wire format, quoting and
  messages. Secrets are typed (`Secret`, `Payload`) and have no `Show` instance.
- `src/HimitsuBako/Shell/*` does the effects, each in one place: `Files` is the only module that opens files for
  writing (R1); `Process.spawn` is the only process start, without a shell (R2); `Process.endChildren` and
  `Signals.dieBy` are the only places that send signals, always to one process id (R3); `Platform` is the only
  platform-conditional module. `test/e2/check.py` checks these rules mechanically (`nix flake check` runs it),
  with a planted violation per rule under `test/e2/plants`.
- `Signals` owns the command's lifetime: one state under one lock decides that the command ends, either by the
  first caught SIGINT, SIGTERM or SIGHUP (close the spawner, stop every child, remove temporary files, end by
  that signal, print nothing more) or by the command's own end. After its own end the command waits 5 ms for a
  signal delivered just then (GHC runs a caught signal's handler in a thread of its own, a moment later), then
  exits at once: during the runtime's own shutdown no handler would run.
- `App` wires the commands; the hidden cleaner entry is `himitsu-bako --internal-clipboard-cleaner`, recognised
  before argument interpretation (an undefined flag for the public grammar).

## Trade-offs

- **age as executables (plan 5.1).** Encryption, decryption and identity creation run the official `age` and
  `age-keygen` (1.3.x). Only the identity's first key line reaches `age`, on its standard input, never a file
  or an argument; a line that is not an X25519 key is refused before `age` sees it, because `age -d -i -` would
  start an `age-plugin-*` from PATH for a plugin line. Every new ciphertext is decrypted again before it is
  committed. The price is speed: listing decrypts each record with its own `age` process (at most eight at a
  time), about 0.1 s for 100 records.
- **The cleaner (plan 5.3).** The cleaner is the running executable (the path the system reports, never argv[0]
  or PATH), in a session of its own, stdin a pipe, stdout and stderr the null device. The parent writes
  `HBC1 <delay ms> <length>\n` and the secret, closes the pipe, and only then removes the cleaner from its set of
  children (detaches it); the "will be cleared" notice comes after that. Before detachment a signal's cleanup or
  a failed write ends the cleaner, so no cleaner is ever left with part of a secret; after it, neither the
  command's end nor a signal reaches it. The cleaner reads to end of file, waits the delay in full (in chunks of
  at most an hour), reads the clipboard once and writes empty content only if the read exited 0 and returned
  exactly the non-empty secret. Given an empty secret it ends at once.
- **The cleaner's bounds (CL4).** After the deadline the reader may run 4.5 s and reader and writer together 6 s;
  a tool past either bound gets SIGTERM, 1 s, SIGKILL and 1 s to be reaped, and that stop cannot be interrupted.
  Worst case 8 s after the deadline (measured about 7.1 s on Linux, 7.4 s on macOS), inside the 10 s ceiling.
  A tool that has not finished within its bound counts as failed and nothing is cleared: on a machine slowed
  down for longer than that, the clipboard keeps the secret. (3 s per tool proved too short under load.)
- **wl-copy's buffer (D15).** `wl-copy` keeps the copied text in a buffer file while it owns the selection; for a
  non-empty secret it is started with `TMPDIR` set to `XDG_RUNTIME_DIR` when that is an absolute directory the
  user owns and can write. The clear is written without that change.

## Concurrency

Two updates of one record (two saves of a name, a save and a rename) are not locked: each commit is an atomic
rename of a complete, verified file, so the later one wins and the file is never damaged. Two first saves end
with one `identity.txt` (created by an exclusive temporary file and a hard link, never replaced) that decrypts
both secrets. A save removes an older record of the same name only after decrypting it again and finding the
same name. Two new records could collide only if both picked the same random 8-character name. A 1.1.0 binary
run at the same moment can still truncate `identity.txt` (its create-or-truncate).

## Known limitations

- A SIGINT in the first few milliseconds, while GHC's runtime is still starting and before any code of the
  program runs, ends the command with status 252 and `himitsu-bako: interrupted` (row D18, accepted by the
  Operator). It cannot be closed in Haskell: the runtime's own handler runs before any Haskell code. The runtime
  switch that would remove that handler (`-with-rtsopts=--install-signal-handlers=no`, commit 299cc61) made every
  run on macOS abort at the first `installHandler` with `ACQUIRE_LOCK failed (rts/posix/Signals.c:376): 22` (the
  runtime then never initialises its signal mutex; glibc's zeroed mutex happens to work), and was reverted in
  1b6f56b. A C entry point that blocks SIGINT until the handler is installed would close it.
- A SIGINT or SIGHUP ignored when the command starts still ends it, and the tools it starts get the default
  disposition (row D17); 1.1.0 kept the ignore and passed it on.
- With descriptor 0, 1 or 2 closed at start, the runtime may reuse the number for its own files.
- A signal that lands while a line is being written may leave that line, which was decided before the signal.
- After SIGKILL, `.hb-new-*` or `.hb-identity-*` files may remain in the store; they are never listed or used
  and may be deleted.
- The installed package's `wl-copy` (nixpkgs) runs `cat` and `xdg-mime` from the session's PATH, as for 1.1.0.
- A headless sway was seen to name its socket `wayland-1` (with no `wayland-0`); the X11 rule of D3 checks only
  `wayland-0`, so in such a session with `WAYLAND_DISPLAY` unset and `DISPLAY` set the X11 tool is used.

## Checks

- `nix flake check`: the unit tests (built with the package), the structural check of the sources with its
  plants and a check that the mutant patches are current, and the black-box suite (the test harness against the
  port, environments built from nothing, substitutes for the clipboard tools).
- `nix develop -c cabal --offline build all` and `nix develop -c cabal --offline test all`.
- The test harness (`test/harness/main.py`) runs scenarios against one binary (`--port`, `--baseline`) or
  compares both (`--compare`, with the allowed differences as data in `test/harness/allowances.json`); every run
  starts from an environment built from nothing and refuses to start a binary that could reach a real store or
  clipboard. `redcontrols.py` builds the mutants of `test/mutants` (`legacyPackages.<system>.hbtest.mutants`)
  and requires each listed scenario to fail on them. `ledger.py` writes the difference ledger from a comparison
  report.
- On Linux, `legacyPackages.<system>.hbtest.classI.*` run inside the Nix build sandbox: system-call traces of the
  store writes and of every reveal (E5 to E7), and the real-tool checks under a throwaway Xvfb (`xclip`) and a
  headless sway (`wl-clipboard`).

## The comparison with 1.1.0

`legacyPackages.<system>.hbtest.compare` builds 1.1.0 from commit `46ffcb663fe17e85b259850c56b34d0529a7c406`
(fetched from GitHub by commit and hash, with its Go modules by hash) and runs the comparison inside the build
sandbox. It needs network access to GitHub and the Go module proxy and a nixpkgs whose Go toolchain still builds
1.1.0. It executes the 1.1.0 binary, which writes synthetic secrets to its temporary directory in plain text (the
reason 2.0.0 exists); on macOS that build is not sandboxed. A plain `nix flake check` neither fetches 1.1.0 nor
builds the comparison. To remove it, delete `nix/baseline.nix` and `nix/compare.nix`, the `baseline` and `compare`
attributes of `legacyPackages.hbtest` in `flake.nix`, and in `nix/class-i.nix` what takes `baseline`
(`harness-baseline`, `q1-x11-baseline` and the baseline controls of `traces`); `flake.lock`, the package and
`nix flake check` do not depend on them.
