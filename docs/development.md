# Development notes

## Layout

The program is a functional core with a thin I/O shell.

Pure modules (no I/O; tested directly in `test/unit`):

| Module | Decides |
| --- | --- |
| `Cli` | Go-`flag`-compatible argument grammar (one or two dashes, `-flag=value`, explicit booleans, base-0 integers with underscores, `--`), help/version precedence, positional checks, the timeout bound. |
| `Name`, `Payload` | New names versus names decoded from existing records; the `name LF value` record format. |
| `Identity` | The first non-comment line of `identity.txt`, X25519 only. |
| `Location` | The store directory from an environment snapshot (Go `os.UserConfigDir` rules, `filepath.Clean` and `filepath.Join`; on Windows a bare drive such as `C:` stays relative to that drive's current directory, as Go 1.26 defines it), and how a managed directory path names its entry. |
| `GoText` | Go's `%q` quoting, `TrimSpace` and `Clean`, so messages and paths match the Go release. |
| `Backend` | Clipboard tool selection by availability and session (Wayland only through a socket a new client can connect to by name: `WAYLAND_DISPLAY` or the default `wayland-0`; a session reachable only through an inherited `WAYLAND_SOCKET` descriptor is excluded, an Operator decision in the migration run); the reader that matches the writer. |
| `Selection` | fzf rows (`index TAB label`; labels show tab and CR as `\t` and `\r` and double every backslash, so distinct names never share a label) and resolution of the picked row to an offered record. |
| `Plan` | Which record a save overwrites, rename collisions, whether a change would alter another entry through a symbolic link, and the on-disk spelling of an existing entry (listed exactly, or identified by matching device and inode; otherwise, and whenever an entry, its parent or a link target cannot be observed or a link chain is too long, the change is refused). |
| `AgeFailure` | Which `age --decrypt` diagnostics describe the record itself (skip) versus anything else (stop). |
| `CleanerPolicy`, `CleanerProtocol` | When to schedule a clear, when to clear, and the pipe framing for the cleaner. |
| `Isolation` | Whether a child may be started with only its standard streams inherited. |
| `ToolPath` | Where a tool is looked for, in Go `exec.LookPath` order, and which candidates are relative. |
| `Messages` | Typed failures and their text. |

I/O modules: `Process` (running tools), `Age` (the age executables), `Clipboard`, `Picker`, `Store` (discovery, scans, identity custody, publication, lock), `Cleaner` (parent handoff and the detached worker), `Ordered` (bounded concurrent scans consumed in order), `Platform.Posix` / `Platform.Windows` (file-system and process primitives), and `App` (wiring).

## Decisions and trade-offs

**age.** The program runs the official `age` and `age-keygen` executables rather than implementing age. The identity line is sent on standard input (`age --decrypt -i -`), payloads on standard input or output; neither appears in arguments, the environment or messages. This keeps an independently maintained implementation of the format, at the cost of a runtime dependency and one process per record when names are listed. Before each decryption the program reads the file itself (refusing non-regular files without blocking, and anything not in the binary age format), and after `age` finishes it checks that the path still names the same file object, so the checked bytes and the plaintext belong together. Every record written is decrypted again and compared before it is moved into place.

`age` reports every failure with exit status 1. `AgeFailure` treats only messages known to come from the record's own content (wrong key, corruption, truncation, passphrase-encrypted records) as "skip this record"; any other message, status or signal stops the operation. The list was established with age 1.3.1; with another version an unknown message fails safe (the operation stops).

**Listing names.** Each record must be decrypted to learn its name. Scans keep up to four `age` processes running and consume results strictly in file order (`Ordered`), so decisions, warnings and errors are those of a sequential scan; outstanding runs are cancelled and reaped on a match, an error or cancellation. Measured on one Linux host (Intel Core Ultra 7 265K, warm, median): 100 records, exact reveal of the last one 97 ms (sequential 296 ms, Go 1.1.0 37 ms); picker 117 ms (310 ms, Go 55 ms). These numbers describe that host only.

**Child processes.** On POSIX systems children are started with `posix_spawn` (process `close_fds = False`), because the library's alternative closes every descriptor below the soft `RLIMIT_NOFILE` in each child and misses descriptors above a lowered limit. On one Linux host with a soft limit of 524288 that loop cost about 47 ms per child (a 100-record scan took 4.7 s, 100 `age` runs), and a single-record exact reveal (three children) took about 151 ms instead of 23 ms with a limit of 1024. Before every spawn `Platform.Posix.isolateDescriptors` makes every descriptor above 2 close-on-exec: on Linux with `close_range(3, ~0U, CLOSE_RANGE_CLOEXEC)`; otherwise by listing `/proc/self/fd` (Linux) or `/dev/fd` (macOS) and marking each one. If neither works the tool is not started. Descriptors created for children are close-on-exec from creation (or marked while holding the process library's spawn lock). Preconditions: the Linux build links the C library's `close_range` symbol (glibc provides it from 2.34; the Nix package carries its own glibc); at runtime the kernel must support `CLOSE_RANGE_CLOEXEC` (Linux 5.11) or `/proc` must be mounted. Wayland tools that connect by name run without `WAYLAND_SOCKET` in their environment, since libwayland would prefer that descriptor and the child does not have it. Wayland behaviour was tested only with substitute tools, not with a real compositor. Tools are looked up as Go's `exec.LookPath` does (`ToolPath` plans the candidates, `Process.findProgram` checks them): the first executable candidate decides, and one reached through a relative or empty `PATH` entry, or the implicit current directory on Windows, makes the tool count as missing, so it never starts or receives input. The PowerShell reader (`Backend.powerShellReadScript`) writes the clipboard text's UTF-8 bytes to standard output itself instead of letting PowerShell format the result, which appended a line ending (approved difference from Go 1.1.0); errors stop it with a failure status. Writers get `/dev/null` as output so a forked clipboard owner (`wl-copy`, `xclip`) holds nothing of the caller's. A tool that exits successfully without consuming all of its input is a failure.

