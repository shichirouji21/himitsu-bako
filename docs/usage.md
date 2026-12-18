# Command reference

Command behavior, examples, compatibility, and version information.

## Overview

Encrypted clipboard-backed secret storage using [`age`](https://age-encryption.org/).

`himitsu-bako` is a small terminal helper for saving and retrieving text secrets quickly. It reads text from your clipboard, stores it encrypted on disk, and copies revealed secrets back to your clipboard.

Version 2.0.0 is written in Haskell and runs on macOS and Linux. Stores made by 1.1.0 work unchanged; see [CHANGELOG.md](../CHANGELOG.md) for what changed and how to roll back.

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

`--timeout=N` must come before the action or the name: arguments after the first name are not read as flags, so `himitsu-bako foo --timeout=0` looks up a secret called `foo`. Help (`--help`) is printed on standard error.

Save flow: `himitsu-bako -s` asks for a secret name, reads the current clipboard text, encrypts it, and saves it. Saving with an existing name overwrites that secret. Two saves or renames of the same secret at the same time are not locked against each other: the later one wins, and the file is never left damaged.

Reveal flow: `himitsu-bako` opens `fzf`, lets you pick a secret by name, and copies the decrypted value to your clipboard. If you already know the name, pass it directly: `himitsu-bako azure-token`.

Delete flow: `himitsu-bako -d` opens `fzf`, lets you pick a secret by name, and deletes the encrypted file.

Rename flow: `himitsu-bako -r` opens `fzf`, lets you pick a secret by name, asks for the new name, and rewrites the encrypted file with the same secret value under the new name.

## Versioning

Print the current version with:

```bash
himitsu-bako --version
```

Release notes are tracked in [CHANGELOG.md](../CHANGELOG.md).
