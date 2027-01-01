"""Run E2 on each plant and require the rule named in its first line
(`-- expect: <rule>`); the conditional Cabal file must be refused too, and so
must each fault that EDITS plants in a copy of the real Cabal file, native
source and binding, which are accepted as they are; the
product profile must accept the clean support modules (a core module per
secret seed, the platform module, a unit-test module); E2 given no module
must fail, and so must this script when it finds no plant.

Each plant is checked with the support modules that declare the secret seeds
(support/Secret.hs, support/Identity.hs, support/Enclave.hs), unless its second line names others
(`-- support: Identity.hs`, names in support/, none after the colon for
none). Checks run inside plants/ (the clean run inside plants/support/) with
relative paths, so plants/tests/*.hs and support/tests/*.hs are classified as
the repository's tests/*.hs are."""

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check.py")
PROFILE = os.path.join(HERE, "product-profile.json")
PLANTS = os.path.join(HERE, "plants")
SUPPORT = os.path.join(PLANTS, "support")
SEEDS = ["support/Secret.hs", "support/Identity.hs", "support/Enclave.hs"]


def run(cwd, *args):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, PROFILE] + list(args), cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={})
    return p.returncode, p.stdout.decode()


# Faults planted in the real Cabal file, native source and binding: (name, rule, file, text, text in its place).
CABAL, NATIVE, BINDING, OTHER = ("himitsu-bako.cabal", "cbits/enclave.m", "platform/macos/HimitsuBako/Shell/Enclave.hs",
                                 "platform/linux/HimitsuBako/Shell/Store.hs")
STORE = "platform/macos/HimitsuBako/Shell/Store.hs"
ENDING = "    return fcntl(descriptor, F_FULLFSYNC) == -1 ? errno : 0;"
EDITS = [
    ("the product's own native part", None, NATIVE, "", ""),
    ("one more framework", "platform", CABAL, "LocalAuthentication Security", "LocalAuthentication Network Security"),
    ("a second native file in the Cabal file", "platform", CABAL, "cbits/enclave.m", "cbits/enclave.m cbits/more.c"),
    ("a native file built on Linux", "foreign", CABAL, "    hs-source-dirs:  platform/linux", "    hs-source-dirs:  platform/linux\n    c-sources: cbits/enclave.c"),
    ("a native file built everywhere", "foreign", CABAL, "  -- HimitsuBako.Shell.Store has", "  c-sources: cbits/more.c\n  -- HimitsuBako.Shell.Store has"),
    ("a library beside the frameworks", "foreign", CABAL, "  -- HimitsuBako.Shell.Store has", "  extra-libraries: ssl\n  -- HimitsuBako.Shell.Store has"),
    ("an option for the linker", "foreign", CABAL, "-rtsopts=ignoreAll", "-rtsopts=ignoreAll -optl-Wl,-undefined,dynamic_lookup"),
    ("a definition for the C compiler", "platform", CABAL, "-fobjc-arc", "-fobjc-arc -DHB_TEST"),
    ("a flag that builds another form", "flag", CABAL, "common shared", "flag substitute\n  default: False\n\ncommon shared"),
    ("a second condition", "platform", CABAL, "executable himitsu-bako", "executable himitsu-bako\n  if os(linux)\n    ghc-options: -O0"),
    ("a second native file in the directory", "file", "cbits/more.m", None, "int more(void) { return 0; }\n"),
    ("a log in the native part", "word", NATIVE, ENDING, '    NSLog(@"%d", descriptor);\n' + ENDING),
    ("a file written in the native part", "word", NATIVE, "        CFRelease(out);", "        [(__bridge NSData *)out writeToFile:shown atomically:YES];\n        CFRelease(out);"),
    ("the environment read in the native part", "word", NATIVE, ENDING, '    if (getenv("HB_TEST")) return 0;\n' + ENDING),
    ("a second function that runs before main", "once", NATIVE, ENDING, ENDING.replace("    return", "    __attribute__((constructor)) static int again;\n    return")),
    ("a key that needs no user", "word", NATIVE, "kSecAccessControlPrivateKeyUsage | kSecAccessControlUserPresence", "kSecAccessControlPrivateKeyUsage"),
    ("a condition of the preprocessor in the native part", "directive", NATIVE, ENDING, "#ifdef OK\n" + ENDING + "\n#endif"),
    ("a header more", "headers", NATIVE, "#include <errno.h>", "#include <errno.h>\n#include <stdio.h>"),
    ("a second foreign declaration beside the three", "foreign", BINDING, "-- | Whether macOS may", 'foreign import ccall safe "getpid" c_pid :: IO CInt\n\n-- | Whether macOS may'),
    ("the call that asks, used in a second function", "foreign", BINDING, "room = 4096", "room = 4096\n\nother = c_unwrap"),
    ("a foreign declaration in the Linux form", "foreign", OTHER, "-- | For reveal, rename and delete.", 'foreign import ccall safe "hb_full_sync" c_fullSync :: CInt -> IO CInt\n\n-- | For reveal, rename and delete.'),
    ("a plaintext identity published on macOS", "only-in", STORE, "  , publishProtected\n", "  , publishIdentity\n  , publishProtected\n"),
    ("the same under another name", "only-in", STORE, "refuse st = failWith", "plainly = publishIdentity\n\nrefuse st = failWith"),
    ("a second module that asks the user", "only-in", "src/HimitsuBako/App.hs", "data Ending = Done", "ask = unseal MayAsk\n\ndata Ending = Done"),
    ("a command that removes the plaintext identity itself", "only-in", "src/HimitsuBako/App.hs", "data Ending = Done", "gone st = removeFile (identityFile st)\n\ndata Ending = Done"),
    ("the store's path as it was given", "only-in", STORE, "syncFully (storeRoot st) `orFail` notConfirmed", "syncFully (storeDir st) `orFail` notConfirmed"),
    ("a removal by name in the store module", "only-in", STORE, "  , removeMade\n", "  , removeMade\n  , removeTemp\n"),
    ("a file opened in the store module", "external-import", STORE, "import System.Posix.Terminal (", "import System.Posix.IO (openFd)\nimport System.Posix.Terminal ("),
    ("a process started in the store module", "external-import", STORE, "import System.Posix.Terminal (", "import System.Process (callProcess)\nimport System.Posix.Terminal ("),
    ("the environment read in the store module", "external-import", STORE, "import System.Posix.Terminal (", "import System.Environment (lookupEnv)\nimport System.Posix.Terminal ("),
    ("a sealed key that can be shown", "secret-show", "src/HimitsuBako/Core/Enclave.hs", "  , sealedBytes :: ByteString\n  }\n  deriving (Eq)", "  , sealedBytes :: ByteString\n  }\n  deriving (Eq, Show)"),
    ("text written by the binding", "prelude-capability", BINDING, "syncFully (Fd fd) = do", 'syncFully (Fd fd) = do\n  putStrLn "x"'),
    ("a command that forbids the question", "question", "src/HimitsuBako/App.hs", "data Ending = Done", "silently = MustNotAsk\n\ndata Ending = Done"),
]


