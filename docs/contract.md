# The contract of himitsu-bako 2.0.0

Version 2.0.0 is a Haskell reimplementation of version 1.1.0, the Go program at commit `46ffcb6`, which the
comparison tests build as the baseline (`nix/baseline.nix`). This document states what 2.0.0 keeps from 1.1.0
(C1–C14), where it differs on purpose (D1–D22), the rules its design follows (A1–A10, W1–W6, P1–P2, CL1–CL8,
R1–R5), the invariants that hold across them (INV-01–INV-08), and the verification items (E1–E17) and safety rules
(SAFE-1–SAFE-11) its tests are organised by.

What the versions after 2.0.3 add is the protected identity of macOS: D19–D22, W4–W6, P2, A10 and R5. It touches
some of the older rules on macOS only, and each of those says so. Linux keeps the behaviour and the texts of 2.0.3.

Source comments and tests cite these labels. Every label cited anywhere in the repository is defined here:
`test/contract/check.py` fails on a label that is cited and not defined, a label inside a cited range such as
`D1–D22` included. Anything observable that differs from 1.1.0 is a regression unless it is listed under D1–D22
or stated as a limitation in `docs/maintainer.md`: what remains at the command's own end (its account of
`Signals`), and its list of known limitations (descriptors 0–2 closed at start, a line being written when a signal
lands, files left after SIGKILL, and the others there).

## Preserved behaviour

- **C1** Argument grammar of Go's `flag` for this flag set: every argv the baseline accepts is accepted with the
  same meaning and every argv it rejects is rejected, apart from the baseline's hidden `--clear-after` entry (D1)
  and the port's own hidden cleaner entry; no argument list that the baseline accepts selects that entry. This
  includes single- or double-dash spelling of every flag, `--timeout=N` and `--timeout N`, boolean `=true/false`
  forms, base-prefixed and underscore integers (`010` is 8), `--` as terminator, `-` as a name, flags ending at the
  first positional, positionals joined by one space into the name, and the precedence help, version, "choose only
  one action", negative timeout, store-location resolution, action-with-name, store existence and identity checks,
  name validation. `+RTS`, `-RTS`, `--RTS` and the `GHCRTS` variable have no special meaning. macOS has three flags
  more (D20), which the baseline rejects as undefined.
