"""Regenerate the mutant patches (red controls, plan section 10): each entry
is one edit of the real source; the patch is its git diff. Run from a clean
tree: python3 -I -B test/mutants/make.py [name ...]."""

import subprocess, sys, os
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
F = "src/HimitsuBako/Shell/Files.hs"; A = "src/HimitsuBako/App.hs"; G = "src/HimitsuBako/Shell/Age.hs"
P = "src/HimitsuBako/Shell/Process.hs"; Z = "src/HimitsuBako/Shell/Fzf.hs"
M = {
 # W1: the target is removed before the rename (E5's trace must be red).
 "w1-remove-before-rename": [(F,
   """              Right () -> either (Left . render . osError (BC.pack "rename") tmp) Right <$> try' (rename tmp target)""",
   """              Right () -> try' (removeLink target) >> (either (Left . render . osError (BC.pack "rename") tmp) Right <$> try' (rename tmp target))""")],
 # W1: no cleanup when an exception (a catchable signal) arrives mid-write.
 "w1-no-cleanup-on-signal": [(F,
   """      bracketOnError (pure ()) (\\_ -> try' (removeLink tmp) >> pure ()) $ \\_ -> do""",
   """      id $ do""")],
 # P1: the new ciphertext is committed without the verification.
 "p1-no-verify": [(F,
   """            v <- verify tmp""",
   """            v <- pure (Right ()) :: IO (Either ByteString ())""")],
 # W2: identity.txt opened with create-or-truncate and written in place.
 "w2-truncate-identity": [(F,
   """  let tmp = joinPath (cleanPath (storeDir st)) (BC.pack ".hb-identity-" <> token)
  made <- try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True})""",
   """  let tmp = identityFile st <> token <> BC.pack "-unused"
  _ <- try' (openFd (identityFile st) WriteOnly flags {creat = Just 0o600, trunc = True}) >>= either (\\_ -> pure ()) (\\fd0 -> writeAll fd0 (keyLineBytes key <> BC.pack "\\n") >> closeFd fd0)
  made <- try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True})"""),
   (F, """              l <- try' (createLink tmp (identityFile st))""",
       """              l <- (Right <$> pure ()) :: IO (Either IOException ())""")],
 # W2: existence checked, then a plain rename onto identity.txt.
 "w2-check-then-rename": [(F,
   """              l <- try' (createLink tmp (identityFile st))""",
   """              there <- try' (getSymbolicLinkStatus (identityFile st))
              l <- case there of
                Right _ -> pure (Left (mkIOError alreadyExistsErrorType "exists" Nothing Nothing))
                Left (_ :: IOException) -> try' (rename tmp (identityFile st))"""),
   (F, """import System.IO.Error (ioeGetErrorType, isAlreadyExistsError,""",
       """import System.IO.Error (alreadyExistsErrorType, mkIOError, ioeGetErrorType, isAlreadyExistsError,""")],
 # C9, E14: fzf started in a session of its own.
 "c9-fzf-own-session": [(Z,
   """  started <- spawn sp exe (fzfArgs prompt) Nothing InPipe OutPipe OutInherit False""",
   """  started <- spawn sp exe (fzfArgs prompt) Nothing InPipe OutPipe OutInherit True""")],
 # D16: duplicates removed from the earlier listing, without a second look.
 "d16-no-second-look": [(A,
   """    again <- io (decryptRecord (cSpawner ctx) tools key (recordPath dup))
    case again of
      DecryptOk p | fmap fst (decodePayload p) == Just name -> io (removeFile (recordPath dup)) >> pure ()
      _ -> pure ()""",
   """    _ <- io (removeFile (recordPath dup))
    pure ()""")],
 # A6: discovery without a bound.
 "a6-unbounded": [(A, """discoveryBound = 8""", """discoveryBound = 100000""")],
 # A2: the identity handed to age as the file age-keygen writes, comments included.
 "a2-identity-with-comment": [(G,
   """      r <- runTool sp (agePath tools) (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (keyLineBytes key <> BC.pack "\\n")""",
   """      r <- runTool sp (agePath tools) (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (BC.pack "# created by himitsu-bako\\n" <> keyLineBytes key <> BC.pack "\\n")""")],
 # E7 (2): an age child gets an environment the command does not have.
 "e7-age-env": [(G,
   """  started <- spawn sp exe args Nothing InPipe OutPipe OutPipe False""",
   """  started <- spawn sp exe args (Just (BC.pack "AGE_HB_DEBUG", BC.pack "1")) InPipe OutPipe OutPipe False""")],
 # Ruling (b): no close-on-exec pass before a start (Linux leaks the RTS pipes).
 "a7-no-cloexec-pass": [(P, """          marked <- cloexecAll""", """          marked <- pure (Right ()) :: IO (Either ByteString ())""")],
}
which = sys.argv[1:] or list(M)
for name in which:
    for path, old, new in M[name]:
        s = open(path).read()
        if s.count(old) != 1:
            sys.exit("%s: pattern found %d times in %s" % (name, s.count(old), path))
        open(path, "w").write(s.replace(old, new))
    d = subprocess.run(["git", "diff", "--", "src"], capture_output=True, check=True).stdout
    open("test/mutants/%s.patch" % name, "wb").write(d)
    subprocess.run(["git", "checkout", "--", "src"], check=True)
    print(name, len(d))
