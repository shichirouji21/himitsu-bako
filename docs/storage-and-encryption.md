# Storage and encryption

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

## Encryption files

The store contains:

| Path | Purpose |
| --- | --- |
| `identity.enclave` | macOS: the private age identity, encrypted for this Mac. Required to decrypt secrets. |
| `identity.txt` | The private age identity as plain text, on Linux and in macOS stores that were not migrated. Required to decrypt secrets. |
| `recipient.txt` | Public recipient derived from the identity, written for reference. New and updated secrets are encrypted to the recipient derived from the identity itself, whatever this file says. |
| `secrets/*.age` | Encrypted secret files. Each file contains the secret name and value after decryption. |

The first time you save a secret, `himitsu-bako` creates a local age identity. It is never modified or replaced afterwards; the one command that removes a file of it is `--migrate` on macOS, below. If the identity is missing while `secrets/` holds secrets, saving stops instead of creating a new identity that could not decrypt them: restore the identity file, or move the old secret files away to start a new store.

On Linux, and on macOS with an `identity.txt`, the store format is the same as in 1.1.0: either version reads and writes stores made by the other. Files named `.secret.*.age` that an interrupted 1.1.0 save left behind are still listed as records.

## The protected identity (macOS)

`identity.enclave` holds the same kind of age identity as `identity.txt`, encrypted to a key of the Mac's Secure Enclave. That key never leaves the Enclave in a usable form, and macOS lets a program use it only after Touch ID or your password. Nothing is stored in the Keychain, so there is no second place that could disagree with the store. The secrets themselves are ordinary age files, as on Linux.

| The store has | What happens |
| --- | --- |
| neither identity, and no secrets | The first save creates `identity.enclave`. `--restore` can put a backup there. |
| `identity.txt` only | Everything works as in 2.0.3. `--migrate` protects it. |
| `identity.enclave` only | macOS asks once for each command that opens secrets. |
| both | A migration was interrupted, or an older version created a second identity. Only `--migrate` runs: it finishes the migration, or says how many secrets each identity opens. |
| secrets and no identity | Every command refuses except `--restore`, which accepts a backup that opens at least one of the secrets. |

`--migrate` refuses, without changing anything, when removing `identity.txt` would lose something or would not remove the key: when the file is a link, has a second name (a hard link), or holds another key or a further line. It says which.

A store directory on a file system without hard links, such as exFAT or FAT, cannot get an identity from `himitsu-bako`, on Linux either. A backup can be written there.

### What to back up

Keep two things outside the Mac: a backup of the identity (`himitsu-bako --backup FILE`) and a copy of `secrets/`. Each is useless without the other, and the backup is useless without its passphrase. A copy of `identity.enclave`, in Time Machine for example, opens on the same Mac only, and no longer after that Mac was erased.

The backup is a file that `age` alone opens, on any machine:

```bash
age -d himitsu-bako-identity.age
```

This asks for the passphrase and prints the identity, the content of an `identity.txt`.

### On another machine

On another Mac, copy `secrets/` into its store directory and run `himitsu-bako --restore FILE`. Both Macs then open their own copies. On Linux, copy `secrets/` and decrypt the backup into `identity.txt`, as in the next section but with the store directory of that machine; there is no `identity.enclave` to move aside then.

### Going back to an unprotected identity

You need the backup and `age`, which `brew install age` or your package manager provides (the one inside the Nix package and the archives is not on your `PATH`). The commands stop at the first one that fails and delete nothing:

```bash
cd "${SECRET_STORE_DIR:-$HOME/Library/Application Support/himitsu-bako}" &&
  [ ! -e identity.txt ] &&
  (umask 077 && age -d -o identity.txt ~/himitsu-bako-identity.age) &&
  mv identity.enclave identity.enclave.aside
```

Replace `~/himitsu-bako-identity.age` by the place of your backup. Afterwards the store works with this version, with 2.0.x and with 1.1.0, and the key lies in `identity.txt` as plain text again. Remove `identity.enclave.aside` once a secret has opened.
