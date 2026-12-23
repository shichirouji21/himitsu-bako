# Security and limitations

Clipboard behavior, secret recovery, and known safety limitations.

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

Keep `identity.txt` private. Anyone with `identity.txt` and your encrypted `secrets/*.age` files can decrypt your secrets.

Back up `identity.txt`. If you lose it, your saved secrets cannot be decrypted or recovered.

`recipient.txt` is not needed for decryption. `himitsu-bako` rewrites it from `identity.txt` when it saves.

A save or rename writes the new file next to the old one, checks that it decrypts to the intended value, and only then moves it into place, so an interrupted or failed save leaves the old secret intact.

## Limitations

`himitsu-bako` is text-only. It reads and writes clipboard text, not images or other binary clipboard content.

It is designed for local personal use. It does not sync secrets between machines or manage remote backups.

A Ctrl-C pressed in the first few milliseconds after the command starts, before it has done anything, ends it with status 252 and the line `himitsu-bako: interrupted` instead of silently; a later signal ends it silently, as in 1.1.0, with the rare exceptions that C2 in `docs/contract.md` names.
