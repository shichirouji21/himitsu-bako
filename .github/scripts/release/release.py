"""Reads and fills the GitHub release that a run of the release workflow is for.

  python3 release.py commit  --repo OWNER/NAME --tag vX.Y.Z
      the commit the tag points at
  python3 release.py draft   --repo OWNER/NAME --tag vX.Y.Z
      the id of the tag's draft release, if the archives may be attached to it
  python3 release.py attach  --repo OWNER/NAME --tag vX.Y.Z --id ID --commit SHA --bundle DIR
      attaches the bundle to that draft, downloads it again and compares
  python3 release.py platform OS ARCH
      nothing, or why a release has no archive for this platform

Before a release is public, on a bundle that was downloaded (its archives and SHA256SUMS):

  python3 release.py identities --tag vX.Y.Z --bundle DIR
      the checksum of the program in each archive and the versions of Alpine's packages, one line each
  python3 release.py tested     --tag vX.Y.Z --bundle DIR --tested FILE
      whether each of them is in FILE, which has such lines for what was tested
  python3 release.py receipts   --tag vX.Y.Z --bundle DIR --receipts DIR
      whether the receipts of the notices are of these archives, without a fault, and every control holds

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
import tarfile

# The platforms of a release. The workflow, the record of components and the documents repeat them; selftest.py
# fails when a copy differs.
PLATFORMS = ("linux-arm64", "linux-x64", "macos-arm64")
RETIRED = {"macos-x64": "a release has no archive for macOS on Intel any more; 2.0.2 is the last release with an archive for it"}


class Refused(Exception):
    pass


FEWEST_CONTROLS = 125  # of the notices, for each platform

# ---------------------------------------------------------------- calculations

def untested(lines, tested):
    """What of a bundle's identities is not among the tested ones, as sentences. Several tested values of one kind are several
    forms that were tested."""
    known = {}
    for platform, what, value in tested:
        known.setdefault((platform, what), []).append(value)
    for platform in PLATFORMS:
        if (platform, "program") not in known:
            raise Refused("the list of what was tested says nothing about %s" % platform)
    found = ["%s: %s %s was not tested (tested: %s)" % (p, w, v, ", ".join(known.get((p, w), ["nothing of that name"]))) for p, w, v in lines if v not in known.get((p, w), ())]
    here = {(p, w) for p, w, _ in lines}
    return found + ["%s: %s is not in the archive, and was in the tested one" % k for k in sorted(set(known) - here)]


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


def identities(bundle, tag):
    """[(platform, what, value)] for the archives in a directory."""
    lines = []
    for platform in PLATFORMS:
        with tarfile.open(os.path.join(bundle, "himitsu-bako-%s-%s.tar.gz" % (tag, platform))) as t:
            lines.append((platform, "program", hashlib.sha256(t.extractfile("./libexec/himitsu-bako/himitsu-bako").read()).hexdigest()))
            table = t.extractfile("./licenses/COMPONENTS.tsv").read().decode()
        for name, version, _, origin, _ in (row.split("\t") for row in table.splitlines()):
            if re.match(r"Alpine \S+ \S+", origin):
                lines.append((platform, "alpine " + name, version))
    return sorted(lines)


def receipt_faults(receipts, bundle, tag):
    """What is wrong with the receipts of the notices for the archives in a bundle, as sentences."""
    found = []
    for platform in PLATFORMS:
        def read(name):
            path = os.path.join(receipts, "notice-receipts-" + platform, name + ".json")
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError) as e:
                found.append("%s: %s" % (platform, e))
        archive = "himitsu-bako-%s-%s.tar.gz" % (tag, platform)
        with open(os.path.join(bundle, archive), "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        for name, level in (("archive-only", "archive only"), ("with-build-evidence", "with build evidence"), ("controls", None)):
            r = read(name)
            if r is None:
                continue
            if not r.get("archive") or not r.get("sha256"):
                found.append("%s: %s does not say of which archive it is" % (platform, name))
            elif (r["archive"], r["sha256"]) != (archive, digest):
                found.append("%s: %s is of another archive (%s %s)" % (platform, name, r["archive"], r["sha256"]))
            if r.get("record", {}).get("compared") != "the one that the archive carries":
                found.append("%s: %s went by another record than the archive carries" % (platform, name))
            if not str(r.get("program read from")).startswith("https://"):
                found.append("%s: %s took the program's source from %s, and not from its repository" % (platform, name, r.get("program read from")))
            if level is None:
                controls = r.get("controls", [])
                if len(controls) < FEWEST_CONTROLS:
                    found.append("%s: the receipt has %d controls, at least %d are wanted" % (platform, len(controls), FEWEST_CONTROLS))
                found += ["%s: a control does not hold: %s" % (platform, c.get("control")) for c in controls if c.get("holds") is not True]
                continue
            if r.get("level") != level or r.get("platform") != platform.replace("-", "_"):
                found.append("%s: %s is not of the level %s for this platform" % (platform, name, level))
            elif not r.get("components"):
                found.append("%s: %s names no component" % (platform, name))
            elif r.get("faults") != []:
                found.append("%s: %s has %d faults" % (platform, name, len(r.get("faults") or "?")))
    return found


def main():
    if sys.argv[1:2] == ["platform"] and len(sys.argv) == 4:
        why = refused_platform("-".join(sys.argv[2:]))
        if why:
            print("release: refused: " + why, file=sys.stderr)
        return 1 if why else 0
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("commit", "draft", "attach", "identities", "tested", "receipts"))
    ap.add_argument("--repo")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--id")
    ap.add_argument("--commit")
    ap.add_argument("--bundle")
    ap.add_argument("--tested")
    ap.add_argument("--receipts")
    a = ap.parse_args()
    if not (a.repo if a.command in ("commit", "draft", "attach") else a.bundle) or a.command in ("tested", "receipts") and not getattr(a, a.command):
        ap.error("%s needs more than that" % a.command)
    try:
        expected_names(a.tag)
        if a.command == "identities":
            print("\n".join("\t".join(line) for line in identities(a.bundle, a.tag)))
            return 0
        if a.command == "tested":
            with open(a.tested, encoding="utf-8") as f:
                known = [tuple(line.rstrip("\n").split("\t")) for line in f if line.strip()]
            lines = identities(a.bundle, a.tag)
            found = untested(lines, known)
            print("\n".join("DIFFERS " + x for x in found) or "all %d identities of the bundle were tested" % len(lines))
            return 1 if found else 0
        if a.command == "receipts":
            found = receipt_faults(a.receipts, a.bundle, a.tag)
            print("\n".join("FAULT " + x for x in found) or "the notices of the %d archives were checked against their sources: no fault, and every control holds" % len(PLATFORMS))
            return 1 if found else 0
        if a.command == "commit":
            print(tag_commit(a.repo, a.tag))
        elif a.command == "draft":
            print(require_fillable(only_release(all_releases(a.repo), a.tag), a.tag)["id"])
        else:
            if not (a.id and a.commit and a.bundle):
                ap.error("attach needs --id, --commit and --bundle")
            attach(a.repo, a.tag, a.id, a.commit, a.bundle)
    except (Refused, OSError, KeyError, ValueError) as e:
        print("release: refused: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
