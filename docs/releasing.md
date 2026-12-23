# Releasing

How a maintainer turns a commit on `master` into a published release with its four archives. How the archives are
built and checked is in [the packaging notes](../.github/scripts/release/README.md).

Nothing is public until step 5, and until then every step can be repeated. After it the files of the release are
final: nothing is replaced or removed.

## Before

The commit to release declares the new version everywhere. These places carry it: `himitsu-bako.cabal`,
`nix/package.nix` (three times), `versionLine` in `src/HimitsuBako/Core/Error.hs`, `tests/Unit.hs`,
`test/harness/hbh/expect.py`, `test/harness/hbh/catalogue/portonly.py`, `test/harness/allowances.json`,
`test/class-i/packaging.sh`, `test/smoke/check.py`, `docs/smoke-checklist.md`, D10 in `docs/contract.md`, the badge in
`README.md`, and the commands for installing by hand in `docs/installation.md`. `CHANGELOG.md` has a section with the
version as its heading.

```bash
git grep -nF "$(sed -n 's/^version: *//p' himitsu-bako.cabal)"
```

The pull request that brought the commit had a green run of the release workflow, which builds and verifies all four
archives without a tag. The steps below run in a clone of the repository, on `master`, with `gh` signed in as someone
who may write to it. All of them use these three values:

```bash
REPO=shichirouji21/himitsu-bako
TAG=v$(sed -n 's/^version: *//p' himitsu-bako.cabal)
COMMIT=$(git rev-parse HEAD)
```

## 1. Check the commit and tag it

The first command prints the same commit twice; the second prints nothing.

```bash
git fetch origin && git rev-parse HEAD origin/master
git tag --list "$TAG"; git ls-remote origin "refs/tags/$TAG"
```

```bash
git tag -a "$TAG" -m "himitsu-bako $TAG" "$COMMIT"
git push origin "refs/tags/$TAG"
python3 .github/scripts/release/release.py commit --repo "$REPO" --tag "$TAG"
```

The last command asks GitHub and prints the commit again.

## 2. Create the draft release

The notes are the version's section of the changelog.

```bash
awk -v v="## ${TAG#v}" '$0 == v { on = 1; next } /^## / { on = 0 } on' CHANGELOG.md > "/tmp/notes-$TAG.md"
gh release create "$TAG" -R "$REPO" --draft --verify-tag --title "himitsu-bako $TAG" --notes-file "/tmp/notes-$TAG.md"
```

GitHub lists a new draft only after a few seconds.

## 3. Build, verify and attach

```bash
RUN=$(gh workflow run release-binaries.yml -R "$REPO" --ref master -f release_tag="$TAG" -f action=build-and-attach |
  grep -oE '[0-9]+$') && echo "$RUN"
```

This starts the run and prints its number, which GitHub returns to `gh` (tried with 2.108.0). If it prints no number,
check on the repository's Actions page whether the run has started; if it has, set `RUN` to the number at the end of its
address. Do not take the number from `gh run list`: for some seconds the newest run there is still the one before.

It takes about 45 minutes. The run finds the draft first, builds and verifies the four archives, attaches them with
`SHA256SUMS`, downloads them again and compares. Wait for it:

```bash
gh run watch "$RUN" -R "$REPO" --exit-status
```

## 4. Read the draft again

```bash
gh run download "$RUN" -R "$REPO" -n release-bundle -D "/tmp/bundle-$TAG"
cat "/tmp/bundle-$TAG/SHA256SUMS"
gh release view "$TAG" -R "$REPO" --json isDraft,assets --jq '"draft: \(.isDraft)", (.assets[] | "\(.digest) \(.name)")'
python3 .github/scripts/release/release.py commit --repo "$REPO" --tag "$TAG"
```

The draft holds exactly five files, the digests of the four archives are those in `SHA256SUMS`, and the tag still names
the commit. Keep `SHA256SUMS`.

## 5. Publish

```bash
gh release edit "$TAG" -R "$REPO" --draft=false
```

## 6. Verify what is public

```bash
gh workflow run release-binaries.yml -R "$REPO" --ref master -f release_tag="$TAG" -f action=verify-published
```

On each of the four platforms this downloads the archive without credentials by the commands of
[the installation guide](installation.md), checks and runs it, and installs it with mise, with a version and without.
The checksums it prints are those kept in step 4.

By default mise offers a release to a command without a version only 24 hours after its publication. For a younger
release the run lifts that limit for this one command and says `NOT AS WRITTEN` in its log. Whether the README's
command, which names no version, works as a reader types it can be checked a day after step 5, by hand or by
dispatching the same verification again.

## When a step fails

Before step 5 the draft stays unpublished, and what to do depends on why the run failed:

- **A runner or a download host failed**, and the log says so: run the failed jobs again with
  `gh run rerun "$RUN" -R "$REPO" --failed`. Artifacts of the jobs that passed are kept.
- **The upload stopped half-way, or the files differ after the new download.** Write down what the draft holds and, for
  a difference, the file and both digests. Then empty the draft and run the failed job again as above:

  ```bash
  gh release view "$TAG" -R "$REPO" --json assets --jq '.assets[].name' | while read -r name; do
    gh release delete-asset "$TAG" "$name" -R "$REPO" --yes
  done
  ```

- **The workflow or its scripts have a defect.** Correct them on `master`, empty the draft, and dispatch step 3 again. The
  tag stays: the source comes from the tag, the scripts from `master`.
- **A test fails, or something in the tagged tree is wrong.** Do not run it again to get a pass. The tag cannot be
  corrected from `master`: leave this version unpublished and release the correction under the next number.
- **The release is given up.** The README and the installation guide say that releases from this version on carry
  archives. Take that back with a commit on `master`.

After step 5, if step 6 fails:

- **The verification itself has a defect.** Correct it on `master` and dispatch step 6 again.
- **A published archive or a documented command does not work.** Leave the files as they are, correct the README, the
  installation guide and the release notes to say what does not work and where, and fix it in the next version.
