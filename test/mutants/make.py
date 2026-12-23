"""Regenerate the mutant patches (red controls, docs/contract.md): each entry
is one edit of the real source, and its patch is the unified diff of that
edit, computed in memory. The source files are only read, never written, so
this is safe on any tree: python3 -I -B test/mutants/make.py [name ...]."""

import difflib
import os
import sys

os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
F = "src/HimitsuBako/Shell/Files.hs"
A = "src/HimitsuBako/App.hs"
G = "src/HimitsuBako/Shell/Age.hs"
P = "src/HimitsuBako/Shell/Process.hs"
Z = "src/HimitsuBako/Shell/Fzf.hs"
Sg = "src/HimitsuBako/Shell/Signals.hs"
C = "src/HimitsuBako/Shell/Cleaner.hs"
Cl = "src/HimitsuBako/Core/Clear.hs"
Cb = "himitsu-bako.cabal"

M = {
    # W1: the target is removed before the rename (E5's trace must be red).
    "w1-remove-before-rename": [(F,
        """                      Right () -> either (Left . renderOs . osError (BC.pack "rename") (tmp <> BC.pack " " <> target)) Right <$> try' (rename tmp target)""",
        """                      Right () -> try' (removeLink target) >> (either (Left . renderOs . osError (BC.pack "rename") (tmp <> BC.pack " " <> target)) Right <$> try' (rename tmp target))""")],
    # W1: no cleanup of the temporary file on a signal: neither registered with
    # the lifecycle nor discarded by the commit's own failure path (either one
    # alone removes it; the test must see a build with neither).
    "w1-no-cleanup-on-signal": [
        (Sg, """        pure (either (const st) (const st {temps = Set.insert path (temps st)}) x, Just x)""",
             """        pure (st, Just x)"""),
        (F, """            Left _ -> discard >> pure result""", """            Left _ -> pure result""")],
    # P1: the new ciphertext is committed without the verification.
    "p1-no-verify": [(F,
        """                    v <- verify tmp""",
        """                    v <- pure (Right ()) :: IO (Either ByteString ())""")],
    # W2: identity.txt opened with create-or-truncate and written in place.
    "w2-truncate-identity": [
        (F,
         """      made <- guard tmp (try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
      case made of
        Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
        Right fd ->
          ( do
              w <- fill tmp fd (keyLineBytes key <> BC.pack "\\n") `finally` closeFd fd""",
         """      _ <- try' (openFd (identityFile st) WriteOnly flags {creat = Just 0o600, trunc = True}) >>= either (\\_ -> pure ()) (\\fd0 -> writeAll fd0 (keyLineBytes key <> BC.pack "\\n") >> closeFd fd0)
      made <- guard tmp (try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
      case made of
        Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
        Right fd ->
          ( do
              w <- fill tmp fd (keyLineBytes key <> BC.pack "\\n") `finally` closeFd fd"""),
        (F, """                  l <- try' (createLink tmp (identityFile st))""",
            """                  l <- (Right <$> pure ()) :: IO (Either IOException ())""")],
    # W2: existence checked, then a plain rename onto identity.txt.
    "w2-check-then-rename": [
        (F, """                  l <- try' (createLink tmp (identityFile st))""",
            """                  there <- try' (getSymbolicLinkStatus (identityFile st))
                  l <- case there of
                    Right _ -> pure (Left (mkIOError alreadyExistsErrorType "exists" Nothing Nothing))
                    Left (_ :: IOException) -> try' (rename tmp (identityFile st))"""),
        (F, """import System.IO.Error (isAlreadyExistsError, isDoesNotExistError, isEOFError)""",
            """import System.IO.Error (alreadyExistsErrorType, mkIOError, isAlreadyExistsError, isDoesNotExistError, isEOFError)""")],
    # D16: duplicates removed from the earlier listing, without a second look.
    "d16-no-second-look": [(A,
        """    again <- io (decryptRecord (cSpawner ctx) age key (recordPath dup))
    when (removeDuplicate name (outcome again)) $ io (removeFile (recordPath dup)) >> pure ()""",
        """    io (removeFile (recordPath dup)) >> pure ()""")],
    # A6: discovery without a bound.
    "a6-unbounded": [(A, """discoveryBound = 8""", """discoveryBound = 100000""")],
    # A2: the identity handed to age as the file age-keygen writes, comments included.
    "a2-identity-with-comment": [(G,
        """      r <- runTool sp age (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (keyLineBytes key <> BC.pack "\\n")""",
        """      r <- runTool sp age (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (BC.pack "# created by himitsu-bako\\n" <> keyLineBytes key <> BC.pack "\\n")""")],
    # E7 (2): an age child gets an environment the command does not have.
    "e7-age-env": [(G,
        """  started <- spawn sp exe args Nothing InPipe OutPipe OutPipe False""",
        """  started <- spawn sp exe args (Just (BC.pack "AGE_HB_DEBUG", BC.pack "1")) InPipe OutPipe OutPipe False""")],
    # A7: no close-on-exec pass before a start (Linux leaks the RTS pipes).
    "a7-no-cloexec-pass": [(P,
        """              marked <- cloexecAll""",
        """              marked <- pure (Right ()) :: IO (Either ByteString ())""")],
    # C9, E14: fzf started in a session of its own.
    "c9-fzf-own-session": [(Z,
        """  started <- spawn sp exe (fzfArgs prompt) Nothing InPipe OutPipe OutInherit False""",
        """  started <- spawn sp exe (fzfArgs prompt) Nothing InPipe OutPipe OutInherit True""")],
    # C2: the spawner is never closed: children start after the cleanup began.
    "l1-spawner-never-closes": [(P,
        """closeSpawner sp = modifyMVar_ (spLock sp) (const (pure False))""",
        """closeSpawner _ = pure ()""")],
    # The command's own end: the default restored through the unix library, which also empties
    # the runtime's dispatch entry: a signal caught just before is dropped, well before the exit.
    "c2-default-before-final-wait": [(Sg,
        """      forM_ handledSignals $ \\s -> c_signal s nullFunPtr""",
        """      forM_ handledSignals $ \\s -> installHandler s Default Nothing""")],
    # The command's own end without the reset: a signal arriving during the final wait is
    # caught and needs its handler to start before the exit (the trace shows no reset).
    "c2-no-reset-before-final-wait": [(Sg,
        """      forM_ handledSignals $ \\s -> c_signal s nullFunPtr
      threadDelay 5000""",
        """      threadDelay 5000""")],
    # The runtime collects garbage while the command waits, as it does by default.
    "c2-collection-while-waiting": [(Cb, """ -with-rtsopts=-I0""", "")],
    # SIGCHLD inherited as ignored is left so (children reaped by the kernel).
    "a7-sigchld-not-restored": [(Sg, """  _ <- installHandler sigCHLD Default Nothing\n""", "")],
    # D9: every command that chooses with fzf demands age-keygen.
    "d9-keygen-everywhere": [(A, """  when alsoKeygen (() <$ needKeygen ctx)""", """  () <$ needKeygen ctx""")],
    # CL2, E8: the cleaner left in the command's session (the hangup ends it).
    "cl2-cleaner-no-own-session": [(C,
        """    Right self -> spawn sp (fromFsString self) [cleanerArgument] Nothing InPipe OutNull OutNull True""",
        """    Right self -> spawn sp (fromFsString self) [cleanerArgument] Nothing InPipe OutNull OutNull False""")],
    # CL1, E7 (2): the secret also handed over in the cleaner's environment.
    "cl1-secret-in-env": [(C,
        """    Right self -> spawn sp (fromFsString self) [cleanerArgument] Nothing InPipe OutNull OutNull True""",
        """    Right self -> spawn sp (fromFsString self) [cleanerArgument] (Just (BC.pack "HB_CLEAR", secretBytes secret)) InPipe OutNull OutNull True""")],
    # CL3: the clipboard cleared whatever it holds.
    "cl3-no-compare": [(Cl,
        """  Just got -> not (secretNull secret) && secretBytes got == secretBytes secret""",
        """  Just got -> not (secretNull secret) && secretBytes got == secretBytes got""")],
    # CL3: a handoff of the wrong length accepted.
    "cl3-no-length-check": [(Cl,
        """      if toInteger (B.length body) == len then Just (delay, mkSecret body) else Nothing""",
        """      if toInteger (B.length body) == len || True then Just (delay, mkSecret body) else Nothing""")],
    # CL4: the cleaner's tools without a bound.
    "cl4-unbounded-tools": [
        (C, """            got <- readClipboard sp rpath (backendArgs rb) (Just readerBoundMs)""",
            """            got <- readClipboard sp rpath (backendArgs rb) Nothing"""),
        (C, """      _ <- timeout (toolsBudgetMs * 1000) $ do""", """      _ <- fmap Just $ do""")],
    # CL2, t4: the cleaner is never detached, so the command's cleanup ends it.
    "cl6-no-detach": [(C,
        """          Right () -> detach sp c >> pure (Right ())""",
        """          Right () -> pure (Right ())""")],
    # CL6: the notice printed before the handoff is complete.
    "cl6-notice-before-handoff": [(A,
        """    scheduled <- io (scheduleClear (cSpawner ctx) timeout secret)""",
        """    say ctx (BC.pack ("Clipboard will be cleared in " ++ show timeout ++ "s.\\n"))
    scheduled <- io (scheduleClear (cSpawner ctx) timeout secret)""")],
}