- **C2** Exit status 0 or 1 as the baseline. Stdout carries only the `--version` line and whatever a clipboard
  writer prints. Prompts, usage, notices, warnings and errors go to stderr. `-h` prints usage on stderr with
  status 0. SIGINT, SIGTERM or SIGHUP ends the command by that same signal with no further output. The exceptions:
  D17 and D18; when a second, different signal comes before the first has reached the program's handler, the command
  ends by a signal it was sent, not necessarily the first; a wait for the disk to confirm a write (the
  synchronisation of W1 and W2, so in a save and in a rename) can keep the first from the handler for as long as it
  lasts, and is the case that was measured (a save on Linux; `docs/maintainer.md`, known limitations);
  and at the command's own end, after its final text, a signal caught but not handed to its handler within the
  final 5 ms wait is lost, and during that wait a later, different signal can end the process before the first
  one's handler does, so that the process ends by a signal it was sent but not necessarily the first
  (`docs/maintainer.md`, the command's own end). A signal caught while the command is already ending and still
  stopping a child can be followed by the one line the command had decided to print; the process still ends by the
  signal (a matter of timing: 1.1.0 too can print its text and then end by a signal). While the command is starting
  a child it handles no signal; one that arrives then is carried out when the child's program has begun
  (`docs/maintainer.md`, known limitations).
- **C3** Messages are reproduced byte for byte: every text authored in the baseline's own source, prompts without a
  newline included; the Go `flag` package's error lines followed by the usage and the `Error:` line; `exit status
  N` for a failed clipboard tool; `open <path>: no such file or directory` or `permission denied` for the identity
  file; and the three causes after `could not resolve user config directory:`. Names are rendered as Go's `%q`
  renders them: letters, marks, numbers, punctuation, symbols and the ASCII space stay as they are, the double
  quote and the backslash are escaped, and everything else, other spaces and invalid UTF-8 included, uses Go's
  escapes. Limits in D8. On macOS a store with `identity.txt` keeps these texts; those of a protected identity and
  of a store without an identity are D19's to D21's.
- **C4** Names are byte strings. A name entered by the user is non-empty and has no TAB, CR or LF; a typed line
  loses only trailing CR/LF; spaces, Unicode and invalid UTF-8 are kept. A name already stored is any non-empty
  first line of a payload, whatever it contains. Comparison and ordering are bytewise.
- **C5** Payload is `name LF secret`. Secret bytes are preserved exactly, including embedded and trailing
  newlines, arbitrary bytes and sizes beyond a pipe buffer. A reader that succeeds with zero bytes gives
  `clipboard is empty`; a reader that fails is a tool failure (C10). A decrypted payload without LF or with an
  empty first line is an unreadable record.
- **C6** Store location: non-empty `SECRET_STORE_DIR` (relative allowed); otherwise on macOS
  `$HOME/Library/Application Support/himitsu-bako` with `XDG_CONFIG_HOME` ignored; on Linux
  `$XDG_CONFIG_HOME/himitsu-bako` when set and absolute (relative is an error), else `$HOME/.config/himitsu-bako`;
  a missing `HOME` is an error and is never replaced by another source of the home directory. Paths below the
  store are formed as Go's `filepath.Join` forms them (lexically cleaned), and that is what messages and fzf
  lines show. Path bytes are preserved, whatever the locale.
- **C7** Layout and modes: `identity.txt`, `recipient.txt`, `secrets/secret.<8 alphanumerics>.age`; on every save
  the store and `secrets/` directories are set to 0700 and written files are 0600, whatever the umask. A new
  `identity.txt` holds exactly the key line and a newline. Overwrite and rename rewrite the same file path; nothing
  else in the store changes. Save acts in the baseline's order: directories, identity, `recipient.txt` (rewritten
  in place on every save; a failure to write it ends the save), the name prompt, then the clipboard read, the
  lookup and the write. On macOS the identity that a save creates is `identity.enclave` (W4), at the same place in
  this order, and D19's questions belong to that step.
- **C8** Discovery: every entry of `secrets/` whose name ends in `.age`, dot-prefixed ones included, in bytewise
  path order. A file the baseline cannot read is unreadable, ASCII-armored age files included. Unreadable entries
  give one warning each in fzf flows and are skipped silently in exact-name, save and rename lookups. With
  duplicate names the lowest path is revealed, and a save rewrites it and removes the others. `no secrets saved
  yet`, `no readable secrets found` and `secret "x" was not found` arise under the baseline's conditions; a
  `secrets/` that cannot be listed counts as empty, as in the baseline. On macOS the decision on the store's state
  (D21) is the exception: there a failed listing is an error. Once an identity was found the rule here holds again,
  so a protected store whose `secrets/` cannot be listed says that it has no secrets, as every other store does.
- **C9** fzf: the same argv and the same stdin bytes (`name TAB path LF`, sorted bytewise by name), prompts
  `secret> `, `delete secret> `, `rename secret> `; fzf runs in the command's own session and foreground process
  group with its stdin a pipe, its stdout captured and its stderr inherited; any fzf failure is `no secret
  selected`; a missing fzf gives the baseline message; exact-name reveal needs no fzf.
- **C10** Clipboard commands: per tool the baseline's arguments and the command's own environment (D15 aside);
  the reader's stdin is the null device and its stderr is inherited; the writer's stdout and stderr are
  inherited; clearing is the writer with empty input; a failing tool ends the command with status 1 as the
  baseline does; no cleaner follows a failed write.
- **C11** Identity: the first non-empty, non-`#` line of `identity.txt`, trimmed as Go's `strings.TrimSpace` trims,
  is the identity, and it must be an X25519 secret key; later lines are ignored. Missing, empty, invalid,
  unreadable and wrong identities give the baseline's outcomes on reveal, delete and rename. On save, an empty,
  invalid or unreadable identity gives the same error and the file is left untouched. The first save into a store
  without secret files creates the identity with the baseline notice. On macOS all this describes a store with
  `identity.txt`; the same reading rule applies to the key line inside a protected identity and inside a backup,
  and a first save creates a protected identity (D19).
- **C12** Auto-clear: default 30 s; `--timeout=0` disables it; notices `Clipboard will be cleared in Ns.` and
  `Warning: could not schedule clipboard clear: …`; a reveal still exits 0 when scheduling fails; a changed
  clipboard is left alone; an empty secret is never "cleared" (its cleaner, started with the notice as the
  baseline starts one, ends at once without a clipboard write).
- **C13** Tool resolution follows Go's `exec.LookPath`: PATH entries are tried in order and the first executable,
  non-directory hit decides; a hit through a relative or empty entry makes the tool unavailable, and an unset or
  empty PATH finds nothing. A tool is started by that resolved absolute path and never through another search;
  what the tool sees as its own name (argv[0]) is not part of the contract. The same rule applies to `age` and
  `age-keygen`.
- **C14** Freshness: discovery keeps names only. For reveal and rename the chosen record is decrypted again after
  the fzf selection and, for rename, after the new-name prompt, so a value saved in the meantime is the one
  revealed or renamed. Delete removes the chosen path, as the baseline does.

## Intentional differences

- **D1** No plaintext temporary file. The baseline's hidden `--clear-after SECONDS FILE` entry disappears; the
  cleaner has its own hidden entry (CL1). So the baseline's `Warning: could not schedule clipboard clear: …` when
  it cannot create its temporary file in `$TMPDIR` has no counterpart: 2.0.0 stages nothing and schedules its
  clear. The warning text remains for CL6.
- **D2** Windows removed: PowerShell and `clip.exe` paths, `%AppData%`, the non-Unix detach stub. The two messages
  become `no clipboard reader found. Install pbpaste, wl-paste, xclip, or xsel` and `no clipboard writer found.
  Install pbcopy, wl-copy, xclip, or xsel`.
- **D3** Tool selection is the baseline order except in one state, decided separately for the reader and for the
  writer as the baseline decides them: the wl-clipboard tool and an X11 tool (`xclip`, else `xsel`) are both
  available, `WAYLAND_DISPLAY` is unset or empty, `DISPLAY` is non-empty, and no socket `wayland-0` exists in
  `XDG_RUNTIME_DIR`; then the X11 tool is used. `pbpaste`/`pbcopy` keep first priority. (In an X11-only session
  with wl-clipboard installed, 1.1.0 fails to save and to reveal.)
- **D4** After the directory step of C7, save refuses and writes no file when `identity.txt` cannot be found (a
  dangling link counts) and `secrets/` has at least one `*.age` entry: `identity file "<path>" is missing but the
  store contains secrets; restore the identity file, or move the old secret files away to start a new store`. The
  identity is looked up again after the listing, so a concurrent first save does not trigger it. On macOS every
  command refuses in that state, with one text (D21).
- **D5** In an fzf result the path after the first TAB must be the path of an offered record, and that record's
  own name is used; anything else is `invalid secret selection`. The baseline acted on whatever path fzf printed
  and deleted a never-offered file.
- **D6** `identity.txt` appears complete or not at all and is never replaced (W2); first saves by several processes
  of 2.0.0 end with one identity that decrypts every secret they wrote. Where the store's filesystem does not
  support the publishing operation W2 uses, the save fails and creates no identity. In a store without secrets, a
  dangling symbolic link at `identity.txt` makes the save refuse and leave the link alone; the baseline writes
  through it. On macOS the same holds for `identity.enclave` (W4): two first saves end with one identity.
- **D7** The store path is not treated as a pattern. The baseline interprets `*`, `?`, `[` and backslash in it and
  then reads another directory.
- **D8** Text that may differ: the cause after a baseline-authored prefix when C3 does not name it (operation,
  path and system message of an OS error; `signal: …` for a tool ended by a signal; the cause after `contains an
  invalid age identity:` and after `failed to decrypt "x":`), and `%q` output for code points whose category
  differs between Go's and GHC's Unicode tables. Stream, status and the baseline-authored prefix stay identical.
  Every instance that the comparison of the Nix builds shows is listed with both texts in the difference ledger
  (`test/harness/ledger.py`). The system message is worded by the C library the program is linked against, so it
  also differs between builds: the table in `docs/maintainer.md` has the words of glibc, macOS and musl, which the
  release archives for Linux use.
- **D9** `age` and `age-keygen` are runtime dependencies. Each is looked up where a command first needs it, and a
  command fails for a missing tool only if it runs that tool: reveal and delete need `age`; rename needs `age` and
  `age-keygen`, both checked before fzf starts; save needs both, checked after the directory step of C7 and before
  anything is created or prompted. A missing tool gives `age is not installed. Install age, for example: brew
  install age, apt install age, or dnf install age`, status 1. A tool failure of A5 is `Error: age failed:
  <cause>`, status 1. Both tools' stderr is captured and never passed through; `<cause>` may quote the tool's own
  error line. Other new failures use the same `Error: <text>` form and are listed in the ledger with their
  trigger.
- **D10** Version `2.0.3` in `--version`, the Cabal file, the flake and the changelog.
- **D11** The usage synopsis puts `[--timeout=N]` before the action or name, `Usage: himitsu-bako [--timeout=N]
  [-s|-d|-r|name]`, because the baseline's synopsis describes an order that fails. It shows the program's base name
  where the baseline shows argv[0]: GHC's standard call gives the base name, and the invoked path would need a
  foreign call. The rest of the help text is unchanged on Linux; on macOS it has three lines more, for D20's flags.
- **D12** Process-level: writing to a closed stdout or stderr ends 2.0.0 with a non-zero status and no trace,
  where the Go runtime dies of SIGPIPE; temporary files of an interrupted write are never listed as records (W1),
  where the baseline's `.secret.*.age` leftovers are; a save refuses when `recipient.txt` and `identity.txt` are
  the same file (W3), where the baseline would overwrite the key; an entry of `secrets/` that is not a regular
  file, such as a FIFO, is unreadable (A5), where the baseline tries to read it and can block.
- **D13** A clipboard tool that hangs in the cleaner is stopped within CL4's bound. A `--timeout` so large that
  the baseline's duration overflows and clears at once is waited out in full.
- **D14** fzf lines with equal names are ordered by path. The baseline's order among equal names is undefined
  beyond 12 records.
- **D15** When 2.0.0 writes a non-empty secret through `wl-copy`, and `XDG_RUNTIME_DIR` is an absolute path to a
  directory the user owns and can write, that `wl-copy` is started with `TMPDIR` set to it, also over a `TMPDIR`
  the user set, so the tool's buffer file lands in the session's runtime directory, which is usually
  memory-backed. Nothing else in any tool's environment changes; the cleaner's clear is not affected. "Nothing
  else" speaks of variables, entries of the form `name=value`: an entry without `=` cannot be handed on through
  the process library when the override rebuilds the environment, so in that one case `wl-copy` does not receive
  it. Limits: if that directory cannot take the buffer, the reveal fails where the baseline would have used the
  temporary directory; and on a system whose runtime directory is on disk while its temporary directory is in
  memory, the buffer moves the wrong way.
- **D16** Before a save removes a duplicate under C8 it decrypts that file again and removes it only if that
  second look decrypts it and it still carries the saved name. In every other case, a tool failure included, that
  file stays, the remaining duplicates are still examined, and the save succeeds, its new value being already
  committed; this is A5's one exception. So a record another command renamed in the meantime survives. The
  baseline removes from its earlier listing.
- **D17** A SIGINT or SIGHUP ends the command by that signal even when the signal was ignored when the command
  started, and the tools the command starts get the default disposition for it. Version 1.1.0 keeps an inherited
  ignore for these two signals and passes it on to its tools. (For SIGTERM both versions end.)
- **D18** A SIGINT that arrives while the Haskell runtime is still starting (the first few milliseconds after
  launch, before the command has read a file or started a program) ends the command with exit status 252 and the
  single line `<program name>: interrupted` on stderr, instead of by the signal; the runtime prints the name the
  program was invoked by (`himitsu-bako: interrupted` when it is run as `himitsu-bako`). Version 1.1.0 ends by SIGINT with
  no output. SIGTERM and SIGHUP end the command by the signal at every instant, the start included; when one of
  them follows such a SIGINT before the runtime has ended, the line can be missing or incomplete (how long the
  runtime takes was measured: `docs/maintainer.md`, known limitations). In that window nothing has been read,
  written or started: no child, no file, store and clipboard untouched.

The four that follow concern macOS only.

- **D19** Protected identity. The first save into a store that has neither an identity nor secrets creates
  `identity.enclave` (W4), which only this Mac can open and only after macOS has asked its user (P2), where the
  baseline creates `identity.txt`. Before anything is made, that save warns that the secrets are lost with the Mac
  when there is no backup, and asks for `backup` or `skip`. Only a person answers: the answer is read from standard
  input when that is a terminal, a pipe never answers, and any other text or the end of input ends the command. So
  a script cannot create a new store on macOS. Later saves take the name from a pipe as before. A store with
  `identity.txt` is used exactly as by 2.0.3 until its user migrates it.
- **D20** Three flags more: `--migrate`, `--backup FILE` and `--restore FILE`, in every spelling that C1 gives the
  other flags. They exclude the other actions and each other, and take no name. Without them no argument list
  changes its meaning: the baseline rejects each as an undefined flag, and after the first positional or after `--`
  they are names as before. On Linux they stay undefined flags.
- **D21** Store states. Each command first decides which identity the store has. Any directory entry of the name
  counts, a dangling link included. `identity.txt` is looked at before `identity.enclave`; when neither is there,
  `secrets/` is listed and both are looked at again. A look or a listing that fails for another reason than absence
  ends the command (`could not tell whether the store has an identity: …`).

  | `identity.txt` | `identity.enclave` | Reveal, rename, delete, save | `--migrate` | `--backup` | `--restore` |
  |---|---|---|---|---|---|
  | no | no, and no secrets | as before; a save provisions (D19) | refuses | refuses | provisions from the backup |
  | yes | no | as 2.0.3 | migrates | makes one | refuses |
  | no | yes | asks once, then as before | says so, status 0 | asks once, makes one | refuses |
  | yes | yes | refuses and names `--migrate` | finishes, or explains | refuses | refuses |
  | no | no, but secrets | refuses and names `--restore` | refuses | refuses | if the backup opens a record |

  The last row has one text for every command, where 2.0.3 says `open <path>: no such file or directory` on reveal,
  rename and delete, and D4's text on save. With both files present, `--migrate` compares the two keys. Equal keys:
  an unfinished migration, which it finishes (W5), saying that this command checked no backup. Different keys: it
  changes nothing and says how many records each one opens. A restore that opens only some of the records says how many
  it does not open.
- **D22** Environment. The frameworks that the native part (R5) needs add `__CF_USER_TEXT_ENCODING` to a program's
  environment before it starts. The program takes it away again when it was not given it, so its children get what
  it was given (R2). A given value that the frameworks accept stays as it is. One that they do not accept, an empty
  one for example, is replaced by theirs for the command and its children.

Baseline behaviour kept although questionable, because changing it is user-visible: help on stderr; flags ignored
after the first positional; leftover `.secret.*.age` files of the baseline counting as records; an earlier cleaner
clearing a second reveal of the same secret at its own deadline; no lock around concurrent updates of one secret
(see W1–W3).

## The age tools

2.0.0 runs the official `age` and `age-keygen` executables. Every fact below was established with age 1.3.1, the
version in the pinned nixpkgs that the package uses; no other version is claimed.

- **A1** Secrets, payloads and private keys never appear in the argv or environment of any child, and never in a
  file made for a child to read. They travel on pipes.
- **A2** The program applies C11 itself and gives `age` nothing but that one X25519 key line, also where `age`
  makes a backup of it. Identity-file content never causes a plugin to run or a prompt to appear.
- **A3** The recipient of every encryption is derived from the store's identity within the same command.
  `recipient.txt` is output only and is never read as input.
- **A4** New ciphertext is binary age for that single recipient, and the baseline reads it.
- **A5** Each record has three outcomes. Decrypted: the file begins with the binary age header, `age` exited 0,
  all of its output was read and the payload satisfies C5; partial output is never used. Unreadable: something is
  wrong with this file: it is absent, not permitted, not a regular file after following links, or a link that
  cannot be followed; its header is missing; `age` exited 1; or its payload fails C5. Tool failure: something is
  wrong with the system or the tool: a signal, a failure to start, any other exit status, or an error of the
  program's own open or read that is not about the file (descriptor or memory exhaustion, an input/output error).
  The exit status of `age` decides first; a broken pipe while feeding a tool that then exits 1 is not a separate
  failure. A tool failure ends the command with an error; it is never treated as "unreadable" or "absent", and no
  save or rename proceeds on incomplete discovery. The one exception is D16's second look, which comes after the
  commit and can only keep a file. Limit: `age` reports every runtime error as 1, so an environmental failure that
  surfaces as 1 cannot be told from damaged files and is reported as unreadable records, as a wrong identity is.
- **A6** The number of simultaneous children has a fixed upper bound independent of store size, and results do
  not depend on completion order (C8 decides order, winners and duplicates).
- **A7** Every child the command starts is reaped; on error, or on a signal the command can catch, none outlives
  it, except the cleaner and whatever a clipboard tool leaves running itself. No child inherits a descriptor other
  than its intended stdin, stdout and stderr. Children stay in the command's session and process group (C9
  depends on it for fzf); only the cleaner gets its own session. Children are stopped only as R3 allows. Children
  get the signal dispositions and the signal mask that the baseline's children get, except as D17 says.
