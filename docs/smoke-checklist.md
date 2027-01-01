# Smoke checklist (manual, real session)

A short check of himitsu-bako on a real desktop session, with made-up secrets in a throwaway store, on macOS or a
Linux desktop (Wayland or X11). Your real store is never touched: every command runs with `SECRET_STORE_DIR`
pointing at a new directory, which the setup creates and the clean-up removes.

How to use it:

- Copy each block whole and paste it into the terminal, then press Enter. Copying a block replaces your clipboard;
  that is expected: each block sets the clipboard itself after you paste it, and reads it in the same line.
- Run every block in the same terminal window, the one where you ran the setup. Step 8 opens a second window and
  says when to close it; the first one stays open.
- Where a step says to pick a name, fzf is showing: type the name and press Enter.
- Each block ends by printing `step N done` (the setup prints `OK` or `STOP`). Compare what the block printed with
  what the step expects. A step that does not behave as described is a finding.

## Setup

In a checkout of the version to test, build it first with `nix build`; that makes `./result`. Then, in that
directory:

```bash setup
HB="$PWD/result/bin/himitsu-bako"
HB_SMOKE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hb-smoke.XXXXXX")"
export SECRET_STORE_DIR="$HB_SMOKE_DIR/store"
touch "$HB_SMOKE_DIR/started"
"$HB" --version | grep -qx 'himitsu-bako 2.0.3' && echo 'OK: testing himitsu-bako 2.0.3' || echo 'STOP: this is not himitsu-bako 2.0.3'
```

Expected: `OK: testing himitsu-bako 2.0.3`. If it prints `STOP`, stop here: the binary under test is not 2.0.3
(a `himitsu-bako` installed earlier is not used; only `./result` is). The throwaway directory is made in your
temporary directory, `$TMPDIR` (on macOS a directory of your own under `/var/folders`), or `/tmp` when `TMPDIR` is
not set; its name begins with `hb-smoke.`.

Then choose the clipboard tools once, with the one block for your system. The steps use `hb_copy` and `hb_paste`.

macOS:

```bash tools-macos
hb_copy() { pbcopy; }; hb_paste() { pbpaste; }; echo 'tools: pbcopy and pbpaste'
```

Linux, Wayland session:

```bash tools-wayland
hb_copy() { wl-copy; }; hb_paste() { wl-paste --no-newline 2>/dev/null; }; echo 'tools: wl-copy and wl-paste'
```

Linux, X11 session:

```bash tools-x11
hb_copy() { xclip -selection clipboard -in; }; hb_paste() { xclip -selection clipboard -out 2>/dev/null; }; echo 'tools: xclip'
```

Expected: the `tools:` line. (On Linux, `hb_paste` prints nothing for an empty clipboard instead of the tool's
complaint.)

On macOS one block more. A new store there gets a protected identity, which a script cannot answer for, so these steps
use a store with an `identity.txt`, as older versions make it. The block needs `age-keygen` on your `PATH`
(`brew install age`, for example). The protected identity has steps of its own, after step 11.

```bash store-macos
mkdir -p -m 700 "$SECRET_STORE_DIR/secrets" && age-keygen -o "$SECRET_STORE_DIR/identity.txt" 2>/dev/null && echo 'store: with an identity.txt' || echo 'STOP: no identity.txt was made'
```

Expected: `store: with an identity.txt`.

## Steps

1. **Save.**

   ```bash step-1
   printf 'smoke-alpha-1' | hb_copy && printf 'alpha\n' | "$HB" -s && ls -1 "$SECRET_STORE_DIR" && echo 'step 1 done'
   ```

   Expected: on Linux first `Creating local age identity at …/store/identity.txt`; then on both systems
   `Secret name: Saved "alpha".`, `identity.txt`, `recipient.txt` and `secrets` on lines of their own, and
   `step 1 done`.

2. **Save a second one and a non-ASCII value.**

   ```bash step-2
   printf 'smoke-beta-2' | hb_copy && printf 'beta\n' | "$HB" -s && printf 'ひみつ-ü-✓' | hb_copy && printf 'gamma\n' | "$HB" -s && echo 'step 2 done'
   ```

   Expected: `Secret name: Saved "beta".`, `Secret name: Saved "gamma".`, `step 2 done`.

3. **Reveal by name, without auto-clear.**

   ```bash step-3
   "$HB" --timeout=0 alpha && hb_paste && echo && echo 'step 3 done'
   ```

   Expected: `smoke-alpha-1`, `step 3 done`.

4. **Non-ASCII round trip.**

   ```bash step-4
   "$HB" --timeout=0 gamma && hb_paste && echo && echo 'step 4 done'
   ```

   Expected: `ひみつ-ü-✓` exactly, `step 4 done`.

5. **Reveal through fzf.** Paste, press Enter, then pick `beta`.

   ```bash step-5
   "$HB" --timeout=0 && hb_paste && echo && echo 'step 5 done'
   ```

   Expected: `smoke-beta-2`, `step 5 done`.

