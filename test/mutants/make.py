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
Cm = "src/HimitsuBako/Shell/Command.hs"
St = "platform/macos/HimitsuBako/Shell/Store.hs"
Pr = "src/HimitsuBako/Core/Enclave.hs"
Ss = "src/HimitsuBako/Core/StoreState.hs"

M = {
    # macOS: the variable that CoreFoundation adds stays in the environment, and every tool inherits it.
    "e7-variable-of-the-frameworks": [("cbits/enclave.m", """    unsetenv("__CF_USER_TEXT_ENCODING");
""", """    (void)unsetenv;
""")],
    # The protected side (names with "pi-"), built on the stand-in for the Secure Enclave.
    # The key lies in a file of its own while the command works, and is gone at the end.
    "pi-key-in-a-file-meanwhile": [(St,
        """  sealed <- io (seal (keyLineBytes key)) >>= either (refuse st . NotSealed) pure
""",
        """  _ <- io (writeBackup syncFully (guardOwn (cLife ctx)) (releaseWith (cLife ctx)) (storeRoot st <> BC.pack "/.plain") (keyLineBytes key))
  sealed <- io (seal (keyLineBytes key)) >>= either (refuse st . NotSealed) pure
""")],
    # The backup's registration ends after the publication, in a step of its own.
    "pi-backup-kept-too-late": [(St,
        """(keeping (cLife ctx) (maybe [] pure wanted)) allReady""", """id allReady"""),
        (St, """      pure (Just (file, backup))
""", """      forM_ wanted (\\f -> io (releaseWith (cLife ctx) f (pure ())))
      pure (Just (file, backup))
""")],
    # ... or before it.
    "pi-backup-kept-too-early": [(St,
        """  backup <- traverse (makeBackup ctx st age key) wanted
""", """  backup <- traverse (makeBackup ctx st age key) wanted
  forM_ wanted (\\f -> io (releaseWith (cLife ctx) f (pure ())))
""")],
    # A failure after the backup leaves it.
    "pi-backup-left-after-a-failure": [(St,
        """giveUp ctx b = (given <$> removeMade (backupMade b)) <*""", """giveUp ctx b = (given <$> (if False then removeMade (backupMade b) else pure Removed)) <*""")],
    # The backup is called good without being opened.
    "pi-backup-not-opened": [(St, """      check `catchApp` discard ctx backup
""", """      when False (check `catchApp` discard ctx backup)
""")],
    # A name in the store is recognised by its spelling.
    "pi-backup-place-by-spelling": [(F,
        """or [sameStatus x y | Right y <- store] -> PlaceInStore""",
        """or [dir == d' <> BC.pack "/" | d' <- [storeRoot st, secretsDir st], _ <- store] -> PlaceInStore""")],
    # The plaintext identity is removed on the word of what this command wrote, not of what is there.
    "pi-removal-from-memory": [(F, """    _ | either (const True) (/= opened) there -> pure ProtectedChanged
""", """    _ | either (const False) (const False) there && opened == mempty -> pure ProtectedChanged
""")],
    # Whatever is now called identity.txt is removed.
    "pi-removal-of-another-file": [(F, """    (Right f, _) | plainBytes f == plainBytes was && plainPlace f == plainPlace was ->
""", """    (_, _) | not (plainBytes was == mempty) ->
""")],
    # A migration does not look at what else the plaintext file holds or is called.
    "pi-removal-loses-a-line": [(F, """              Right _ | furtherLine bytes -> Left PlainFurtherLine
""", "")],
    "pi-removal-leaves-a-second-name": [(F, """              _ | linkCount x /= 1 -> Left (PlainNames (fromIntegral (linkCount x)))
""", """              _ | linkCount x < 1 -> Left (PlainNames (fromIntegral (linkCount x)))
""")],
    # The publication replaces what is there.
    "pi-publish-by-rename": [(F, """                  l <- keep (try' (createLink tmp (protectedFile st)))
""", """                  l <- keep (try' (rename tmp (protectedFile st)))
"""), (F, """              ok <- either (const (pure True)) (const ready) w
""", """              ok <- either (const (pure True)) (const (True <$ ready)) w
""")],
    # The disk's word is not waited for.
    "pi-directory-not-confirmed": [(St,
        """      keepingSaid ctx (flushPath syncFully (storeRoot st) `orFail` (RawFailure . problemText st . NotConfirmed origin)) backup
""", """      _ <- io (flushPath syncFully (storeRoot st))
      when (origin /= origin) (keepingSaid ctx (refuse st (NotConfirmed origin mempty)) backup)
""")],
    # A save does not look again before it commits its record.
    "pi-no-last-look": [(A, """recipient (stillThere st identity)
""", """recipient (pure (Right ()) <* stillThere st identity)
""")],
    # A listing or a look that fails counts as an absence.
    "pi-failed-listing-is-empty": [(Ss, """    byRecords (NoListing e) = Unclear e
""", """    byRecords (NoListing _) = Empty
""")],
    # Two identities, and the protected one is taken without a word.
    "pi-both-is-protected": [(Ss, """  (There, There) -> Just Both
""", """  (There, There) -> Just Protected
""")],
    # A pipe answers the question about the backup.
    "pi-a-pipe-answers": [(St, """  unless (terminal == Right True) (refuse st NoTerminal)
""", """  unless (terminal == Right True || terminal == Right False) (refuse st NoTerminal)
""")],
    # Any other answer counts as no backup.
    "pi-any-answer-skips": [(St, """    Nothing -> refuse st NotAnswered
""", """    Nothing -> pure Nothing
""")],
    # macOS asks a second time for the same command.
    "pi-asks-twice": [(St, """  line <- io (unseal MayAsk why sealed) >>= either (refuse st . NotOpened) pure
  key <- either (const (refuse st ContentNoKey))""", """  _ <- io (unseal MayAsk why sealed) >>= either (refuse st . NotOpened) pure
  line <- io (unseal MayAsk why sealed) >>= either (refuse st . NotOpened) pure
  key <- either (const (refuse st ContentNoKey))""")],
    # The terminal keeps the settings of an interrupted age (they are given back in two places: when the tool is done, and
    # when the command ends before that).
    "pi-echo-stays-off": [(Sg, """  forM_ (terminal was) $ \\restore -> attempt (installHandler sigTTOU Ignore Nothing >> restore)
""", """  forM_ (terminal was) $ \\_ -> attempt (() <$ installHandler sigTTOU Ignore Nothing)
"""), (Sg, """  modifyMVar_ (lcState lc) $ \\st -> restore >> pure st {terminal = Nothing}
""", """  modifyMVar_ (lcState lc) $ \\st -> pure st {terminal = Nothing}
""")],
    # recipient.txt is written through a link to a removed identity.txt.
    "pi-recipient-through-a-link": [(St, """Opened _ _ -> RefuseLink)""", """Opened _ _ -> if False then RefuseLink else MakeTarget)"""),
        (F, """          leads <- maybe (pure True) (isIdentityName st) end
""", """          leads <- (False &&) <$> maybe (pure True) (isIdentityName st) end
""")],
    # The link is walked a second time when the file is made.
    "pi-recipient-walked-twice": [(F, """          if leads then isIdentity else maybe isIdentity (make tries) end
""", """          if leads then isIdentity else try' (openFd path WriteOnly flags {creat = Just 0o600}) >>= either (failed "open") write
""")],
    # The backup stays open until the command ends.
    "pi-backup-held-open": [(F, """closeMade m = () <$ try' (closeFd (madeFd m))
""", """closeMade m = if madeFd m < 0 then () <$ try' (closeFd (madeFd m)) else pure ()
""")],
    # recipient.txt is not compared with the protected file.
    "pi-recipient-not-compared": [(F, """          | or [sameStatus x y | (_, Right y) <- others] -> isIdentity
""", """          | or [sameStatus x y && False | (_, Right y) <- others] -> isIdentity
""")],
    # recipient.txt is emptied when it is opened, before it is compared.
    "pi-recipient-emptied-first": [(F, """      o <- try' (openFd path WriteOnly flags)
      case o of
        Right fd -> write fd
""", """      o <- try' (openFd path WriteOnly flags {trunc = True})
      case o of
        Right fd -> write fd
""")],
    # Whatever stands at the backup's name is removed.
    "pi-backup-removed-by-name": [(F, """    Replaced -> pure LeftOther
    Unseen e""", """    Replaced -> Removed <$ removeTemp (madePath m)
    Unseen e""")],
    # Only the number of the file is asked, or only its bytes.
    "pi-backup-known-by-number": [(F, """      | otherwise = Replaced

-- | What was seen after""", """      | otherwise = Partial

-- | What was seen after""")],
    "pi-backup-known-by-bytes": [(F, """          | isRegularFile x && sameStatus x y -> either""", """          | isRegularFile x || sameStatus x y -> either""")],
    # "Removed" is said without a look.
    "pi-removal-only-said": [(F, """    _ -> either (NotRemoved . osError (BC.pack "remove") (madePath m)) (const Removed) <$>""",
        """    _ -> either (const Removed) (const Removed) <$>""")],
    # The identity is published, and the plaintext goes, although the backup is no longer there.
    "pi-published-without-the-backup": [(St, """  let stands = maybe (pure True) (fmap (== Complete) . standing . backupMade) backup
""", """  let stands = maybe (pure True) (fmap (const True) . standing . backupMade) backup
""")],
    # A link at identity.enclave is enough for the plaintext to go.
    "pi-a-link-is-a-proof": [(F, """readProtectedHere = readBounded (getSymbolicLinkStatus, True)
""", """readProtectedHere = if False then readBounded (getSymbolicLinkStatus, True) else readProtected
""")],
    # The store's directory is taken as it was spelled.
    "pi-store-path-as-given": [("src/HimitsuBako/Core/Location.hs", """    , storeRoot = cleanPath dir
""", """    , storeRoot = dir
""")],
    # A secrets/ that leads nowhere has no records.
    "pi-link-to-nothing-is-empty": [(F, """            (why : _) -> pure (Left why)
            [] -> do
""", """            (why : _) | False -> pure (Left why)
            _ -> do
""")],
    # An error of the system, when a name is looked at, counts as "not there".
    "pi-failed-look-is-missing": [(F, """      | otherwise -> NoLook (osError (BC.pack "lstat") p e)
""", """      | otherwise -> if p == mempty then NoLook (osError (BC.pack "lstat") p e) else Missing
""")],
    # Another key in a comment is lost without a word.
    "pi-removal-loses-a-commented-key": [(F, """              Right _ | furtherKey bytes -> Left PlainFurtherKey
""", """              Right _ | furtherKey bytes && False -> Left PlainFurtherKey
""")],
    # An error that explains nothing leads to the advice to move the file aside.
    "pi-advice-without-a-reason": [(Pr, """  | otherwise = Unexplained
""", """  | otherwise = if code == 0 then Unexplained else KeyUnusable
""")],
    # A backup of another store is taken for records that it does not open.
    "pi-restore-without-a-look": [(St, """      when (n == 0) (refuse st (BackupOpensNothing file (length paths)))
""", """      when (n < 0) (refuse st (BackupOpensNothing file (length paths)))
""")],
    # W1: the target is removed before the rename (E5's trace must be red).
    "w1-remove-before-rename": [(F,
        """                      Right () -> either (Left . renderOs . osError (BC.pack "rename") (tmp <> BC.pack " " <> target)) Right <$> try' (rename tmp target)""",
        """                      Right () -> try' (removeLink target) >> (either (Left . renderOs . osError (BC.pack "rename") (tmp <> BC.pack " " <> target)) Right <$> try' (rename tmp target))""")],
    # W1: no cleanup of the temporary file on a signal: neither registered with
    # the lifecycle nor discarded by the commit's own failure path (either one
    # alone removes it; the test must see a build with neither).
    "w1-no-cleanup-on-signal": [
        (Sg, """        pure (either (const st) (\\made -> st {temps = Map.insert path (removal made) (temps st)}) x, Just x)""",
             """        pure (const st (Map.insert path . removal), Just x)"""),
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
    "a6-unbounded": [(Cm, """discoveryBound = 8""", """discoveryBound = 100000""")],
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
    # The same, and the option's bytes stand by chance inside another constant.
    "c2-collection-and-a-chance-match": [(Cb, """ -with-rtsopts=-I0""", ""),
        ("app/Main.hs", """module Main (main) where

""", """{-# LANGUAGE MagicHash #-}
module Main (main) where

import GHC.Ptr (Ptr (..), nullPtr)

"""),
        ("app/Main.hs", """main = App.main
""", """main = if chance == nullPtr then pure () else App.main

chance :: Ptr ()
chance = Ptr "\\7\\0-I0\\0\\9"#
{-# NOINLINE chance #-}
""")],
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