- **A8** After a clipboard writer has exited, the command does not wait for end-of-file on a descriptor the
  writer's background process may still hold.
- **A9** A path given to a tool as an argument is passed so that it can never be read as an option, whatever the
  store path begins with.
- **A10** Passphrases (macOS). A backup is made by `age -p`, which gets the key line on its standard input, and
  read by `age -d` from the file. `age` asks for the passphrase on the terminal itself; the program never sees it.
  When the user leaves it empty, `age` makes one and shows it on the terminal, which the program says beforehand.
  Without a terminal the command refuses before it starts `age`. Whatever ends `age` or the command, the terminal's
  settings are those from before: after a Ctrl-C `age` leaves the echo off.

## Store writes and identity

- **W1** Ciphertext commit. A new ciphertext goes to a temporary file in `secrets/` with a unique name that does
  not end in `.age` (so neither version ever lists it), created exclusively with mode 0600 and never reopened for
  writing. Its contents are synchronised to disk before it is closed; the verification of P1 then reads it; then
  it is renamed over the target in one step. The target is never truncated, removed or opened for writing.
  Temporary files are removed on every failure path the process survives.
- **P1** A ciphertext is committed only after it has been shown to decrypt, with the store's identity, to exactly
  the intended payload, so a faulty or mismatched `age` cannot replace a good secret with unreadable or altered
  data. This shows decryption through the same `age`; that the baseline reads the file is E4's concern. Nothing
  is claimed about power loss beyond the synchronisation of W1.
