"""Fetches the sources that the record of components names, and lets through only what is authentic.

Every function gives file contents, or raises Unauthentic: a checksum, the hash of a module or a commit that is
not the wanted one, a file that cannot be fetched. notices.py and provenance.py both use this and nothing else in
common that decides which text belongs to which component. Each has a directory of its own for what it fetched; a file
that is there already is checked again before it is used."""

import base64
import fcntl
import hashlib
import io
import os
import re
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
# The public proxy that serves the archives of modules. What it sends is checked against the executables' own record.
MODULE_PROXY = "https://proxy.golang.org"


class Unauthentic(ValueError):
    pass


def pins(path=os.path.join(HERE, "pins.sh")):
    """The simple assignments of pins.sh."""
    with open(path, encoding="utf-8") as f:
        return {k: v.strip("'") for k, v in re.findall(r"^([A-Za-z0-9_]+)=('[^'\n]*'|[^\s'\"]+)$", f.read(), re.M)}


def digest(data, algorithm="sha256"):
    return hashlib.new(algorithm, data).hexdigest()


def download(url, tries=4):
    """The bytes behind an address. What a server or the network may answer differently a moment later is asked again."""
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8"}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (408, 429, 500, 502, 503, 504) or n == tries - 1:
                raise Unauthentic("cannot fetch %s: HTTP %d" % (url, e.code))
        except OSError as e:
            if n == tries - 1:
                raise Unauthentic("cannot fetch %s: %s" % (url, e))
        time.sleep(5 * (n + 1))


def fetch(cache, name, urls, want, algorithm="sha256"):
    """A file by its checksum, from the first address (separated by spaces) that has it."""
    path, wrong = os.path.join(cache, name), []
    if os.path.isfile(path):
        with open(path, "rb") as f:
            data = f.read()
        if digest(data, algorithm) == want:
            return data
    for url in urls.split():
        try:
            data = download(url)
        except Unauthentic as e:
            wrong.append(str(e))
            continue
        if digest(data, algorithm) == want:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            return data
        wrong.append("%s has %s %s, wanted %s" % (url, algorithm, digest(data, algorithm), want))
    raise Unauthentic("%s is not authentic: %s" % (name, "; ".join(wrong) or "no address"))


def kept_as(cache, url):
    """Where a repository is kept. The name shows the address, and the digest keeps two apart that differ in a sign only."""
    return os.path.join(cache, "git", "%s-%s" % (re.sub(r"\W+", "-", url).strip("-"), digest(url.encode())[:12]))


def git(cache, url, commit, path=""):
    """{path: bytes} of a repository's tree at a commit, or of one directory in it. Git names every object by its hash and
    checks what it gets, so a tree reached from the commit is the commit's."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Unauthentic("%s: not a commit: %r" % (url, commit))
    local = os.path.isdir(url)
    url = os.path.abspath(url) if local else url
    repo = kept_as(cache, url)
    os.makedirs(os.path.dirname(repo), exist_ok=True)
    # Several checks may share a directory: one at a time reads or fills a repository in it.
    with open(repo + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _git(repo, url, local, commit, path)


def _git(repo, url, local, commit, path):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")

    def run(*args):
        return subprocess.run(["git", "-C", repo, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def need(things, *how):
        """Has the objects in the repository, those fetched that are not there."""
        things = [t for t in things if run("cat-file", "-e", t).returncode]
        if not things:
            return
        for n in range(1 if local else 4):
            p = run("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", *how, "origin", *things)
            if p.returncode == 0:
                return
            said = p.stderr.decode("utf-8", "replace").strip()
            if not re.search(r"(?i)could not resolve|connect|timed? ?out|early eof|hung up|reset|HTTP (?:408|429|5\d\d)|error: 5\d\d", said):
                break  # another attempt would be answered the same
            time.sleep(5 * (n + 1))
        raise Unauthentic("%s has no %s: %s" % (url, things[0], said[-300:]))

    if os.path.isdir(repo):
        # What was kept is checked again: that each object has the content that its name is the hash of.
        p = run("fsck", "--no-dangling", "--no-progress")
        if p.returncode:
            raise Unauthentic("the kept copy of %s is damaged, remove %s: %s" % (url, repo, p.stderr.decode("utf-8", "replace").strip()[-300:]))
    else:
        # Made under another name first: one that was interrupted is no repository.
        new = tempfile.mkdtemp(prefix=".new-", dir=os.path.dirname(repo))
        for args in (("init", "--quiet", "--bare"), ("config", "remote.origin.url", url), ("config", "remote.origin.promisor", "true"), ("config", "fetch.fsckObjects", "true")):
            subprocess.run(["git", "-C", new, *args], stdout=subprocess.DEVNULL, env=env, check=True)
        os.rename(new, repo)
    tree = commit
    if not path or local:
        need([commit], "--depth=1")
        tree = "%s:%s" % (commit, path) if path else commit
    else:
        # Of a large repository only one directory is wanted: from the commit down, one tree at a time.
        need([commit], "--depth=1", "--filter=tree:0")
        tree = re.match(r"tree ([0-9a-f]{40})\n", run("cat-file", "commit", commit).stdout.decode("utf-8", "replace"))[1]
        for n, part in enumerate(path.split("/")):
            need([tree], "--filter=tree:0")
            entry = re.search(r"^040000 tree ([0-9a-f]{40})\t%s$" % re.escape(part), run("ls-tree", tree).stdout.decode("utf-8", "replace"), re.M)
            if not entry:
                raise Unauthentic("%s at %s has no %s" % (url, commit, path))
            tree = entry[1]
        # The directory with all that is in it.
        need([tree])
        need(re.findall(r"^\d+ blob ([0-9a-f]{40})\t", run("ls-tree", "-r", tree).stdout.decode("utf-8", "replace"), re.M))
    p = run("archive", "--format=tar", tree)
    if p.returncode:
        raise Unauthentic("%s at %s has no %s: %s" % (url, commit, path or "tree", p.stderr.decode("utf-8", "replace").strip()[-300:]))
    return tar(p.stdout, strip=0)


def tar(data, wanted=lambda name: True, strip=1):
    """{path: bytes} of the files in a tar archive, compressed or not, without its topmost directory. A hard link or a
    symbolic link inside the archive counts as the file that it leads to."""
    found = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        for m in t:
            name = m.name[2:] if m.name.startswith("./") else m.name
            name = name.split("/", strip)[-1] if name.count("/") >= strip else ""
            if name and (m.isfile() or m.islnk() or m.issym()) and wanted(name):
                try:
                    found[name] = t.extractfile(m).read()
                except (KeyError, AttributeError):
                    pass  # a link that leads nowhere in the archive
    return found


def module(cache, path, version, want):
    """{path: bytes} of a module's archive, by the hash that an executable records for it: a SHA-256 over the sorted list of
    each file's SHA-256 and name."""
    escape = lambda s: re.sub("[A-Z]", lambda m: "!" + m.group(0).lower(), s)  # noqa: E731
    name = "modules/%s@%s.zip" % (path.replace("/", "_"), version)
    kept, got = os.path.join(cache, name), "no archive"
    for data in ([open(kept, "rb").read()] if os.path.isfile(kept) else []) + [None]:
        data = data or download("%s/%s/@v/%s.zip" % (MODULE_PROXY, escape(path), escape(version)))
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
        except zipfile.BadZipFile:
            continue
        listing = "".join("%s  %s\n" % (digest(files[n]), n) for n in sorted(files))
        got = "h1:" + base64.b64encode(hashlib.sha256(listing.encode()).digest()).decode()
        top = "%s@%s/" % (path, version)
        if got == want and all(n.startswith(top) for n in files):
            os.makedirs(os.path.dirname(kept), exist_ok=True)
            with open(kept, "wb") as f:
                f.write(data)
            return {n[len(top):]: b for n, b in files.items()}
    raise Unauthentic("the archive of %s %s is not the one that the executable records (%s, wanted %s)" % (path, version, got, want))


