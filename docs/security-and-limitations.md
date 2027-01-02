# Security and limitations

## Auto-clear

After a reveal, `himitsu-bako` starts a background cleaner and prints `Clipboard will be cleared in 30s.` Override the delay with `--timeout=N` (seconds), or pass `--timeout=0` to disable auto-clear.

The cleaner is `himitsu-bako` itself, started in a session of its own so that closing the terminal does not stop it. The secret reaches it only through a pipe: never a file, an argument or an environment variable (1.1.0 wrote it to a temporary file). When the delay has passed, the cleaner reads the clipboard once and clears it only if it still holds exactly the revealed secret, so anything you copied in the meantime is kept. The clipboard tools it runs are given a few seconds each; a tool that hangs is stopped, nothing is cleared, and the cleaner ends at most about 8 seconds after the delay. Ctrl-C, SIGTERM or SIGHUP sent to the cleaner while it waits ends it without clearing. If the cleaner cannot be started, the reveal prints `Warning: could not schedule clipboard clear: …` instead of the notice and still succeeds.

What auto-clear cannot do:

- Reading and then clearing is not atomic: something copied in the instant between the two can be cleared.
- Clipboard managers and clipboard history keep their own copies; the cleaner does not touch them.
- If you reveal the same secret twice, the first reveal's cleaner may clear it at its own, earlier deadline.
- The delay may not advance while the computer sleeps.
- A cleaner that is killed clears nothing.
- A locale or tool that changes the text between writing and reading back means nothing is cleared.
- Secrets are not wiped from memory.
- While they own the selection, the clipboard tools hold the secret themselves, as they do for 1.1.0: `xclip` keeps it in memory, and `wl-copy` keeps it in a buffer file that it removes about 0.3 s after writing but keeps open. `himitsu-bako` starts `wl-copy` with `TMPDIR` set to your `XDG_RUNTIME_DIR` (when that is an absolute path to a directory you own and can write) so that this buffer lands in the session's runtime directory, which is usually in memory; the clear itself is written without that change. If the runtime directory cannot take the buffer, `wl-copy` fails and so does the reveal. Both tools may also keep the terminal's output open after the command ends.

## Security and backups

The identity is the key to all secrets of a store. If you lose it, your saved secrets cannot be decrypted or recovered, so back it up.

On Linux, and in a macOS store that was not migrated, the identity is the file `identity.txt`. Keep it private: anyone with `identity.txt` and your encrypted `secrets/*.age` files can decrypt your secrets. Copy it to a safe place.

On macOS the identity of a new or migrated store is protected by your Mac. If that Mac is lost, erased or repaired and there is no backup, the secrets are lost. Make one with `himitsu-bako --backup FILE`; [the command reference](usage.md#backup) shows how. Whoever has the backup, its passphrase and the encrypted secrets can read them, on any machine.

`recipient.txt` is not needed for decryption. `himitsu-bako` rewrites it from the identity when it saves.

A save or rename writes the new file next to the old one, checks that it decrypts to the intended value, and only then moves it into place, so an interrupted or failed save leaves the old secret intact.

## What the protection on macOS covers

It keeps a copied store closed. Someone who gets the store directory, from a backup disk or a synchronised folder for example, cannot open `identity.enclave` on another machine, and on your Mac a program can use it only after macOS has asked you.

It does not cover the following:

- A program you authorize. Any program that runs as you can present `identity.enclave` and cause the question; macOS does not tie the file to `himitsu-bako`. Approve it only when you have just started a command yourself.
- A system or a `himitsu-bako` that somebody has changed. While a command runs, the identity and the secrets are in its memory, and `age` gets the identity through a pipe.
- Files that are replaced. Who can write to the store directory can exchange `identity.enclave`, as `identity.txt` before. The question of macOS shows that you agreed, not which file is opened.
- Older plaintext copies. `--migrate` removes `identity.txt` from the store, but copies in Time Machine, in snapshots of the file system or on other disks still hold the key, and so may the freed blocks of the disk: nothing is overwritten. If you must assume that somebody has such a copy, start a new store and save your secrets there again.
- The clipboard. What you reveal goes there as before; see [auto-clear](#auto-clear).

Without the question there is no access. Where macOS cannot show it, in a remote session for example, a protected store cannot be used, and there is no fallback. Scripts can use such a store only while you are there to answer.

`himitsu-bako` saves the Enclave's key through an attribute that Apple does not document. Should a future macOS drop it, the protected file could no longer be opened by this program. The backup does not depend on it: `age` alone opens it.

### What was tried

The protection was tried by hand on one Mac with Apple silicon and macOS 26.5.1, with the Nix package and with an archive as the releases have it:

- A first save, a reveal, a migration, a backup and a restore opened with Touch ID, and a reveal with the password. macOS asked once for each command, also in a store with six secrets.
- Cancel, Ctrl-C while macOS asks, and wrong fingers: each time the command ended without access and changed nothing. After the wrong fingers it said that the request was cancelled; its text for a denial was not seen.
- The Nix package, an older build of it and the archive opened the same store.
- Touch ID worked in a terminal window and inside tmux.

On macOS 15 only what needs no person was tried: a key is made, and macOS refuses to use it without asking.

Not tried: a session over SSH, where macOS probably cannot ask; macOS 12 to 14; a wrong password; the file of another Mac or of one that was erased; access after the password of the account was reset; and a power cut. For the last one `himitsu-bako` asks macOS to write each file to the disk itself before it goes on, and this request was checked, not its effect.

## Limitations

`himitsu-bako` is text-only. It reads and writes clipboard text, not images or other binary clipboard content.

It is designed for local personal use. It does not sync secrets between machines or manage remote backups. On macOS, do not migrate a store directory that several machines share: only one of them could open it afterwards.

A Ctrl-C pressed in the first few milliseconds after the command starts, before it has done anything, ends it with status 252 and the line `himitsu-bako: interrupted` instead of silently; a later signal ends it silently, as in 1.1.0, with the rare exceptions that C2 in `docs/contract.md` names.