- **P2** Presence (macOS). A protected identity is opened only by the Secure Enclave, after macOS itself has asked
  for Touch ID or the user's password. The program asks for this once per command, whatever the number of records,
  and keeps no authorization for the next command. Cancelled, denied, impossible in this session, damaged or from
  another Mac: the command ends with a text of its own and status 1, changes nothing and tries no other way. An
  error that explains nothing is named by its domain and code, and no advice follows from it.
- **W2** Identity creation (on macOS: W4). A new identity is written completely, as the key line and a newline with
  mode 0600, to a uniquely named temporary file in the store directory that is created exclusively and never
  reopened. It is published under the name `identity.txt` by a hard link or a no-replace rename, never by an
  operation that can replace an existing file. The temporary file is removed afterwards, and on every other path
  the process survives, including when another process published first. So `identity.txt` is complete from the
  moment it exists. A process that finds it already there uses it. Neither the program nor a tool it runs ever
  opens an existing `identity.txt` for writing, renames onto it or removes it. That temporary file is the one
  exception to INV-04.
- **W3** Recipient file. `recipient.txt` is written in place, as the baseline writes it. Before writing, the save
  compares the two files' identity and refuses if `recipient.txt` and `identity.txt` are the same file, or if the
  comparison itself fails. On macOS this covers `identity.enclave` too, and a `recipient.txt` that is a link to the
  place of either file while nothing is there: no save writes through it into an identity. A save in a protected
  store refuses every `recipient.txt` that links to a missing file.