class Shelf:
    """The sources that the record names, each fetched when it is first asked for. files() gives {path: bytes}; identity has, by
    the same name, what authenticated it."""

    GMP, FFI = "libraries/ghc-bignum/gmp/gmp-tarballs/", "libffi-tarballs/"

    def __init__(self, cache, table, pinned=None):
        self.cache, self.table, self.pins = cache, table, pinned or pins()
        self.got, self.identity = {}, {}

    def files(self, name):
        if name not in self.got:
            if name in ("ghc", "ghc-gmp", "ghc-libffi", "ghc-gmp-carried"):
                self._ghc()
            else:
                self.got[name] = self._one(name)
        return self.got[name]

    def recorded(self, name, record, module=None):
        """The source of an upstream executable's own project, or of one of its modules, as its record names it."""
        key = name if module is None else "%s:%s@%s" % (name, module[0], module[1])
        if key not in self.got:
            if module is None:
                commit = record["settings"].get("vcs.revision", "")
                self.identity[key] = "commit " + commit
                self.got[key] = git(self.cache, self.table[name]["url"], commit)
            else:
                self.identity[key] = module[2]
                self.got[key] = sources_module(self.cache, *module)
        return self.got[key]

    def _one(self, name):
        entry = self.table[name]
        if "sha256" in entry:
            first = entry["url"].split()[0]
            data = fetch(self.cache, "%s-%s" % (name, os.path.basename(first)), entry["url"], entry["sha256"])
            self.identity[name] = "sha256 " + entry["sha256"]
            return tar(data) if ".tar." in first else {os.path.basename(first): data}
        want = self.pins[entry["pin"]]
        if entry["pin"].endswith("_COMMIT"):
            self.identity[name] = "commit " + want
            return git(self.cache, self.pins[entry["pin"].replace("_COMMIT", "_GIT")], want)
        url = self.pins[entry["pin"].replace("_SHA256", "_URL")]
        self.identity[name] = "sha256 " + want
        return tar(fetch(self.cache, os.path.basename(url), "%s %s/%s" % (url, self.pins["XORG_MIRROR"], os.path.basename(url)), want))

    def _ghc(self):
        """GHC's source release: its libraries and runtime system without their tests, and the GMP and the libffi in it."""
        p, gmp, ffi = self.pins, self.GMP, self.FFI
        whole = fetch(self.cache, p["GHC_SOURCE_ASSET"], "%s/%s" % (p["GHC_URL_BASE"], p["GHC_SOURCE_ASSET"]), p["GHC_SOURCE_SHA256"])
        tree = tar(whole, lambda n: "/" not in n or n.startswith(("rts/", "libraries/", ffi)))
        self.got["ghc"] = {n: b for n, b in tree.items() if not n.startswith((gmp, ffi))}
        self.got["ghc-gmp-carried"] = {n[len(gmp):]: b for n, b in tree.items() if n.startswith(gmp)}
        self.got["ghc-gmp"] = tar(next(b for n, b in tree.items() if n.startswith(gmp + "gmp-") and ".tar." in n))
        self.got["ghc-libffi"] = tar(next(b for n, b in tree.items() if n.startswith(ffi + "libffi-") and ".tar." in n))
        self.identity.update(dict.fromkeys(("ghc", "ghc-gmp", "ghc-libffi", "ghc-gmp-carried"), "sha256 " + p["GHC_SOURCE_SHA256"]))


sources_module = module
