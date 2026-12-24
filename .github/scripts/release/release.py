"""Reads and fills the GitHub release that a run of the release workflow is for.

  python3 release.py commit  --repo OWNER/NAME --tag vX.Y.Z
      the commit the tag points at
  python3 release.py draft   --repo OWNER/NAME --tag vX.Y.Z
      the id of the tag's draft release, if the archives may be attached to it
  python3 release.py attach  --repo OWNER/NAME --tag vX.Y.Z --id ID --commit SHA --bundle DIR
      attaches the bundle to that draft, downloads it again and compares
  python3 release.py platform OS ARCH
      nothing, or why a release has no archive for this platform

The archives go only into an empty draft that nobody can see yet. A published or immutable release, and
a draft that holds any file, whole or half uploaded, are refused before anything is written, with a list
of what the release holds. When something fails after the first file was sent, the list is given again.
Nothing is ever replaced, removed or published here: the maintainer empties a draft by hand and
publishes it by hand.

GitHub does not find a draft by its tag (it answers 404), only in the list of releases, and lists
drafts only for a token that may write. After that the release is addressed by its id.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

# The platforms of a release. The workflow, the record of components and the documents repeat them; selftest.py
# fails when a copy differs.
PLATFORMS = ("linux-arm64", "linux-x64", "macos-arm64")
RETIRED = {"macos-x64": "a release has no archive for macOS on Intel any more; 2.0.2 is the last release with an archive for it"}


class Refused(Exception):
    pass


# ---------------------------------------------------------------- calculations

def expected_names(tag):
    """The files of a release: an archive for each platform, and their checksums."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise Refused("not a release tag: %r" % tag)
    return ["himitsu-bako-%s-%s.tar.gz" % (tag, p) for p in PLATFORMS] + ["SHA256SUMS"]


def refused_platform(platform):
    """Why a release has no archive for a platform; None when it has one."""
    if platform in PLATFORMS:
        return None
    return RETIRED.get(platform, "a release has no archive for %s, only for %s" % (platform, ", ".join(PLATFORMS)))


def holdings(release):
    lines = ["  %s, %s bytes, %s, %s" % (a["name"], a["size"], a["state"], a.get("digest")) for a in release["assets"]]
    return "it holds:\n" + "\n".join(lines) if lines else "it holds no file"


def only_release(releases, tag):
    matching = [r for r in releases if r["tag_name"] == tag]
    if len(matching) != 1:
        raise Refused("%d releases for %s, exactly one is needed" % (len(matching), tag))
    return matching[0]


def require_fillable(release, tag):
    """The release, when the archives may be attached to it; Refused otherwise."""
    if release["tag_name"] != tag:
        raise Refused("release %s is for %s, not %s" % (release["id"], release["tag_name"], tag))
    if release.get("immutable"):
        raise Refused("the release of %s is immutable; %s" % (tag, holdings(release)))
    if not release["draft"]:
        raise Refused("the release of %s is published; its files are final; %s" % (tag, holdings(release)))
    if release["assets"]:
        raise Refused("the draft of %s is not empty; %s" % (tag, holdings(release)))
    return release


def differences(release, tag, digests):
    """How the files of a release differ from the bundle (name -> SHA-256), as sentences."""
    assets = {a["name"]: a for a in release["assets"]}
    found = ["%s is missing" % n for n in expected_names(tag) if n not in assets]
    found += ["%s does not belong here" % n for n in sorted(set(assets) - set(expected_names(tag)))]
    for name, digest in sorted(digests.items()):
        a = assets.get(name)
        if a and (a["state"] != "uploaded" or a.get("digest") != "sha256:" + digest):
            found.append("%s is %s with %s, the bundle's is sha256:%s" % (name, a["state"], a.get("digest"), digest))
    return found


# ---------------------------------------------------------------- actions

def gh(*args, raw=False):
    p = subprocess.run(["gh", "api", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise Refused("GitHub: %s: %s" % (" ".join(a for a in args if not a.startswith("-")), p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout if raw else json.loads(p.stdout)


def tag_commit(repo, tag):
    ref = gh("repos/%s/git/ref/tags/%s" % (repo, tag))["object"]
    if ref["type"] == "tag":  # an annotated tag names a tag object, which names the commit
        ref = gh("repos/%s/git/tags/%s" % (repo, ref["sha"]))["object"]
    if ref["type"] != "commit":
        raise Refused("%s points at a %s" % (tag, ref["type"]))
    return ref["sha"]


def all_releases(repo):
    pages = gh("--paginate", "--slurp", "repos/%s/releases?per_page=100" % repo)
    return [r for page in pages for r in page]


def bundle_digests(directory, tag):
    names = sorted(os.listdir(directory))
    if names != sorted(expected_names(tag)):
        raise Refused("the bundle holds %s" % ", ".join(names))
    digests = {}
    for name in names:
        with open(os.path.join(directory, name), "rb") as f:
            digests[name] = hashlib.sha256(f.read()).hexdigest()
    return digests


def attach(repo, tag, release_id, commit, directory):
    digests = bundle_digests(directory, tag)
    now = tag_commit(repo, tag)
    if now != commit:
        raise Refused("%s points at %s, the archives were built from %s" % (tag, now, commit))
    where = "repos/%s/releases/%s" % (repo, release_id)
    require_fillable(gh(where), tag)
    try:
        fill_and_compare(repo, tag, where, directory, digests)
    except Refused as e:
        try:
            left = holdings(gh(where))
        except Refused as unknown:
            left = "what it holds now is not known: %s" % unknown
        raise Refused("%s\nThe draft of %s was being filled; %s" % (e, tag, left))
    print("the draft of %s holds the bundle; it is not published" % tag)


def fill_and_compare(repo, tag, where, directory, digests):
    for name in expected_names(tag):
        kind = "application/gzip" if name.endswith(".gz") else "text/plain"
        gh("--method", "POST", "-H", "Content-Type: " + kind, "--input", os.path.join(directory, name),
           "https://uploads.github.com/%s/assets?name=%s" % (where, name))
        print("attached %s" % name, flush=True)
    release = gh(where)
    found = differences(release, tag, digests)
    for a in release["assets"]:
        data = gh("-H", "Accept: application/octet-stream", "repos/%s/releases/assets/%s" % (repo, a["id"]), raw=True)
        got = hashlib.sha256(data).hexdigest()
        print("downloaded again: %s %s" % (got, a["name"]))
        if got != digests.get(a["name"]):
            found.append("%s downloads with sha256 %s, the bundle's is %s" % (a["name"], got, digests.get(a["name"])))
    if found:
        raise Refused("the draft of %s is not the bundle: %s" % (tag, "; ".join(found)))


def main():
    if sys.argv[1:2] == ["platform"] and len(sys.argv) == 4:
        why = refused_platform("-".join(sys.argv[2:]))
        if why:
            print("release: refused: " + why, file=sys.stderr)
        return 1 if why else 0
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("commit", "draft", "attach"))
    ap.add_argument("--repo", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--id")
    ap.add_argument("--commit")
    ap.add_argument("--bundle")
    a = ap.parse_args()
    try:
        expected_names(a.tag)
        if a.command == "commit":
            print(tag_commit(a.repo, a.tag))
        elif a.command == "draft":
            print(require_fillable(only_release(all_releases(a.repo), a.tag), a.tag)["id"])
        else:
            if not (a.id and a.commit and a.bundle):
                ap.error("attach needs --id, --commit and --bundle")
            attach(a.repo, a.tag, a.id, a.commit, a.bundle)
    except Refused as e:
        print("release: refused: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