- **W4** Protected identity (macOS). `identity.enclave` holds a line with the format and its version, the Enclave's
  key in the form that this Enclave alone can use, and the key line encrypted to it; 0600, and read with strict
  bounds. A new, an imported and a restored key take the same steps, in this order: encrypt it; decrypt it again,
  which is the command's one question (P2), and compare; make the backup if one was asked for (W6); look at the
  store once more; publish. The file is written completely to a temporary one in the store directory, flushed, and
  published by a hard link, which cannot replace anything; then the directory is flushed. So a cancelled question
  leaves nothing, and nobody is waited for between a good backup and the publication. When the name was taken or
  the store changed meanwhile, what this command made is given up and the state is decided again, which can mean a
  second question. Where the file system has no hard links, or cannot confirm a write on the disk itself, the
  command fails before the publication. **Once `identity.enclave` exists, the program never replaces, changes or
  removes it.** Directly before a save in a protected store commits its record, it looks at both names again and
  refuses if `identity.txt` is there or `identity.enclave` is another file.
- **W5** Removal of `identity.txt` (macOS). `--migrate` removes it, and nothing else does. It does so only when the
  regular file that stands at `identity.enclave` at that moment has the bytes that this command opened and found to
  hold the same key, and when `identity.txt` is still the file and the key that it imported. Beforehand it refuses,
  and changes nothing, when `identity.txt` is not a regular file, has a second hard link or is the same file as
  `recipient.txt`, or when something would be lost with it: a further line that is no comment, or a comment with a
  secret key of `age` or the identity of a plugin. Other comments go with the file. What remains is the instant
  between the last look and the removal.
- **W6** Backup (macOS). The file is created exclusively under the name that the user gave, 0600 where the file
  system has modes; an existing entry is never replaced. It is then decrypted from the file, compared with the key
  and flushed (with `fsync` where the file system has nothing stronger). Names that begin with `~`, the store
  directory and its `secrets/` are refused, the latter two by the identity of the directory and not by spelling; a
  further directory inside the store is not recognised as such. As long as the identity is not published, every
  failure and every signal that the process survives removes the backup, and what is removed is the file that was
  made, not whatever stands at the name by then. After the publication nothing removes it. The program calls a
  backup checked only after a last look that finds the same file with the same bytes. It is not held open while a
  person is waited for, `age`'s own prompts aside.

Concurrency. W2 removes the baseline's identity-creation hazard (create-or-truncate without exclusion) among
processes of 2.0.0; a baseline binary run at the same moment can still truncate. Updates of secrets stay lock-free,
and two hazards remain, both present in the baseline. First, of two updates of the same record the later wins; W1
and C14 keep the loser's file complete, never damaged. Second, where two records already carry one name, a save
removes the others (C8); D16 narrows the baseline's window, in which a record another command renamed in between
could be deleted, to the moment between the second look and the removal. Two simultaneous saves of a new name may
leave two complete files, which C8 resolves. There is no store lock: the baseline has none, and a new lock would not
bind a baseline binary used alongside.

