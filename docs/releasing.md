# Releasing

How a maintainer turns a commit on `master` into a published release with its three archives. How the archives are
built and checked is in [the packaging notes](../.github/scripts/release/README.md).

Until step 6 only the tag is public, and steps 2 to 5 can be repeated. After it the files of the release are final: nothing is
replaced or removed.

## Before

The commit to release declares the new version everywhere. `version.py` lists the places, the documented commands and
the changelog among them, and fails when one was forgotten or when the version before it still stands somewhere else.
The release workflow runs it before it builds anything.

The pull request that brought the commit had a green run of the release workflow, which builds and verifies the three
archives without a tag. Its hand-over has `tested.tsv`: the checksum of the program in every archive that was tested, and
the versions of Alpine's packages in the accepted ones. (`release.py identities` prints such lines for a set of archives.)

No hosted machine can answer macOS's question for Touch ID or the password. When the protected identity has changed since
the last release, its section of [the smoke checklist](smoke-checklist.md) is done by hand on a Mac first, with the
program of the commit.

The steps below run in a fresh clone of the repository, on `master`, with `gh` signed in as someone who may write to it. All
of them use these values. `KEEP` is a directory that nothing clears: what the release is compared with later stays there. In a
new terminal, start with this block again; `RUN` is then the run of step 3.

```bash
REPO=shichirouji21/himitsu-bako &&
  TAG=v$(sed -n 's/^version: *//p' himitsu-bako.cabal) &&
  COMMIT=$(git rev-parse HEAD) &&
  KEEP=~/himitsu-bako-releases/$TAG &&
  mkdir -p "$KEEP" &&
  { RUN=$(cat "$KEEP/run" 2> /dev/null) || echo "$TAG, no run yet"; }
```

Put `tested.tsv` into that directory.

Each block below stops at the first command that fails. A block that stopped has not done its step.

## 1. Check the commit and tag it

This prints the same commit twice, which must be the accepted one. Then it says that the version is the same everywhere, that
no control failed, and last that the tag is free.

```bash
git fetch origin && git rev-parse HEAD origin/master &&
  [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/master)" ] &&
  python3 .github/scripts/release/version.py &&
  python3 -I -B .github/scripts/release/selftest.py > "$KEEP/selftest" && tail -n 1 "$KEEP/selftest" &&
  { git tag --list "$TAG" && git ls-remote origin "refs/tags/$TAG"; } > "$KEEP/tags" &&
  [ ! -s "$KEEP/tags" ] && echo "$TAG is free"
```

```bash
git tag -a "$TAG" -m "himitsu-bako $TAG" "$COMMIT" &&
  git push origin "refs/tags/$TAG" &&
  python3 .github/scripts/release/release.py commit --repo "$REPO" --tag "$TAG"
```

The last command asks GitHub and prints the commit again.

## 2. Create the draft release

The notes are the version's section of the changelog.

```bash
awk -v v="## ${TAG#v}" '$0 == v { on = 1; next } /^## / { on = 0 } on' CHANGELOG.md > "$KEEP/notes.md" &&
  [ -s "$KEEP/notes.md" ] &&
  gh release create "$TAG" -R "$REPO" --draft --verify-tag --title "himitsu-bako $TAG" --notes-file "$KEEP/notes.md"
```

GitHub lists a new draft only after a few seconds.

## 3. Build, verify and attach

```bash
rm -f "$KEEP/run" &&
  RUN=$(gh workflow run release-binaries.yml -R "$REPO" --ref master -f release_tag="$TAG" -f action=build-and-attach |
    grep -oE '[0-9]+$') && echo "$RUN" | tee "$KEEP/run"
```

This starts the run and prints its number, which GitHub returns to `gh` (tried with 2.108.0). If it prints no number,
check on the repository's Actions page whether the run has started. If it has, write the number at the end of its address into
the file `run` in `KEEP` and start with the first block of this page again. Do not take the number from `gh run list`: for some
seconds the newest run there is still the one before.

It takes 30 to 45 minutes. The run finds the draft first, builds and verifies the three archives, attaches them with
`SHA256SUMS`, downloads them again and compares. Wait for it:

```bash
gh run watch "${RUN:?no run}" -R "$REPO" --exit-status
```

If this command breaks off, for example with a network error, start it again; the run goes on without it. What counts is the
result that GitHub shows for the run.

## 4. Compare what was built with what was tested

This downloads what the run built and what it found out about the notices. The files of each run lie in a directory with its
number, so they cannot be mixed up with another run's:

```bash
mkdir "$KEEP/${RUN:?no run}" &&
  gh run download "$RUN" -R "$REPO" -n release-bundle -D "$KEEP/$RUN/bundle" &&
  gh run download "$RUN" -R "$REPO" -p 'notice-receipts-*' -D "$KEEP/$RUN/receipts" &&
  (cd "$KEEP/$RUN/bundle" && shasum -a 256 -c SHA256SUMS) &&
  python3 .github/scripts/release/release.py receipts --tag "$TAG" --bundle "$KEEP/$RUN/bundle" --receipts "$KEEP/$RUN/receipts" &&
  python3 .github/scripts/release/release.py tested --tag "$TAG" --bundle "$KEEP/$RUN/bundle" --tested "$KEEP/tested.tsv"
```

If it says that the directory exists, you have looked at this run before. Rename the directory to do it again.

The first check says `OK` three times. The second says that the notices of these three archives were compared with their
projects' own sources without a fault and that every planted fault was found. It accepts only receipts of these archives.

