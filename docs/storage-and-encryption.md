# Storage and encryption

How Himitsu Bako locates its store, manages its identity, and represents encrypted secrets.

## Storage

By default the tool stores data in:

| Platform | Directory |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/himitsu-bako` if `XDG_CONFIG_HOME` is set, else `~/.config/himitsu-bako`. A relative `XDG_CONFIG_HOME` is an error: `could not resolve user config directory: path in $XDG_CONFIG_HOME is relative`. |
| macOS | `~/Library/Application Support/himitsu-bako` (`XDG_CONFIG_HOME` is not used on macOS) |

Override the location with `SECRET_STORE_DIR`:

```bash
SECRET_STORE_DIR=/path/to/himitsu-bako himitsu-bako
```

## Encryption Files

The store contains:

| Path | Purpose |
| --- | --- |
| `identity.txt` | Local private age identity. Required to decrypt secrets. |
| `recipient.txt` | Public recipient derived from `identity.txt`, written for reference. New and updated secrets are encrypted to the recipient derived from `identity.txt` itself, whatever this file says. |
| `secrets/*.age` | Encrypted secret files. Each file contains the secret name and value after decryption. |

The first time you save a secret, `himitsu-bako` creates a local age identity. `identity.txt` is never modified or replaced afterwards. If `identity.txt` is missing while `secrets/` holds secrets, saving stops instead of creating a new identity that could not decrypt them: restore the identity file, or move the old secret files away to start a new store.

The store format is the same as in 1.1.0: either version reads and writes stores made by the other. Files named `.secret.*.age` that an interrupted 1.1.0 save left behind are still listed as records.