Older versions beside a protected store (macOS). They do not know `identity.enclave`. 2.0.x refuses to save while
the store has secrets (D4), and in a store without any it creates an `identity.txt`. 1.1.0 creates one in both
cases and saves under it. The next command of this version then finds two identities (D21); both keys are still
there, and each opens its own records. In a store with `identity.txt`, a save that waits at a prompt uses the key
it has read, as in 2.0.3, also when the identity is changed meanwhile.

## The clipboard cleaner

The cleaner is the running executable, found by the path the operating system reports for it and not by argv[0]
or PATH, re-executed in a hidden mode (`docs/maintainer.md` describes the entry and its handoff format).

- **CL1** Handoff. The secret reaches the cleaner only through an inherited pipe. Never a file, an argument or an
  environment variable.
- **CL2** Detachment. Own session and no controlling terminal, so closing the terminal does not signal it. Its
  stdin is the handoff pipe, its stdout and stderr are the null device, and it inherits nothing else: the cleaner
  itself never holds the parent's stdout or stderr. It survives the parent's exit and runs clipboard tools with
  the parent's environment.
- **CL3** Decision. After the delay it reads the clipboard once. It writes empty content through the writer only
  if that read succeeded and returned exactly the complete, non-empty secret. An incomplete handoff is detected and
  ends the cleaner without a clipboard write.
- **CL4** Lifetime. It waits the requested time in full and then exits within 10 seconds, also when a clipboard
  tool hangs or ignores a polite stop; the tool is then killed and reaped. As built: the reader has 4.5 s, reader
  and writer together 6 s; a tool past its bound gets SIGTERM, SIGKILL after 1 s, and is reaped within 1 s more;
  each tool is stopped at most once, and a stopped reader leaves no writer. So the cleaner exits at most 8 s after
  its deadline, plus its own exit. It needs no file and leaves none.
- **CL5** Cancellation. An explicit SIGTERM, SIGINT or SIGHUP during the wait ends it promptly without a clipboard
  write.
- **CL6** Failed startup. If the cleaner cannot be started, or the parent cannot write the whole handoff and close
  the pipe, the parent prints the baseline warning and exits 0, prints no "will be cleared" notice, and leaves no
  child holding a partial secret. A cleaner that dies after a completed handoff is not noticed by the parent, as
  in the baseline.
- **CL7** Overlap. Cleaners are independent, as in the baseline. Different secrets: each clears only its own. The
  same secret revealed again: the earlier cleaner may clear at its own deadline.
- **CL8** Stated limits. Read-then-clear is not atomic; clipboard managers and history are untouched; the
  same-secret overlap of CL7; the delay may not advance while the system sleeps; a killed cleaner clears nothing;
  while they own the selection, xclip keeps the secret in memory and wl-copy in a buffer file (D15), and both may
  hold the parent's output descriptors as they do with the baseline; a locale that makes the reader return
  different bytes than were written means nothing is cleared; no memory zeroization.

The start of a cleaner, instant by instant, against a signal to the parent (the lifecycle of C2) and the parent's
own end. Tests exercise t0, t1, t2 and t4 (the scenarios `cl6-t0-*`, `cl6-t1-*`, `cl6-t2-*` and `cl6-t4-*`, and
the random signal series). No test reaches t3, a moment between two statements of the parent: its row rests on the
code, in which the cleanup stops every child still in the spawner's set and the cleaner leaves that set only after
the handoff is closed. t5 is the ordinary reveal with a timeout (`c12-*`).

| Instant | A signal to the parent | The parent's own end |
|---|---|---|
| t0: the command is already ending (its children may no longer start) | the start is refused: no cleaner, nothing printed | - |
| t1: the start fails | - | the CL6 warning, status 0, no notice |
| between t1 and t2: the cleaner is being started, its program has not begun | the signal waits until it has begun, then as t2 | - |
| t2: started, the handoff being written | the cleanup ends the cleaner and its partial secret; no notice; the command ends by the signal | the write or the close fails: the parent ends this cleaner (SIGTERM, then SIGKILL, reaped) and prints the CL6 warning, status 0, no notice |
| t3: handoff written and closed, not yet detached | the cleanup ends the cleaner (complete secret, never a partial one left); no notice | - |
| t4: detached, the handoff complete | the cleaner survives (CL2) and clears at its deadline; the notice may be missing (no output after a signal) | the cleaner survives the exit |
| t5: notice written, then status 0 | as t4 | as t4 |

## Structural rules

Types that hold secret bytes cannot be rendered by `show` or carried in exception text. The following rules hold
for the product code, and E2 checks them mechanically:

- **R1** Files. Operations that create, write, rename or remove a file or directory, or change a mode, exist only
  in the module that implements C7's directory step, W1–W6, delete and the removals of C8 and D16. The one other
  write-open is the null device for the cleaner's output, inside R2's function. No other product code can create or
  write a file. On macOS the function that publishes an `identity.txt` is out of reach: only the Linux form of the
  module that provides the identity uses it.
- **R2** Processes. Every child is started by one function that takes a C13-resolved absolute path or, for the
  cleaner, the path the operating system reports for the running executable, and passes the command's own
  environment unchanged; D15's override is made there and nowhere else. There is no shell and no start by a bare
  name.
- **R3** Signals. A signal is sent only to a process the command itself started, by its process id; never to a
  process group, to 0 or to -1. The one exception: after its cleanup the command ends itself by the signal it
  caught (C2).
- **R4** Locations. The home directory comes from `HOME` alone; no fixed or system-chosen temporary location is
  used; the product contains no absolute path of a tool.
- **R5** Native code. One file, `cbits/enclave.m`, in the macOS build only, behind one module. It encrypts and
  decrypts with the Secure Enclave, flushes a descriptor to the disk, and restores the environment (D22). It opens
  no file, logs nothing, starts nothing and decides nothing: it returns bytes, or the step that failed with the
  system's error. It overwrites its buffer with the decrypted key after the copy. A Linux build has no native code
  and no library more. The product has no switch that replaces or skips the question.

