# Smoke checklist (manual, real session)

A short check of himitsu-bako on a real desktop session, with made-up secrets in a throwaway store. Written for
macOS (`pbcopy`, `pbpaste`); on a Linux desktop use `wl-copy`/`wl-paste` or `xclip -selection clipboard -in`/`-out`
in the same places. Your real store is never touched: every command below runs with `SECRET_STORE_DIR` pointing at
a new directory.

Setup, in a terminal:

```bash
export SECRET_STORE_DIR="$(mktemp -d)/store"
HB=himitsu-bako          # or ./result/bin/himitsu-bako from a build
$HB --version            # himitsu-bako 2.0.0
```

Tick each line when it behaves as described.

1. [ ] **Save.** `printf 'smoke-alpha-1' | pbcopy`, then `$HB -s`, type `alpha`, Enter. It prints
   `Creating local age identity at …` and `Saved "alpha".`; `ls "$SECRET_STORE_DIR"` shows `identity.txt`,
   `recipient.txt` and `secrets/`.
2. [ ] **Save a second one and a non-ASCII value.** `printf 'smoke-beta-2' | pbcopy`, `$HB -s`, name `beta`.
   Then `printf 'ひみつ-ü-✓' | pbcopy`, `$HB -s`, name `gamma`.
3. [ ] **Reveal by name, without auto-clear.** `$HB --timeout=0 alpha` prints nothing; `pbpaste` shows
   `smoke-alpha-1`.
4. [ ] **Non-ASCII round trip.** `$HB --timeout=0 gamma`; `pbpaste` shows `ひみつ-ü-✓` exactly.
5. [ ] **Reveal through fzf.** `$HB --timeout=0`, pick `beta`; `pbpaste` shows `smoke-beta-2`.
6. [ ] **Auto-clear.** `$HB --timeout=5 alpha` prints `Clipboard will be cleared in 5s.`; `pbpaste` shows
   `smoke-alpha-1`; after about 10 seconds `pbpaste` shows nothing.
7. [ ] **A changed clipboard is kept.** `$HB --timeout=5 alpha`, then at once `printf 'mine' | pbcopy`; after
   about 10 seconds `pbpaste` still shows `mine`.
8. [ ] **The terminal may close.** `$HB --timeout=10 beta`, close the terminal window at once; in a new terminal,
   after about 15 seconds, `pbpaste` shows nothing.
9. [ ] **Rename through fzf.** `$HB -r`, pick `beta`, type `delta`. It prints `Renamed "beta" to "delta".`;
   `$HB --timeout=0 delta` copies `smoke-beta-2`; `$HB --timeout=0 beta` says `Error: secret "beta" was not found`.
10. [ ] **Delete through fzf.** `$HB -d`, pick `delta`; `$HB --timeout=0 delta` says
    `Error: secret "delta" was not found`.
11. [ ] **No plaintext left behind.** `grep -rl smoke- "$SECRET_STORE_DIR" "${TMPDIR:-/tmp}" 2>/dev/null` lists
    nothing.

Clean up: `rm -rf "$(dirname "$SECRET_STORE_DIR")"` and clear the clipboard.

Note the date, the machine and the result of each line; a line that does not behave as described is a finding.