**Arguments.** The executable is linked with `-rtsopts=ignoreAll`: the Haskell runtime takes no options from the command line or `GHCRTS`, so arguments such as `+RTS` or `--RTS` reach the program as they reach the Go release (its own `-N1` setting is built in).

**The store.** Mutations (save, rename, delete, identity creation, recipient refresh) take an exclusive lock on the effective `secrets` directory (`flock` on the directory; a lock file on Windows), so roots that reach one directory through links serialize. Prompts happen outside the lock; a picker choice must still be the same ciphertext inside it. New content goes to a private stage file outside the `*.age` pattern and is published with `rename` (replace) or `link` (new name, no clobber); only the stage this process created (by device and inode) is ever removed. Directories must be owner-private (owned ordinary directories are tightened; links are never changed); an existing identity must be a private regular file. A new identity is created only for an empty, directly owned store. The supported boundary for mutations is one logical store and its effective `secrets` directory; layouts that depend on mutable entries of another store are refused where detectable and otherwise unsupported. External edits during an operation are outside the protocol.

**The cleaner.** A reveal with a nonempty value and a positive timeout starts the program itself in a new session (`--internal-clipboard-cleaner`). The parent writes one frame (backend, timeout, value) to the worker's pipe; the frame travels in pieces of at most 64 KiB, each of which must be accepted within the handoff timeout, so a stalled worker is detected promptly while a large value is limited by neither a size cap nor its total transfer time; the worker keeps only bytes it has actually received and never reserves a declared length; the worker answers READY once it has the complete frame; the parent then writes COMMIT and closes the pipe, with asynchronous exceptions blocked, and the worker answers ARMED after COMMIT followed by end of input. Before the commit the parent owns the worker and stops and reaps it on any failure; the worker never acts without a commit. After it the worker is independent. At the deadline it reads the clipboard with the reader that matches the writer and clears only an exact match.

## Tests