## Invariants

- **INV-01** A file a command does not rewrite stays byte-identical. A record a command rewrites is afterwards a
  complete ciphertext that decrypts with the store identity to the intended payload. A save or rename that fails
  or is interrupted leaves each prior record byte-identical or, if that happened after the commit of W1,
  completely replaced; it never adds an incomplete `*.age` entry. Records disappear only through delete or the
  duplicate rule of C8 and D16, and a save interrupted during that removal may have removed some duplicates and
  not others.
- **INV-02** Once `identity.txt` exists, neither the program nor a tool it runs writes, truncates, renames over or
  deletes it. The one exception is the removal by `--migrate` (W5). The same holds for `identity.enclave`, without
  an exception.
- **INV-03** Store directories are 0700 and the files the program writes are 0600, whatever the umask.
- **INV-04** The program and the `age` tools it runs keep plaintext secrets and private keys only in process
  memory, pipes, the ciphertext files and `identity.txt`, and pass them to another process only on a pipe: to the
  `age` tools, to the cleaner and to the clipboard writer. Never another file, an argv, an environment, stdout,
  stderr or a log. The only exception is the temporary file W2 requires. What a clipboard tool does with its input
  is outside this invariant (CL8, D15). The key of a protected identity is in no file in plain text at any time,
  temporary ones included: `identity.enclave` and a backup hold it encrypted.
- **INV-05** The cleaner writes to the clipboard only under CL3.
- **INV-06** Behaviour is the same under `LC_ALL=C` and under a UTF-8 locale: bytes in, bytes out, for names,
  payloads, paths and messages.
- **INV-07** Every expected failure leaves through the typed error path (`Error: …` on stderr, status 1), and a
  signal ends the command as C2 says. A Haskell exception trace on stderr is a defect; the one exception is D18's
  line.
- **INV-08** No test, benchmark or probe reaches the real store, the live clipboard or a real desktop session,
  even when the binary under test misreads its arguments or takes a wrong branch (the run classes and SAFE rules
  below). Against code that goes around its environment the protection is R2–R4 and SAFE-10. What remains: on
  macOS, where tests run without a sandbox, a class-S run is kept from the real clipboard and home by the
  environment it builds, by R2–R4 and by SAFE-10 alone, so a mistake in starting a process that shows only on
  macOS could still reach the real clipboard once, with synthetic data. On every machine that is kept this holds
  without exception; release verification uses the clipboard of a hosted machine that is thrown away.

## Verification items

- **E1** Pure rules: unit and property tests of the core (`tests/Unit.hs`, run by the package build).
- **E2** Structure: a mechanical check that the core is pure, that secrets cannot be shown, and that R1–R5 hold
  (`test/e2/check.py`, with one planted violation per rule in `test/e2/test_plants.py`).
- **E3** Same behaviour as the baseline (C1–C14, D1–D18): on Linux, the comparison harness runs both binaries on the same
  scenarios and compares every observation, allowing only what `test/harness/allowances.json` lists under a D row
  (`legacyPackages.<system>.hbtest.compare`).
- **E4** Interoperability (A4): records written by either version are read, rewritten, renamed and deleted by
  the other, in both directions.
- **E5** Failures preserve data (INV-01, W1, P1): a failure or interruption at each step of a write leaves the
  store as INV-01 says.
- **E6** Identity safety (INV-02, W2, W3, D4, D6).
- **E7** Neither the program nor the `age` tools stage or disclose plaintext (INV-04, A1, CL1, R1, R2): canary
  scans of every file, argv and environment a run leaves or starts, and system-call traces on Linux. The proof is
  the structure first (R1 and R2, checked by E2), then tests that catch honest mistakes; they are not built
  against code written to evade them, and there is no system-call trace on macOS.
- **E8** Cleaner behaviour (INV-05, CL1–CL8): through the hidden entry with sub-second delays and end to end,
  including the instants t0, t1, t2 and t4 of a cleaner's start (CL6).
- **E9** Build and packaging: the package builds, every output evaluates for the three systems and none exists for `x86_64-darwin`, the runtime
  closure holds neither GHC nor Go, `flake.lock` is unchanged from 1.1.0's, and the wrapped binary answers
  `--help` and `--version` (`test/e9/run.sh`, `nix/class-i.nix`).
- **E10** Clipboard paths with the real tools (D3, D15), in isolated Linux builds with a display server the test
  starts (`nix/class-i.nix`, `test/class-i/e10-real.sh`).
- **E11** Removals and documentation: no Go source, and no Windows, Arch or Go-build vocabulary beyond listed
  occurrences (`test/e11/check.py`).
- **E12** Responsiveness: exact-name reveal timed at several store sizes against the baseline
  (`test/harness/bench.py`); the target is a median under 150 ms at 100 secrets.
- **E13** Process and tool outcomes (A1–A9, C13, INV-03, INV-06, INV-07, INV-08): from the harness's records over
  the whole suite, every child accounted for, with its descriptors, session, group, signal dispositions and
  environment; modes under both umasks; the same results under both locales; no exception text on stderr.
- **E14** Real fzf works with the binary (C9), driven on a pseudo-terminal (`test/harness/hbh/catalogue/realfzf.py`).
- **E15** The protected identity (D19–D21, W4–W6, P2, A10): `test/harness/hbh/catalogue/protected.py`, on a test
  build of the macOS form with a stand-in for the Secure Enclave (`test/substitute/Enclave.hs`,
  `nix/substitute.nix`). It stops the program at the steps of W4, W5 and W6, by failures, signals and kills, and
  looks at the store and at the command that recovers it. The stand-in asks nobody and protects nothing: these
  results say nothing about macOS.
