# Command reference

## Overview

`himitsu-bako` is a small terminal helper for saving and retrieving text secrets quickly. It reads text from your clipboard, stores it on disk encrypted with [`age`](https://age-encryption.org/), and copies revealed secrets back to your clipboard.

Since version 2.0.0 it is written in Haskell and runs on macOS and Linux. Stores made by 1.1.0 work unchanged; see [CHANGELOG.md](../CHANGELOG.md) for what changed and how to roll back.

## Usage

```
Usage: himitsu-bako [--timeout=N] [-s|-d|-r|name]
```

```bash
himitsu-bako                  # reveal a secret with fzf and copy it to the clipboard
himitsu-bako azure-token      # reveal exact secret name without fzf
himitsu-bako -s               # save current clipboard as an encrypted secret
himitsu-bako -d               # delete a secret with fzf
himitsu-bako -r               # rename a secret with fzf
himitsu-bako --timeout=0 foo  # reveal without auto-clearing the clipboard
```

On macOS there are three more:

```bash
himitsu-bako --backup FILE    # write a backup of the identity, encrypted with a passphrase
himitsu-bako --restore FILE   # restore the identity from such a backup
himitsu-bako --migrate        # protect the identity of an existing store
```

`--timeout=N` must come before the action or the name: arguments after the first name are not read as flags, so `himitsu-bako foo --timeout=0` looks up a secret called `foo`. Help (`--help`) is printed on standard error.

To save, `himitsu-bako -s` asks for a secret name, reads the current clipboard text, encrypts it, and saves it. Saving with an existing name overwrites that secret. Two saves or renames of the same secret at the same time are not locked against each other: the later one wins, and the file is never left damaged.

To reveal, `himitsu-bako` opens `fzf`, where you pick a secret by name, and copies the decrypted value to your clipboard. If you already know the name, pass it directly: `himitsu-bako azure-token`.

Deleting and renaming begin with the same choice in `fzf`. `himitsu-bako -d` then deletes the encrypted file. `himitsu-bako -r` asks for the new name and rewrites the encrypted file with the same secret value under the new name.

## The protected identity (macOS)

The identity is the key to all secrets of a store. On macOS the first save creates it in protected form: only this Mac can open it, and macOS asks for Touch ID or your password once for each command that needs it. Stores made by version 2.0.3 or earlier go on without a question until you migrate them. None of this applies to Linux, which does not have the three commands.

### The first save

Before it creates the identity, the first save asks whether to make a backup:

- `backup` asks for a file name and then lets `age` ask for a passphrase: twice to make the backup and a third time to check it.
- `skip` goes on without one. You can make a backup later.

Anything else ends the command, and nothing was created. The answer has to be typed in a terminal, so a script cannot create a new store on macOS. Once the store exists, `himitsu-bako -s` takes the name of a secret from a pipe as before.

### Backup

```bash
himitsu-bako --backup /Volumes/Stick/himitsu-bako-identity.age
```

The file must not exist yet, and the store directory is refused as its place. Write the whole path or a path from the current directory; in the first save's question `~` is not replaced by your home directory. If you leave the passphrase empty, `age` makes one and shows it in the terminal once.

A backup counts only if the command said `was checked and opens to this identity`. A file without that line, left by a power cut for example, may be incomplete: delete it and make another one.

The backup holds the identity, not the secrets. Copy the store's `secrets/` directory as well; its files are encrypted.

### Restore

On a new Mac, copy the old `secrets/` directory into the new store directory first, then restore the identity:

```bash
mkdir -p ~/Library/Application\ Support/himitsu-bako
cp -R /Volumes/Stick/secrets ~/Library/Application\ Support/himitsu-bako/
himitsu-bako --restore /Volumes/Stick/himitsu-bako-identity.age
```

The last command asks for the backup's passphrase, tries the identity on the secrets that are there, and protects it with the new Mac, for which macOS asks once. If it opens none of them, nothing is changed; if it opens only some, the command says how many it does not open.

A restore never replaces an identity. If the store still has an `identity.enclave` that this Mac cannot open, from the old Mac for example, move that file aside first. Do not delete it before the restored store works.

### Migrate an existing store

```bash
himitsu-bako --migrate
```

It asks for a backup as the first save does, protects the same identity in `identity.enclave`, checks it and then removes `identity.txt` with its comments. The secrets are not touched. Do not migrate a store directory that several machines share: the others could no longer open it.

If the migration is interrupted, run it again. Until then the store may hold both files; the other commands then refuse and name `--migrate`. Nothing is lost in that state.

[Storage and encryption](storage-and-encryption.md) describes the files and the way back to an unprotected identity, and [security and limitations](security-and-limitations.md) what the protection covers.

### When macOS does not open the identity

| The command says | What to do |
| --- | --- |
| `the identity was not opened: the request was cancelled` | Run the command again. This can also follow several wrong fingers; choose the password then. |
| `the identity was not opened: macOS cannot ask for Touch ID or the password in this session` | Run it in a terminal on the Mac itself, as the user who is logged in there. |
| `the identity was not opened: macOS did not authorize it (…)` | Run it again and use the password. |
| `this Mac cannot open "…/identity.enclave"` | The file is from another Mac, or this Mac was erased or repaired since, or the file is damaged. Move the file aside and restore the backup. |
| `the content of "…/identity.enclave" could not be decrypted`, or `is damaged` | Move the file aside and restore the backup. |
| `the store has two identities` | Run `himitsu-bako --migrate`. It finishes an interrupted migration, or says how many secrets each of the two opens. |
| `contains secrets and no identity` | Put the identity file back, or restore the backup. |
| `no secrets saved yet`, although there are some | Check `SECRET_STORE_DIR`, and that the disk with the store is mounted. |

## Versioning

Print the current version with:

```bash
himitsu-bako --version
```

Release notes are in [CHANGELOG.md](../CHANGELOG.md).