def edited_plants():
    """Each fault of EDITS in a copy of the product, checked as the product is: [(name, rule, exit status, output)]."""
    root, results = os.path.dirname(os.path.dirname(HERE)), []
    for name, want, path, old, new in EDITS:
        with tempfile.TemporaryDirectory() as tmp:
            for part in ("src", "app", "tests", "platform", "cbits"):
                shutil.copytree(os.path.join(root, part), os.path.join(tmp, part), copy_function=shutil.copyfile)
                for d, _, _ in os.walk(os.path.join(tmp, part)):
                    os.chmod(d, 0o755)
            shutil.copyfile(os.path.join(root, CABAL), os.path.join(tmp, CABAL))
            target = os.path.join(tmp, path)
            text = ""
            if old is not None:
                with open(target, encoding="utf-8") as f:
                    text = f.read()
                if old not in text:
                    results.append((name, want, -1, "the text to edit is not in %s" % path))
                    continue
            with open(target, "w", encoding="utf-8") as f:
                f.write(text.replace(old, new, 1) if old else new or text)
            modules = sorted(os.path.relpath(os.path.join(d, n), tmp) for part in ("src", "app", "tests", "platform")
                             for d, _, names in os.walk(os.path.join(tmp, part)) for n in names if n.endswith(".hs"))
            results.append((name, want) + run(tmp, "--cabal", CABAL, "--native", "cbits", *modules))
    return results


def report(ok, name, want, code, out):
    print("%-4s %-42s expects %-20s exit %d" % ("ok" if ok else "FAIL", name, want, code))
    if not ok:
        print("     " + out.strip().replace("\n", "\n     "))
    return not ok


def main():
    bad = 0
    plants = sorted(os.path.relpath(p, PLANTS) for p in
                    glob.glob(os.path.join(PLANTS, "*.hs")) + glob.glob(os.path.join(PLANTS, "tests", "*.hs")))
    if not plants:
        print("FAIL no plant found in %s" % PLANTS)
        return 1
    for plant in plants:
        with open(os.path.join(PLANTS, plant)) as f:
            first, second = f.readline(), f.readline()
        em = re.match(r"-- expect: (\S+)", first)
        if not em:
            bad += report(False, plant, "?", -1, "no `-- expect: <rule>` first line")
            continue
        want = em.group(1)
        sm = re.match(r"-- support:(.*)", second)
        support = ["support/" + s for s in sm.group(1).split()] if sm else SEEDS
        code, out = run(PLANTS, plant, *support)
        bad += report(code == 1 and ("] %s:" % want) in out, plant, want, code, out)
    code, out = run(PLANTS, "--cabal", "conditional.cabal", *SEEDS)
    bad += report(code == 1 and "[cabal] platform:" in out, "conditional.cabal", "platform", code, out)
    code, out = run(PLANTS, "--cabal", "foreign-sources.cabal", *SEEDS)
    bad += report(code == 1 and "[cabal] foreign:" in out, "foreign-sources.cabal", "foreign", code, out)
    made = edited_plants()
    for name, want, code, out in made:
        bad += report(code == (1 if want else 0) and ("] %s:" % want if want else "0 violation(s)") in out, name, want or "no violation", code, out)
    clean = sorted(os.path.relpath(p, SUPPORT) for p in
                   glob.glob(os.path.join(SUPPORT, "*.hs")) + glob.glob(os.path.join(SUPPORT, "tests", "*.hs")))
    code, out = run(SUPPORT, *clean)
    bad += report(code == 0 and "tests/Unit.hs" in clean and "Platform.hs" in clean,
                  "support/ (%d clean modules)" % len(clean), "no violation", code, out)
    code, out = run(PLANTS)
    bad += report(code not in (0, 1) and "no module" in out, "(no module given)", "refusal", code, out)
    print("%d plants, %d not caught for their own rule" % (len(plants) + len(made) + 4, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