- **E16** The native part (R5) on a real Mac without a person: `test/native` shows that macOS refuses to decrypt
  when it may not ask, and how damaged keys are told apart from that.
- **E17** The question itself (P2): only a person at a Mac can show it, in an attended run (below).

Some things are shown on Linux only, because a first save on macOS ends at a question that no test can answer
there: a complete first save at each spelling of the store's location (C6), and the signals and races of W2 for a
plaintext identity, which macOS no longer makes. For the protected identity E15 has the corresponding scenarios.

Every check that claims to catch a defect is shown red on a control. The controls are of three kinds: a mutant,
the product built with that defect (`test/mutants`, `test/harness/redcontrols.json`); a planted violation (E2's
`test/e2/plants`, the plants of E11 and of the contract check); and 1.1.0 itself, its tree or its binary (E11's
control, E9's control on the comparison's closure, scenarios that 1.1.0 fails). E4, E9, E11 and E12 have no
mutant.

## Test safety

Every run of a binary under test is one of four classes:

- Class S, substitute run (any machine). The environment is built from nothing. PATH names directories the
  harness created, plus the pinned `age`, and, in the pseudo-terminal tests only, the pinned `fzf`. `HOME`,
  `XDG_CONFIG_HOME`, `XDG_RUNTIME_DIR`, `TMPDIR` and `SECRET_STORE_DIR` lie inside a fresh temporary directory.
  `DISPLAY` and `WAYLAND_DISPLAY` are unset or name no server. Clipboard tool names resolve to substitutes or to
  nothing; the one exception is an installed, wrapped binary under SAFE-5, whose wrapper puts the real tools
  first and which runs in class S only for `--help`, `--version` and wrapper inspection.
- Class I, isolated run (Linux only). Inside a sandboxed Nix build, after the check of SAFE-9. Only here may a run
  use real clipboard tools, against a display server the test started; exercise an installed, wrapped package
  beyond `--help` and `--version`; or take PATH or `HOME` away.
- Release verification (the release workflow only). The archives of a release run on a hosted machine that is
  thrown away afterwards, with made-up secrets and a throwaway store, against that machine's own clipboard or a
  display server the test starts. There it may also do what the rules here keep to class I. On any other machine
  the test refuses a real clipboard (`.github/scripts/release/e2e.py`; `selftest.py` beside it shows the refusal).
- Attended run (macOS only, with the Mac's user). The user starts a script that runs an executable as it is shipped
  and answers macOS's question. Identities, secrets and stores are made up and lie in a new directory; `HOME` and
  `SECRET_STORE_DIR` are new for every start, and the clipboard tools are substitutes that come first on PATH. This
  works with a wrapped binary, because its wrapper brings no clipboard tool on macOS. The script checks both before
  the first question and stops otherwise.

- **SAFE-1** The default store locations, and any path named by an inherited `SECRET_STORE_DIR`, are never read,
  listed, copied or written.
- **SAFE-2** Real `pbcopy`, `pbpaste`, `wl-copy`, `wl-paste`, `xclip` and `xsel` run only in class I and in release
  verification. On a Mac that is kept they never run: a Nix build there is not sandboxed.
- **SAFE-3** Scenarios that remove PATH or `HOME` run only in class I, because a wrong binary could then find the
  real clipboard tools or the real home. On macOS those rules have pure tests only.
- **SAFE-4** Before each class-S run the harness checks that every clipboard tool name resolves inside directories
  it created or not at all, that `fzf` resolves to a substitute, to nothing or, in the pseudo-terminal tests, to
  the pinned package, and that `age` resolves to the pinned package, to a substitute or to nothing. It refuses
  otherwise, and a test shows the refusal.
- **SAFE-5** An installed, wrapped binary runs in class S only for `--help`, `--version` and wrapper inspection:
  its wrapper puts real tools ahead of any substitute (on macOS an attended run may do more, as said above).
  `apps.default` is checked by evaluating its program path and running that path; `nix run` is not used. Comparison
  tests use the unwrapped executables of both versions.
- **SAFE-6** Synthetic identities and secrets only, with a unique canary value per test. Generated argument lists
  never contain the baseline's `--clear-after`, which deletes the file it is given. A substitute that reads a
  secret or a key on its stdin records a digest and a verdict, never the bytes; only the substitute clipboard
  holds the value.
- **SAFE-7** The harness accounts for every process it causes, detached cleaners of both binaries and the
  background processes of real clipboard tools included. Its teardown ends them, and one still running after
  teardown is a failure. Every scenario runs under a deadline; a hang is a failure, not a missing result, unless
  the scenario names it as the baseline's expected outcome (the FIFO case of D12).
- **SAFE-8** No automated test uses a real desktop session, except the hosted machine's in release verification;
  `docs/smoke-checklist.md` is the manual check there.
- **SAFE-9** A class-I run first checks from the inside that it is isolated: the host's home directory, the host's
  session sockets and the host's tool directories are not reachable. It refuses to continue otherwise, and a test
  shows the refusal.
- **SAFE-10** Linux first. Code that starts processes, new or changed, passes its class-I and class-S runs on Linux
  before it runs on macOS. The jobs of one release run start together on machines that are thrown away; among them
  the order does not matter. The native part cannot run on Linux; what surrounds it does, with the stand-in.
- **SAFE-11** Only an attended run may cause a question of macOS. Every other run of an executable with the native
  part forbids the question, ends before it, or uses the stand-in, which the harness refuses wherever the product
  belongs.