def patch_of(name):
    """The unified diff (a/ b/ paths, for patch -p1) of the mutant's edits."""
    edited = {}
    for path, old, new in M[name]:
        text = edited.get(path)
        if text is None:
            with open(path) as f:
                text = f.read()
        if text.count(old) != 1:
            sys.exit("%s: pattern found %d times in %s" % (name, text.count(old), path))
        edited[path] = text.replace(old, new)
    out = []
    for path in sorted(edited):
        with open(path) as f:
            original = f.read()
        out += difflib.unified_diff(original.splitlines(keepends=True), edited[path].splitlines(keepends=True),
                                    fromfile="a/" + path, tofile="b/" + path)
    return "".join(out)


if sys.argv[1:] == ["--check"]:
    # The committed patches must be exactly what the source gives now, and no
    # other patch may exist (run by the flake's e2 check).
    stale = [n for n in M if not os.path.exists("test/mutants/%s.patch" % n)
             or open("test/mutants/%s.patch" % n).read() != patch_of(n)]
    extra = sorted(set(f[:-6] for f in os.listdir("test/mutants") if f.endswith(".patch")) - set(M))
    for n in stale:
        print("stale or missing patch: %s (run test/mutants/make.py)" % n)
    for n in extra:
        print("patch without an entry: %s" % n)
    print("%d mutants, %d stale, %d without an entry" % (len(M), len(stale), len(extra)))
    sys.exit(1 if stale or extra else 0)

for name in sys.argv[1:] or list(M):
    d = patch_of(name)
    with open("test/mutants/%s.patch" % name, "w") as f:
        f.write(d)
    print(name, len(d))