```bash
nix develop                     # GHC 9.10.3, cabal, age, fzf, clipboard tools, bwrap, python3
cabal build all
cabal test unit                 # pure core, portable
cabal test effects              # I/O shell on Linux (uses /proc and age; runs real subprocesses)
```

The command-line suite runs the program (and optionally the Go 1.1.0 release for comparison) inside a bubblewrap sandbox with no network, private `/tmp` and `/run`, and substitute clipboard and picker tools, so it cannot touch your clipboard or store (Linux only):

```bash
go_bin=$(nix build --no-link --print-out-paths \
  "github:shichirouji21/himitsu-bako/46ffcb663fe17e85b259850c56b34d0529a7c406")/bin/.himitsu-bako-wrapped
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --go "$go_bin"
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --go "$go_bin" --slow   # adds the 30 s lock-wait case
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --no-proc -k "standard streams"
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --close-range-shim -k "standard streams"
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --close-range-shim --no-proc -k "standard streams"
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --go "$go_bin" --measure 1,30,100,300
```

Each applicable scenario run ends in exactly one `PASS`, `FAIL` or `SKIP` line: a run passes only if it executed at least one assertion, a required fixture that is missing is a failure, and `SKIP` (with its reason) is reserved for an applicable run that could not take place, such as an interop scenario when only one implementation was given. `N/A` lines name runs that do not apply in the mode at hand, with the reason (Haskell-only mechanisms under Go, `--slow`-only cases, the packaged scenario outside `--packaged` and the others inside it, Go runs that only record a difference). `DIFF` lines record intended differences from the Go release (or Go behaviour that this version corrects); they are annotations reviewed separately, not outcomes. The Go comparator is the unwrapped binary of the reviewed baseline; it is not part of the package.

`--measure` prints a row only from runs that exited 0 and left exactly the expected value on the clipboard (warm-up, every sample and the instrumented run); its process counts are the `age` and `age-keygen` starts recorded by wrappers during one such validated run, and a built-in control first checks that a failure injected into the instrumented run is rejected.

With a real PowerShell (`pwsh`; not part of the development shell), the reader script and the inherited Go expression can be run against a synthetic `Get-Clipboard`; the scenario is N/A without `--pwsh`. It runs PowerShell on Linux only, not Windows PowerShell, the Windows clipboard or WSL:

```bash
pwsh=$(nix build --no-link --print-out-paths --inputs-from . nixpkgs#powershell)/bin/pwsh
tests/cli/run-isolated.sh --haskell "$(cabal list-bin himitsu-bako)" --go "$go_bin" --pwsh "$pwsh" -k "real PowerShell"
```

The packaged wrapper can be exercised over substitute tools with the same construction as the real package:

```bash
pkg=$(nix build --no-link --print-out-paths --impure --expr 'import ./tests/package/controlled.nix {}')
tests/cli/run-isolated.sh --packaged "$pkg/bin/himitsu-bako"
```

On Windows every read of an existing path, and every type or identity query that follows links, first classifies the path with `cbits/windows-resolve.c`: each component is opened for attributes only and without following redirects, symbolic links and junctions are followed by reading their targets, and only drive-letter and ordinary UNC paths are resolved (device namespaces and the pipe and mailslot shares never are), so nothing is opened for data, or connected to like a named pipe, before it is known to be a file. Its call order is tested on Linux against a mock Win32 layer, and `windows.c`'s callers are checked for order at the source level:

```bash
cc -DHB_WIN_MOCK -I cbits -I tests/windows cbits/windows-resolve.c tests/windows/resolve-test.c -o resolve-test && ./resolve-test
python3 tests/windows/call-order-check.py cbits/windows.c
```

## Verification status

Tested on Linux x86_64 only. The Windows (`Platform.Windows`, `cbits/windows.c`) and macOS (`cbits/darwin.c`, the `/dev/fd` fallback) code has been reviewed, the Windows C file compiles with mingw-w64, and both platform branches type-check when their CPP branch is forced on Linux; none of it has run on Windows or macOS.