The third says that each program is one that was tested and that Alpine's packages have the versions of the accepted archives.
An archive's own checksum always differs from the candidate's, because it names another run. The program's does not have to: the
builds repeat it, on Linux x86-64 in one of two forms. When the command says `DIFFERS`, stop:

- **A program that was not tested** is neither broken nor fine by that alone. The run has tested it once. Whether that is enough,
  or its difference has to be explained first, is the maintainer's decision, written down with both checksums.
- **Another version of an Alpine package**, or a package that is new or gone: Alpine's packages are not pinned. The run has
  checked the notices and the sources of the new version. For a library with works of other projects inside it, which the
  record of components names, or for a new package, nobody has read the new source: that is done before the release goes on.

## 5. Read the draft again

```bash
gh release view "$TAG" -R "$REPO" --json isDraft,assets \
  --jq '"draft: \(.isDraft)", (.assets[] | "\(.digest | ltrimstr("sha256:"))  \(.name)")' > "$KEEP/${RUN:?no run}/draft" &&
  cat "$KEEP/$RUN/draft" &&
  { echo "draft: true" && (cd "$KEEP/$RUN/bundle" && shasum -a 256 ./* | sed 's|  \./|  |'); } > "$KEEP/$RUN/expected" &&
  diff <(sort "$KEEP/$RUN/expected") <(sort "$KEEP/$RUN/draft") && echo "the draft has the files of the run" &&
  python3 .github/scripts/release/release.py commit --repo "$REPO" --tag "$TAG"
```

It is a draft and holds exactly four files, the three archives and `SHA256SUMS` of the run, and the tag still names the commit.

## 6. Publish

```bash
gh release edit "$TAG" -R "$REPO" --draft=false &&
  gh release view "$TAG" -R "$REPO" --json isDraft,publishedAt,url &&
  gh api "repos/$REPO/releases/latest" --jq .tag_name
```

GitHub shows the release as published, and it is now the latest one: the last command prints the tag.

## 7. Verify what is public

The public files, downloaded without credentials, against the checksums kept in step 4:

```bash
PUBLIC=$(mktemp -d "$KEEP/public.XXXXXX") &&
  (cd "$PUBLIC" && KEPT=$KEEP/${RUN:?no run}/bundle/SHA256SUMS && [ -s "$KEPT" ] &&
    for file in SHA256SUMS $(awk '{ print $2 }' "$KEPT"); do
      curl -fsSLO "https://github.com/$REPO/releases/download/$TAG/$file" || exit 1
    done &&
    cmp SHA256SUMS "$KEPT" && shasum -a 256 -c "$KEPT") && echo "the public files are the kept ones"
```

Then the documented installation, on each platform:

```bash
CHECK=$(gh workflow run release-binaries.yml -R "$REPO" --ref master -f release_tag="$TAG" -f action=verify-published |
  grep -oE '[0-9]+$') && echo "$CHECK" | tee "$KEEP/verification" &&
  gh run watch "$CHECK" -R "$REPO" --exit-status
```

On each of the three platforms this downloads the archive without credentials by the commands of
[the installation guide](installation.md), checks and runs it, and installs it with mise, with a version and without.

By default mise offers a release to a command without a version only 24 hours after its publication. For a younger
release the run lifts that limit for this one command and says `NOT AS WRITTEN` in its log: it shows which release and which
archive mise takes, not that the README's command works as a reader types it. To check that, dispatch the same verification
again a day after step 6. Its log then says how old the release is and has no `NOT AS WRITTEN`.

## When a step fails

Before step 6 the draft stays unpublished, and what to do depends on why the run failed:

- **A runner or a download host failed**, and the log says so: run the failed jobs again with
  `gh run rerun "$RUN" -R "$REPO" --failed`. Artifacts of the jobs that passed are kept.
- **The draft is not empty**, and the run says so before it builds anything, or **the upload stopped half-way, or the files differ
  after the new download.** Write down what the draft holds and, for a difference, the file and both digests. Then empty the
  draft and run the failed job again as above. The block does nothing to a release that is public:

  ```bash
  [ "$(gh release view "$TAG" -R "$REPO" --json isDraft --jq .isDraft)" = true ] &&
    gh release view "$TAG" -R "$REPO" --json assets --jq '.assets[].name' | while read -r name; do
      gh release delete-asset "$TAG" "$name" -R "$REPO" --yes
    done
  ```

- **The check of the notices fails.** Read the source that it names again. A record or a pin is never changed to what the
  archive has. When the archive is wrong, or the record, the correction is a new version.
- **The workflow or its scripts have a defect.** Correct them on `master`, update the clone, empty the draft, and dispatch step 3
  again. The tag stays: the source comes from the tag, the scripts from `master`. The new run has a number and a directory of its
  own; do steps 4 and 5 again for it.
- **A test fails, or something in the tagged tree is wrong.** Do not run it again to get a pass. The tag cannot be
  corrected from `master`: leave this version unpublished and release the correction under the next number.
- **The release is given up.** The README's badge, the installation guide, its section on Intel Macs and the changelog speak of
  this version as released. Take that back with a commit on `master`.

After step 6, if step 7 fails:

- **The verification itself has a defect.** Correct it on `master` and dispatch step 7 again.
- **A published archive or a documented command does not work.** Leave the files as they are, correct the README, the
  installation guide and the release notes to say what does not work and where, and fix it in the next version.
- **A public file is not the kept one.** Publish nothing else, change nothing, and find out who wrote it.