6. **Auto-clear.** The block waits 12 seconds by itself.

   ```bash step-6
   "$HB" --timeout=5 alpha && hb_paste && echo && sleep 12 && hb_paste; echo; echo 'step 6 done'
   ```

   Expected: `Clipboard will be cleared in 5s.`, `smoke-alpha-1`, an empty line (the clipboard was cleared),
   `step 6 done`.

7. **A changed clipboard is kept.** The block copies `mine` right after the reveal and waits 12 seconds.

   ```bash step-7
   "$HB" --timeout=5 alpha && printf 'mine' | hb_copy && sleep 12 && hb_paste; echo; echo 'step 7 done'
   ```

   Expected: `Clipboard will be cleared in 5s.`, `mine`, `step 7 done`.

8. **The terminal may close.** In the first window:

   ```bash step-8
   printf 'SECRET_STORE_DIR=%q %q --timeout=10 beta\n' "$SECRET_STORE_DIR" "$HB"; echo 'step 8: within 40 seconds, run the line above in a new window, then close that window'; sleep 60; hb_paste; echo; echo 'step 8 done'
   ```

   It prints one command line that names the store and the binary, then waits a minute. Meanwhile: copy that
   printed line, open a second terminal window, paste it there and press Enter (it prints
   `Clipboard will be cleared in 10s.`), and close the second window at once. Copy nothing else until the first
   window prints `step 8 done`: a copy would change the clipboard, and the cleaner rightly leaves a changed
   clipboard alone.

   Expected, in the first window after the minute: an empty line (the cleaner outlived its window and cleared the
   clipboard), then `step 8 done`.

9. **Rename through fzf.** Paste, press Enter, pick `beta`, then at `New secret name: ` type `delta` and press
   Enter.

   ```bash step-9-rename
   "$HB" -r && echo 'step 9 renamed'
   ```

   Expected: `Renamed "beta" to "delta".`, `step 9 renamed`. Then:

   ```bash step-9-check
   "$HB" --timeout=0 delta && hb_paste && echo; "$HB" --timeout=0 beta; echo 'step 9 done'
   ```

   Expected: `smoke-beta-2`, `Error: secret "beta" was not found`, `step 9 done`.

10. **Delete through fzf.** Paste, press Enter, then pick `delta`.

    ```bash step-10
    "$HB" -d; "$HB" --timeout=0 delta; echo 'step 10 done'
    ```

    Expected: `Deleted "delta".`, `Error: secret "delta" was not found`, `step 10 done`.

11. **No plaintext left behind.** It looks for the made-up values in regular files changed since the setup, in the
    smoke directory and in the temporary directory. Other kinds of files (pipes, sockets) are not opened, so it
    always ends.

    ```bash step-11
    echo 'step 11 list:'; find "$HB_SMOKE_DIR" "${TMPDIR:-/tmp}" -type f -newer "$HB_SMOKE_DIR/started" -exec grep -l 'smoke-' '{}' + 2>/dev/null; echo 'step 11 done'
    ```

    Expected: `step 11 list:` directly followed by `step 11 done`, with no file named between them.

## The protected identity (macOS)

Here macOS asks you, five times in all: use Touch ID in some steps and the password in others. The store is a second one in
the smoke directory. Run the blocks one after another in the same window.

1. **A new store, with a backup.** Type `backup`, then the file name that the block printed, then a passphrase of
   your own three times, then `one`.

   ```bash
   export SECRET_STORE_DIR="$HB_SMOKE_DIR/protected"; echo "file name: $HB_SMOKE_DIR/identity-backup.age"; printf 'smoke-one' | hb_copy; "$HB" -s
   ```

   Expected: one question of macOS, then `Created the protected identity`, `The backup … was checked`, `Saved "one".`

2. **A reveal asks once.**

   ```bash
   "$HB" --timeout=0 one && hb_paste; echo; ls -1 "$SECRET_STORE_DIR"
   ```

   Expected: one question, `smoke-one`, and a list with `identity.enclave` and without `identity.txt`.

3. **Cancel changes nothing.** Click Cancel.

   ```bash
   "$HB" --timeout=0 one
   ```

   Expected: `Error: the identity was not opened: the request was cancelled`.

4. **Restore.** Type the passphrase of step 1.

   ```bash
   mv "$SECRET_STORE_DIR/identity.enclave" "$HB_SMOKE_DIR/old.enclave"; "$HB" --restore "$HB_SMOKE_DIR/identity-backup.age"
   ```

   Expected: one question, then `Restored the identity as`.

5. **Migrate the first store.** Type `skip`.

   ```bash
   export SECRET_STORE_DIR="$HB_SMOKE_DIR/store"; "$HB" --migrate; ls -1 "$SECRET_STORE_DIR"
   ```

   Expected: one question, then `The identity is now protected`, and a list without `identity.txt`.

## Clean up

In the first window, the one where you ran the setup:

```bash cleanup
printf '' | hb_copy; rm -rf "${HB_SMOKE_DIR:?is not set in this terminal: nothing was removed}" && echo 'removed the smoke directory'
```

Expected: `removed the smoke directory`. It removes only the directory the setup created. In a terminal without
that directory's name it removes nothing and says `HB_SMOKE_DIR: is not set in this terminal: nothing was removed`.

Note the date, the machine and the result of each step.
