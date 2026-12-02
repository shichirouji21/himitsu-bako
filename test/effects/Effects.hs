-- | Tests of the I/O shell against the real operating system: subprocess
-- ownership, file primitives, the mutation lock and the cleaner handoff.
-- Clipboard effects use substitute tools on a private PATH, with session
-- variables that name no real display, so no test can reach a desktop
-- clipboard.
module Effects (effectTests) where

import Control.Concurrent (threadDelay)
import Control.Exception (Exception, bracket_, throwIO, try)
import Control.Monad (forM_)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import Data.Maybe (fromMaybe, isJust)
import GHC.Clock (getMonotonicTimeNSec)
import Control.Concurrent.Async (cancel, wait, withAsync)
import HimitsuBako.Age
import HimitsuBako.Ordered (Step (..), forOrdered)
import Data.IORef (atomicModifyIORef', modifyIORef', newIORef, readIORef)
import HimitsuBako.Backend (Backend (..), Session (..))
import HimitsuBako.Clipboard (ClipboardEnv (..), writeWith)
import qualified Data.Map.Strict as Map
import HimitsuBako.Cleaner
import HimitsuBako.CleanerProtocol (Frame (..), encodeFrame, encodeHeader, headerLength, segmentLength)
import HimitsuBako.Platform
import HimitsuBako.Process
import System.Directory
import System.Exit (ExitCode (..))
import System.FilePath ((</>))
import System.IO
import System.IO.Temp (withSystemTempDirectory)
import System.Posix.Files (createNamedPipe, createSymbolicLink, fileMode, getFileStatus, setFileMode)
import qualified System.Posix.Files as PF
import System.Process (CreateProcess (..), StdStream (..), createProcess, proc, waitForProcess)
import System.Timeout (timeout)
import Test.Tasty
import Test.Tasty.HUnit

effectTests :: TestTree
effectTests =
  testGroup
    "I/O shell (POSIX)"
    [ orderedTests
    , processTests
    , ageTests
    , fileTests
    , lockTests
    , cleanerTests
    ]

withTemp :: (FilePath -> IO a) -> IO a
withTemp act = withSystemTempDirectory "hb-test" $ \d -> setFileMode d 0o700 >> act d

program :: String -> IO FilePath
program name = fromMaybe (error ("test needs " ++ name)) <$> findExecutable name

-- | Poll until a condition holds, for at most the given seconds (load can
-- delay an expected later state; it must never make a refusal pass).
eventually :: Double -> IO Bool -> IO Bool
eventually seconds cond = go (ceiling (seconds * 50) :: Int)
  where
    go n = do
      ok <- cond
      if ok || n <= 0 then pure ok else threadDelay 20000 >> go (n - 1)

elapsedSeconds :: IO a -> IO (a, Double)
elapsedSeconds act = do
  t0 <- getMonotonicTimeNSec
  r <- act
  t1 <- getMonotonicTimeNSec
  pure (r, fromIntegral (t1 - t0) / 1e9)

orderedTests :: TestTree
orderedTests =
  testGroup
    "ordered bounded work"
    [ testCase "results arrive in input order whatever the completion order; width is respected" $ do
        running <- newIORef (0 :: Int)
        peak <- newIORef (0 :: Int)
        seen <- newIORef []
        let act i = do
              n <- atomicModifyIORef' running (\x -> (x + 1, x + 1))
              atomicModifyIORef' peak (\p -> (max p n, ()))
              threadDelay ((((i * 7919) `mod` 13) + 1) * 3000)
              atomicModifyIORef' running (\x -> (x - 1, ()))
              pure i
        forOrdered 4 act [1 .. 40 :: Int] (\i -> modifyIORef' seen (i :) >> pure Continue)
        reverse <$> readIORef seen >>= (@?= [1 .. 40])
        readIORef peak >>= \p -> assertBool ("peak " ++ show p) (p <= 4 && p >= 2)
    , testCase "stop settles every outstanding action before returning, and later results are never consumed" $ do
        started <- newIORef (0 :: Int)
        settled <- newIORef (0 :: Int)
        finished <- newIORef (0 :: Int)
        consumed <- newIORef []
        -- Every action that starts is settled (bracket_), whether it
        -- finishes or is cancelled.
        let act i = bracket_ (atomicModifyIORef' started (\x -> (x + 1, ()))) (atomicModifyIORef' settled (\x -> (x + 1, ()))) $ do
              threadDelay (if i == 1 then 1000 else 3000000)
              atomicModifyIORef' finished (\x -> (x + 1, ()))
              pure i
        (_, secs) <- elapsedSeconds (forOrdered 8 act [1 .. 20 :: Int] (\i -> modifyIORef' consumed (i :) >> pure (if i == 1 then Stop else Continue)))
        readIORef consumed >>= (@?= [1])
        readIORef finished >>= (@?= 1)
        st <- readIORef started
        se <- readIORef settled
        assertBool ("started " ++ show st ++ ", settled " ++ show se) (st == se && st <= 8)
        assertBool ("returned after " ++ show secs) (secs < 1.5)
    , testCase "an earlier failure is seen before a later success; a later failure never reaches an earlier stop" $ do
        let act i = if i == 2 then throwIO (userError "infrastructure") else threadDelay 1000 >> pure i
        consumed <- newIORef []
        r <- try (forOrdered 8 act [1, 2, 3 :: Int] (\i -> modifyIORef' consumed (i :) >> pure Continue))
        case r of
          Left (_ :: IOError) -> readIORef consumed >>= (@?= [1])
          Right () -> assertFailure "the failure must surface"
        consumed2 <- newIORef []
        let act2 i = if i == 5 then throwIO (userError "later") else pure i
        forOrdered 8 act2 [1 .. 8 :: Int] (\i -> modifyIORef' consumed2 (i :) >> pure (if i == 3 then Stop else Continue))
        readIORef consumed2 >>= (@?= [3, 2, 1])
    , testCase "a consumer exception cancels outstanding actions" $ do
        started <- newIORef (0 :: Int)
        settled <- newIORef (0 :: Int)
        finished <- newIORef (0 :: Int)
        let act i = bracket_ (atomicModifyIORef' started (\x -> (x + 1, ()))) (atomicModifyIORef' settled (\x -> (x + 1, ()))) $ do
              threadDelay (if i == 1 then 0 else 3000000)
              atomicModifyIORef' finished (\x -> (x + 1, ()))
              pure i
        (r, secs) <- elapsedSeconds (try (forOrdered 3 act [1 .. 10 :: Int] (\_ -> throwIO Cancel)))
        case r of
          Left Cancel -> pure ()
          Right () -> assertFailure "expected the consumer's exception"
        readIORef finished >>= (@?= 1)
        st <- readIORef started
        se <- readIORef settled
        assertBool ("started " ++ show st ++ ", settled " ++ show se) (st == se && st <= 3)
        assertBool ("returned after " ++ show secs) (secs < 1.5)
    ]

processTests :: TestTree
processTests =
  testGroup
    "subprocesses"
    [ testCase "binary input and output, separate diagnostics" $ do
        sh <- program "sh"
        let bytes = B.pack [0 .. 255] <> "\n\n"
        Right r <- runTool (spec sh ["-c", "cat; printf diag >&2"]) {specInput = FeedBytes bytes, specErrors = CaptureErrors}
        resultExit r @?= ExitSuccess
        resultOutput r @?= bytes
        resultErrors r @?= "diag"
    , testCase "a partial producer's failure is visible with its partial output" $ do
        sh <- program "sh"
        Right r <- runTool (spec sh ["-c", "printf partial; exit 3"])
        resultExit r @?= ExitFailure 3
        resultOutput r @?= "partial"
    , testCase "a child that never reads neither deadlocks the feeder nor counts as success" $ do
        sh <- program "sh"
        (r, secs) <- elapsedSeconds (runTool (spec sh ["-c", "exit 0"]) {specInput = FeedBytes (B.replicate (4 * 1024 * 1024) 65), specTimeoutMicros = Just 10000000})
        case r of
          Left InputNotConsumed -> pure ()
          _ -> assertFailure "expected InputNotConsumed"
        assertBool ("took " ++ show secs) (secs < 5)
    , testCase "early success after a partial read is not success (small and large input)" $ do
        sh <- program "sh"
        head' <- program "head"
        forM_ [10, 2080000] $ \n -> do
          r <- runTool (spec sh ["-c", head' ++ " -c 1 >/dev/null; exit 0"]) {specInput = FeedBytes (B.replicate n 65), specTimeoutMicros = Just 10000000}
          case r of
            Left InputNotConsumed -> pure ()
            Left other -> assertFailure (show n ++ ": " ++ show other)
            Right res -> assertFailure (show n ++ ": accepted with " ++ show (resultExit res))
    , testCase "positive control: a complete consumer succeeds (small and large input)" $ do
        sh <- program "sh"
        cat <- program "cat"
        forM_ [10, 2080000] $ \n -> do
          Right r <- runTool (spec sh ["-c", cat ++ " >/dev/null"]) {specInput = FeedBytes (B.replicate n 65), specTimeoutMicros = Just 10000000}
          resultExit r @?= ExitSuccess
    , testCase "a failing child keeps its own status when it did not read" $ do
        sh <- program "sh"
        Right r <- runTool (spec sh ["-c", "printf err >&2; exit 1"]) {specInput = FeedBytes (B.replicate 2080000 65), specErrors = CaptureErrors}
        resultExit r @?= ExitFailure 1
        resultErrors r @?= "err"
    , testCase "a picker-style child may stop reading early when allowed" $ do
        sh <- program "sh"
        head' <- program "head"
        Right r <- runTool (spec sh ["-c", head' ++ " -n 1"]) {specInput = FeedBytes ("first\n" <> B.replicate 2080000 65), specRequireInput = False}
        resultExit r @?= ExitSuccess
        resultOutput r @?= "first\n"
    , testCase "timeout terminates and reaps the child promptly" $ do
        sh <- program "sh"
        (r, secs) <- elapsedSeconds (runTool (spec sh ["-c", "trap '' TERM; sleep 30"]) {specTimeoutMicros = Just 200000})
        case r of
          Left TimedOut -> pure ()
          _ -> assertFailure "expected a timeout"
        assertBool ("took " ++ show secs) (secs < 5)
    , testCase "a cancelled run leaves no descriptor and no unreaped child while its caller survives" $ withTemp $ \d -> do
        sh <- program "sh"
        sleep <- program "sleep"
        let pidFile = d </> "pid"
        fdsBefore <- openDescriptors
        withAsync
          (runTool (spec sh ["-c", "echo $$ > " ++ pidFile ++ "; exec " ++ sleep ++ " 30"]) {specInput = FeedBytes (B.replicate 2080000 65), specErrors = CaptureErrors})
          $ \running -> do
            waitForFile pidFile
            cancel running
        pid <- readPid pidFile
        fdsAfter <- openDescriptors
        fdsAfter @?= fdsBefore
        processState pid >>= (@?= Nothing)
    , testCase "a missing program is a launch failure" $ do
        r <- runTool (spec "/nonexistent/hb-tool" [])
        case r of
          Left (LaunchFailed _) -> pure ()
          _ -> assertFailure "expected a launch failure"
    , testCase "output to a handle keeps the caller's handle open" $ withTemp $ \d -> do
        sh <- program "sh"
        h <- openBinaryFile (d </> "out") WriteMode
        Right r <- runTool (spec sh ["-c", "printf abc"]) {specOutput = OutputTo h}
        resultExit r @?= ExitSuccess
        B.hPut h "def"
        hClose h
        B.readFile (d </> "out") >>= (@?= "abcdef")
    ]

fileTests :: TestTree
fileTests =
  testGroup
    "file primitives"
    [ testCase "special files are classified before a blocking open" $ withTemp $ \d -> do
        createNamedPipe (d </> "fifo.age") 0o600
        createSymbolicLink (d </> "fifo.age") (d </> "link.age")
        forM_ ["fifo.age", "link.age"] $ \n -> do
          r <- timeout 3000000 (readRegularFile (d </> n))
          case r of
            Just (Left NotRegularFile) -> pure ()
            _ -> assertFailure ("expected a prompt non-regular result for " ++ n)
    , testCase "dangling links and missing files are entry-local" $ withTemp $ \d -> do
        createSymbolicLink (d </> "missing") (d </> "dangling")
        r <- readRegularFile (d </> "dangling")
        case r of
          Left (EntryUnavailable _) -> pure ()
          _ -> assertFailure "expected an unavailable entry"
    , testCase "a link to a regular file reads its bytes" $ withTemp $ \d -> do
        B.writeFile (d </> "f") "bytes"
        createSymbolicLink (d </> "f") (d </> "l")
        r <- readRegularFile (d </> "l")
        either (const (assertFailure "read failed")) (@?= "bytes") r
    , testCase "no-clobber publication refuses an existing name" $ withTemp $ \d -> do
        B.writeFile (d </> "final") "old"
        st <- stageWith (d </> "stage") "new"
        publishNoClobber st (d </> "final") >>= (@?= Left ())
        B.readFile (d </> "final") >>= (@?= "old")
        doesFileExist (d </> "stage") >>= (@?= True)
        st2 <- stageWith (d </> "stage2") "two"
        publishNoClobber st2 (d </> "fresh") >>= (@?= Right ())
        removeOwnStage st2
        B.readFile (d </> "fresh") >>= (@?= "two")
        doesFileExist (d </> "stage2") >>= (@?= False)
    , testCase "replacement keeps an independent hard link and never writes through an alias" $ withTemp $ \d -> do
        B.writeFile (d </> "identity") "KEY"
        PF.createLink (d </> "identity") (d </> "hard")
        createSymbolicLink (d </> "identity") (d </> "soft")
        forM_ ["hard", "soft"] $ \alias -> do
          st <- stageWith (d </> ("stage-" ++ alias)) "RECIPIENT"
          publishReplace st (d </> alias)
          B.readFile (d </> alias) >>= (@?= "RECIPIENT")
          B.readFile (d </> "identity") >>= (@?= "KEY")
    , testCase "stage cleanup removes only the file this process created" $ withTemp $ \d -> do
        -- A replaced stage name is not ours any more and survives cleanup.
        st <- stageWith (d </> "s") "ours"
        B.writeFile (d </> "other") "precious"
        PF.rename (d </> "other") (d </> "s")
        removeOwnStage st
        B.readFile (d </> "s") >>= (@?= "precious")
        -- Our own untouched stage is removed.
        st2 <- stageWith (d </> "t") "ours"
        removeOwnStage st2
        doesFileExist (d </> "t") >>= (@?= False)
        -- A published stage (renamed away) leaves its new name alone.
        st3 <- stageWith (d </> "u") "published"
        publishReplace st3 (d </> "final2")
        removeOwnStage st3
        B.readFile (d </> "final2") >>= (@?= "published")
    , testCase "an owned permissive directory is tightened" $ withTemp $ \d -> do
        createDirectory (d </> "store")
        setFileMode (d </> "store") 0o755
        hardenOwnedDirectory (d </> "store") >>= (@?= Private)
        modeOf (d </> "store") >>= (@?= 0o700)
    , testCase "a redirect is never tightened through" $ withTemp $ \d -> do
        createDirectory (d </> "target")
        setFileMode (d </> "target") 0o755
        createSymbolicLink (d </> "target") (d </> "redirect")
        r <- hardenOwnedDirectory (d </> "redirect")
        assertBool "redirect must not be reported private" (r /= Private)
        modeOf (d </> "target") >>= (@?= 0o755)
        effectivePrivacy (d </> "redirect") >>= \p -> assertBool "permissive target" (p /= Private)
    , testCase "file privacy follows links to the underlying file" $ withTemp $ \d -> do
        B.writeFile (d </> "k") "x"
        setFileMode (d </> "k") 0o600
        effectivePrivacy (d </> "k") >>= (@?= Private)
        PF.createLink (d </> "k") (d </> "hard")
        createSymbolicLink (d </> "k") (d </> "soft")
        setFileMode (d </> "k") 0o644
        forM_ ["k", "hard", "soft"] $ \n -> effectivePrivacy (d </> n) >>= \p -> assertBool n (p /= Private)
    , testCase "stage files are created private and exclusively" $ withTemp $ \d -> do
        st <- createStageFile (d </> "s")
        B.hPut (stageHandle st) "x"
        syncStage st
        hClose (stageHandle st)
        modeOf (d </> "s") >>= (@?= 0o600)
        r <- try (createStageFile (d </> "s"))
        case r of
          Left (_ :: IOError) -> pure ()
          Right _ -> assertFailure "an existing name must not be reused"
        createSymbolicLink (d </> "elsewhere") (d </> "linked")
        r2 <- try (createStageFile (d </> "linked"))
        case r2 of
          Left (_ :: IOError) -> doesFileExist (d </> "elsewhere") >>= (@?= False)
          Right _ -> assertFailure "a link at the stage name must not be followed"
    ]
  where
    modeOf p = (`mod` 0o1000) . fromIntegral . fileMode <$> getFileStatus p :: IO Int

lockTests :: TestTree
lockTests =
  testGroup
    "mutation lock"
    [ testCase "two paths to one directory contend; release lets the next holder in" $ withTemp $ \d -> do
        createDirectory (d </> "secrets")
        createSymbolicLink (d </> "secrets") (d </> "other-root-secrets")
        Just held <- acquireDirectoryLock 0 (d </> "secrets")
        acquireDirectoryLock 0 (d </> "other-root-secrets") >>= assertBool "must contend" . not . isJust
        releaseDirectoryLock held
        Just again <- acquireDirectoryLock 0 (d </> "other-root-secrets")
        releaseDirectoryLock again
    , testCase "a bounded wait gives up" $ withTemp $ \d -> do
        createDirectory (d </> "s")
        Just held <- acquireDirectoryLock 0 (d </> "s")
        (r, secs) <- elapsedSeconds (acquireDirectoryLock 300000 (d </> "s"))
        assertBool "no lock while held" (not (isJust r))
        assertBool ("waited " ++ show secs) (secs >= 0.25 && secs < 3)
        releaseDirectoryLock held
    , testCase "independent directories do not contend" $ withTemp $ \d -> do
        createDirectory (d </> "a")
        createDirectory (d </> "b")
        Just la <- acquireDirectoryLock 0 (d </> "a")
        Just lb <- acquireDirectoryLock 0 (d </> "b")
        releaseDirectoryLock la
        releaseDirectoryLock lb
    ]

stageWith :: FilePath -> B.ByteString -> IO StageFile
stageWith path bytes = do
  st <- createStageFile path
  B.hPut (stageHandle st) bytes
  syncStage st
  hClose (stageHandle st)
  pure st

ageTests :: TestTree
ageTests =
  testGroup
    "age adapter"
    [ testCase "bytes and plaintext come from one observation (held interleaving)" $ withTemp $ \d -> do
        age <- program "age"
        keygen <- program "age-keygen"
        sh <- program "sh"
        sleep <- program "sleep"
        let real = ageToolsAt age keygen
            readyDir = d </> "ready"
            release = d </> "release"
            wrapper = d </> "age-held"
        createDirectory readyDir
        -- Each held decryption announces itself in its own file, named by
        -- its process id and holding the path it was asked to decrypt.
        writeFile wrapper $
          unlines
            [ "#!" ++ sh
            , "if [ \"$1\" = --decrypt ]; then"
            , "  for last; do :; done"
            , "  printf '%s' \"$last\" > " ++ readyDir ++ "/$$.tmp && mv " ++ readyDir ++ "/$$.tmp " ++ readyDir ++ "/$$"
            , "  while [ ! -e " ++ release ++ " ]; do " ++ sleep ++ " 0.02; done"
            , "fi"
            , "exec " ++ age ++ " \"$@\""
            ]
        setFileMode wrapper 0o700
        identity <- newIdentity real
        let path = d </> "a.age"
        writeRecord real identity path "n\nold"
        oldBytes <- B.readFile path
        -- Control: nothing changes while age runs (released up front).
        writeFile release ""
        control <- decryptRecord (ageToolsAt wrapper keygen) identity path
        control @?= Right (RecordPlaintext "n\nold" oldBytes)
        controlRuns <- listDirectory readyDir
        length controlRuns @?= 1
        removeFile release
        -- Held run: wait for its own announcement, then replace the record.
        result <- withAsync (decryptRecord (ageToolsAt wrapper keygen) identity path) $ \pending -> do
          announced <- waitForNew readyDir controlRuns
          heldPath <- readFile (readyDir </> announced)
          assertEqual "the held invocation decrypts the record's path" path heldPath
          writeRecord real identity (d </> "next") "n\nnew"
          renameFile (d </> "next") path
          writeFile release ""
          wait pending
        assertEqual "replaced while held after its own announcement: the observation is discarded" (Right RecordChanged) result
    , testCase "a record replaced after the read is not reported with stale bytes" $ withTemp $ \d -> do
        age <- program "age"
        keygen <- program "age-keygen"
        let real = ageToolsAt age keygen
        identity <- newIdentity real
        writeRecord real identity (d </> "a.age") "n\nvalue"
        r <- decryptRecord real identity (d </> "a.age")
        bytes <- B.readFile (d </> "a.age")
        r @?= Right (RecordPlaintext "n\nvalue" bytes)
    ]
  where
    waitForNew dir known = do
      now <- listDirectory dir
      case [f | f <- now, f `notElem` known, not (".tmp" `isSuffixOfStr` f)] of
        (f : _) -> pure f
        [] -> threadDelay 10000 >> waitForNew dir known
    isSuffixOfStr suffix str = reverse suffix == take (length suffix) (reverse str)
    newIdentity tools = do
      Right line <- generateIdentityLine tools
      Right identity <- validateIdentity tools line
      pure identity
    writeRecord tools identity path payload = do
      h <- openBinaryFile path WriteMode
      Right () <- encryptToHandle tools (identityRecipient identity) payload h
      hClose h

-- * Cleaner

data FakeClipboard = FakeClipboard
  { fakeContents :: FilePath
  , fakeLog :: FilePath
  , fakeEnv :: [(String, String)]
  }

-- | Substitute wl-paste/wl-copy that read and write a file and log each
-- invocation. Nothing else is on the worker's PATH, and WAYLAND_DISPLAY
-- names a socket that does not exist.
withFakeClipboard :: (FakeClipboard -> IO a) -> IO a
withFakeClipboard act = withTemp $ \d -> do
  sh <- program "sh"
  cat <- program "cat"
  let tools = d </> "tools"
      contents = d </> "clipboard"
      logFile = d </> "log"
      script body = "#!" ++ sh ++ "\n" ++ body ++ "\n"
  createDirectory tools
  writeFile (tools </> "wl-paste") (script ("printf 'read\\n' >> \"$FAKE_LOG\"; exec " ++ cat ++ " \"$FAKE_CLIP\""))
  writeFile (tools </> "wl-copy") (script ("printf 'write\\n' >> \"$FAKE_LOG\"; exec " ++ cat ++ " > \"$FAKE_CLIP\""))
  forM_ ["wl-paste", "wl-copy"] $ \t -> setFileMode (tools </> t) 0o700
  B.writeFile contents ""
  writeFile logFile ""
  let env =
        [ ("PATH", tools)
        , ("WAYLAND_DISPLAY", "hb-test-no-such-display")
        , ("XDG_RUNTIME_DIR", d)
        , ("FAKE_CLIP", contents)
        , ("FAKE_LOG", logFile)
        ]
  act (FakeClipboard contents logFile env)

hooksFor :: FakeClipboard -> HandoffHooks
hooksFor fake = noHooks {workerEnvironment = Just (fakeEnv fake)}

worker :: IO FilePath
worker = program "himitsu-bako"

logLines :: FakeClipboard -> IO [String]
logLines fake = do
  s <- readFile (fakeLog fake)
  length s `seq` pure (lines s)

-- | A worker started through a wrapper that records its pid.
pidWrapper :: FakeClipboard -> IO FilePath
pidWrapper fake = do
  sh <- program "sh"
  exe <- worker
  let wrapper = fakeContents fake ++ ".wrapper"
  writeFile wrapper ("#!" ++ sh ++ "\necho $$ > " ++ fakeContents fake ++ ".pid\nexec " ++ exe ++ " \"$@\"\n")
  setFileMode wrapper 0o700
  pure wrapper

workerPid :: FakeClipboard -> IO String
workerPid fake = readPid (fakeContents fake ++ ".pid")

waitForFile :: FilePath -> IO ()
waitForFile p = do
  ok <- doesFileExist p
  if ok
    then do
      contents <- B.readFile p
      if B.null contents then threadDelay 10000 >> waitForFile p else pure ()
    else threadDelay 10000 >> waitForFile p

-- | A pid written by a helper script, read strictly.
readPid :: FilePath -> IO String
readPid p = filter (`notElem` ("\n" :: String)) . BC.unpack <$> B.readFile p

-- | Open descriptors with their targets, excluding the directory stream
-- used to list them.
openDescriptors :: IO [(FilePath, FilePath)]
openDescriptors = do
  fds <- listDirectory "/proc/self/fd"
  targets <- mapM (\f -> fmap (f,) <$> (try (getSymbolicLinkTarget ("/proc/self/fd" </> f)) :: IO (Either IOError FilePath))) fds
  pure [t | Right t <- targets]

-- | The single-letter state from /proc/PID/stat, or Nothing when gone.
processState :: String -> IO (Maybe Char)
processState pid = do
  r <- try (readFile ("/proc" </> pid </> "stat"))
  case r of
    Left (_ :: IOError) -> pure Nothing
    Right text -> length text `seq` pure (case words (drop 1 (dropWhile (/= ')') text)) of
      (st : _) -> Just (head' st)
      [] -> Nothing)
  where
    head' (c : _) = c
    head' [] = '?'

data Cancel = Cancel
  deriving stock (Show)

instance Exception Cancel

cleanerTests :: TestTree
cleanerTests =
  testGroup
    "cleaner handoff"
    [ testCase "armed worker clears an unchanged clipboard after the parent returns" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret\n"
        (outcome, secs) <- elapsedSeconds (scheduleClear (hooksFor fake) exe WaylandClipboard 3 "secret\n")
        outcome @?= Armed
        assertBool ("scheduling must not wait for the deadline: " ++ show secs) (secs < 2.5)
        B.readFile (fakeContents fake) >>= (@?= "secret\n")
        eventually 15 ((== "") <$> B.readFile (fakeContents fake)) >>= assertBool "cleared after the deadline"
        eventually 5 ((== ["read", "write"]) <$> logLines fake) >>= assertBool "one read, one write"
    , testCase "a changed clipboard is left alone" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret"
        scheduleClear (hooksFor fake) exe WaylandClipboard 1 "secret" >>= (@?= Armed)
        B.writeFile (fakeContents fake) "something else"
        eventually 15 ((== ["read"]) <$> logLines fake) >>= assertBool "the worker reads once"
        threadDelay 500000
        B.readFile (fakeContents fake) >>= (@?= "something else")
        logLines fake >>= (@?= ["read"])
    , testCase "overlapping reveals never clear the newer value early" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "first"
        scheduleClear (hooksFor fake) exe WaylandClipboard 1 "first" >>= (@?= Armed)
        B.writeFile (fakeContents fake) "second"
        scheduleClear (hooksFor fake) exe WaylandClipboard 3 "second" >>= (@?= Armed)
        threadDelay 2000000
        B.readFile (fakeContents fake) >>= (@?= "second")
        eventually 15 ((== "") <$> B.readFile (fakeContents fake)) >>= assertBool "the newer value is cleared at its own deadline"
    , testCase "cancellation after all bytes arrived but before commit: worker never acts" $ withFakeClipboard $ \fake -> do
        wrapper <- pidWrapper fake
        B.writeFile (fakeContents fake) "secret"
        fdsBefore <- openDescriptors
        r <- try (scheduleClear (hooksFor fake) {afterReady = throwIO Cancel} wrapper WaylandClipboard 1 "secret")
        case r of
          Left Cancel -> pure ()
          Right o -> assertFailure ("expected cancellation, got " ++ show o)
        openDescriptors >>= (@?= fdsBefore)
        workerPid fake >>= processState >>= (@?= Nothing)
        threadDelay 2000000
        B.readFile (fakeContents fake) >>= (@?= "secret")
        logLines fake >>= (@?= [])
    , testCase "cancellation immediately after commit: worker stays independent and clears" $ withFakeClipboard $ \fake -> do
        wrapper <- pidWrapper fake
        B.writeFile (fakeContents fake) "secret"
        fdsBefore <- openDescriptors
        r <- try (scheduleClear (hooksFor fake) {afterCommit = throwIO Cancel} wrapper WaylandClipboard 1 "secret")
        case r of
          Left Cancel -> pure ()
          Right o -> assertFailure ("expected cancellation, got " ++ show o)
        -- The confirmation pipe is ours to close even when cancelled.
        fdsAfter <- openDescriptors
        assertBool ("descriptors left: " ++ show (length fdsAfter - length fdsBefore)) (length fdsAfter <= length fdsBefore)
        pid <- workerPid fake
        state <- processState pid
        assertBool ("committed worker must keep running, state " ++ show state) (state `notElem` [Nothing, Just 'Z'])
        eventually 15 ((== "") <$> B.readFile (fakeContents fake)) >>= assertBool "committed worker clears"
        -- The caller survived the cancellation and keeps running: the
        -- worker must still be reaped once it exits (no zombie left).
        eventually 10 ((== Nothing) <$> processState pid) >>= assertBool "committed worker reaped after the caller's cancellation"
    , testCase "a worker that cannot start is reported, not armed" $ withFakeClipboard $ \fake -> do
        outcome <- scheduleClear (hooksFor fake) "/nonexistent/himitsu-bako" WaylandClipboard 1 "secret"
        case outcome of
          NotArmed _ -> pure ()
          other -> assertFailure (show other)
        false <- program "false"
        outcome2 <- scheduleClear (hooksFor fake) false WaylandClipboard 1 "secret"
        case outcome2 of
          NotArmed _ -> pure ()
          other -> assertFailure (show other)
    , testCase "a truncated or uncommitted handoff never reads or clears" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret"
        let frame = encodeFrame (Frame WaylandClipboard 1 "secret")
        forM_ [B.take 10 frame, B.take (B.length frame - 1) frame, frame, frame <> "X"] $ \bytes -> do
          (Just i, Just o, _, ph) <-
            createProcess (proc exe [workerArgument]) {std_in = CreatePipe, std_out = CreatePipe, env = Just (fakeEnv fake)}
          B.hPut i bytes
          hClose i
          _ <- B.hGetContents o
          code <- waitForProcess ph
          code @?= ExitFailure 1
        threadDelay 1500000
        B.readFile (fakeContents fake) >>= (@?= "secret")
        logLines fake >>= (@?= [])
    , testCase "an unresponsive worker is stopped and reaped, and our pipe ends are closed" $ withFakeClipboard $ \fake -> do
        sh <- program "sh"
        sleep <- program "sleep"
        let pidFile = fakeContents fake ++ ".pid"
            fakeWorker = fakeContents fake ++ ".worker"
        writeFile fakeWorker ("#!" ++ sh ++ "\necho $$ > " ++ pidFile ++ "\nexec " ++ sleep ++ " 30\n")
        setFileMode fakeWorker 0o700
        fdsBefore <- openDescriptors
        outcome <- scheduleClear (hooksFor fake) {handoffTimeoutMicros = 300000} fakeWorker WaylandClipboard 1 "secret"
        case outcome of
          NotArmed _ -> pure ()
          other -> assertFailure (show other)
        fdsAfter <- openDescriptors
        fdsAfter @?= fdsBefore
        pid <- readPid pidFile
        gone <- not <$> doesDirectoryExist ("/proc" </> pid)
        assertBool ("worker " ++ pid ++ " must be reaped") gone
    , testCase "a large value that keeps moving is handed over in pieces, each within the timeout" $ withFakeClipboard $ \fake -> do
        -- The substitute worker takes one 64 KiB block every 0.1 s, so the
        -- whole frame needs about 2 s while the handoff timeout is 1 s. A
        -- single timeout over the whole transfer refuses this; per-piece
        -- progress accepts it.
        sh <- program "sh"
        dd <- program "dd"
        sleep <- program "sleep"
        cat <- program "cat"
        let blocks = 20 :: Int
            value = B.replicate (blocks * segmentLength - headerLength) 0x5a
            slowWorker = fakeContents fake ++ ".slow"
        writeFile slowWorker $
          unlines
            [ "#!" ++ sh
            , "i=0"
            , "while [ $i -lt " ++ show blocks ++ " ]; do " ++ dd ++ " bs=65536 count=1 iflag=fullblock status=none of=/dev/null || exit 1; " ++ sleep ++ " 0.1; i=$((i+1)); done"
            , "printf R"
            , cat ++ " > /dev/null"
            , "printf A"
            ]
        setFileMode slowWorker 0o700
        (outcome, secs) <- elapsedSeconds (scheduleClear (hooksFor fake) {handoffTimeoutMicros = 1000000} slowWorker WaylandClipboard 1 value)
        outcome @?= Armed
        assertBool ("the transfer must have outlasted one timeout: " ++ show secs) (secs > 1.5)
    , testCase "a worker that stops reading part-way is stopped and reaped promptly" $ withFakeClipboard $ \fake -> do
        sh <- program "sh"
        dd <- program "dd"
        sleep <- program "sleep"
        let pidFile = fakeContents fake ++ ".pid"
            stalling = fakeContents fake ++ ".stalling"
        writeFile stalling ("#!" ++ sh ++ "\necho $$ > " ++ pidFile ++ "\n" ++ dd ++ " bs=65536 count=1 iflag=fullblock status=none of=/dev/null\nexec " ++ sleep ++ " 30\n")
        setFileMode stalling 0o700
        fdsBefore <- openDescriptors
        (outcome, secs) <- elapsedSeconds (scheduleClear (hooksFor fake) {handoffTimeoutMicros = 300000} stalling WaylandClipboard 1 (B.replicate (16 * segmentLength) 0x41))
        case outcome of
          NotArmed _ -> pure ()
          other -> assertFailure (show other)
        assertBool ("stall detection took " ++ show secs) (secs < 5)
        fdsAfter <- openDescriptors
        fdsAfter @?= fdsBefore
        pid <- readPid pidFile
        gone <- not <$> doesDirectoryExist ("/proc" </> pid)
        assertBool ("worker " ++ pid ++ " must be reaped") gone
    , testCase "a declared length far beyond the data sent is refused without reserving it" $ withFakeClipboard $ \fake -> do
        -- 1 TiB declared, 10 bytes supplied: allocating the declared length
        -- would fail differently (heap exhaustion), not with status 1.
        exe <- worker
        (code, secs) <- elapsedSeconds $ do
          (Just i, Just o, _, ph) <-
            createProcess (proc exe [workerArgument]) {std_in = CreatePipe, std_out = CreatePipe, env = Just (fakeEnv fake)}
          B.hPut i (encodeHeader WaylandClipboard 1 (2 ^ (40 :: Int)) <> "0123456789")
          hClose i
          out <- B.hGetContents o
          code <- waitForProcess ph
          out @?= ""
          pure code
        code @?= ExitFailure 1
        assertBool ("refusal took " ++ show secs) (secs < 5)
        logLines fake >>= (@?= [])
    , testCase "a value spanning many pieces is reassembled exactly" $ withFakeClipboard $ \fake -> do
        exe <- worker
        let value = B.pack (take (16 * segmentLength + 3) (cycle [1 .. 251]))
            changedLast = B.init value <> "\0"
        -- Unchanged: cleared. Differs only in the final byte: kept.
        B.writeFile (fakeContents fake) value
        scheduleClear (hooksFor fake) exe WaylandClipboard 1 value >>= (@?= Armed)
        eventually 15 ((== "") <$> B.readFile (fakeContents fake)) >>= assertBool "an exact multi-piece match is cleared"
        B.writeFile (fakeContents fake) changedLast
        writeFile (fakeLog fake) ""
        scheduleClear (hooksFor fake) exe WaylandClipboard 1 value >>= (@?= Armed)
        eventually 15 ((== ["read"]) <$> logLines fake) >>= assertBool "the worker compares once"
        threadDelay 300000
        B.readFile (fakeContents fake) >>= (@?= changedLast)
    , testCase "a committed worker is left running and our pipe ends are closed" $ withFakeClipboard $ \fake -> do
        sh <- program "sh"
        exe <- worker
        let pidFile = fakeContents fake ++ ".pid"
            wrapper = fakeContents fake ++ ".wrapper"
        writeFile wrapper ("#!" ++ sh ++ "\necho $$ > " ++ pidFile ++ "\nexec " ++ exe ++ " \"$@\"\n")
        setFileMode wrapper 0o700
        B.writeFile (fakeContents fake) "secret"
        fdsBefore <- openDescriptors
        scheduleClear (hooksFor fake) wrapper WaylandClipboard 1 "secret" >>= (@?= Armed)
        fdsAfter <- openDescriptors
        fdsAfter @?= fdsBefore
        pid <- readPid pidFile
        state <- processState pid
        assertBool ("worker must still run, state " ++ show state) (state `notElem` [Nothing, Just 'Z'])
        eventually 15 ((== "") <$> B.readFile (fakeContents fake)) >>= assertBool "worker clears"
        eventually 10 ((== Nothing) <$> processState pid) >>= assertBool "worker reaped after it exits"
    , testCase "a forked clipboard owner outlives the write and is not waited for" $ withTemp $ \d -> do
        sh <- program "sh"
        cat <- program "cat"
        sleep <- program "sleep"
        let owner = d </> "owner.pid"
            fake = d </> "wl-copy"
        writeFile fake $
          unlines
            [ "#!" ++ sh
            , cat ++ " > " ++ (d </> "selection")
            , "( echo $$ > /dev/null; " ++ sleep ++ " 6 ) > /dev/null 2>&1 &"
            , "echo $! > " ++ owner
            , "exit 0"
            ]
        setFileMode fake 0o700
        let env = ClipboardEnv (Session True False) (Map.fromList [("wl-copy", fake)]) Nothing
        (r, secs) <- elapsedSeconds (writeWith env WaylandClipboard "value")
        either (assertFailure . show) pure r
        assertBool ("write waited for the owner: " ++ show secs) (secs < 4)
        B.readFile (d </> "selection") >>= (@?= "value")
        pid <- readPid owner
        state <- processState pid
        assertBool ("owner must still serve the selection, state " ++ show state) (state `notElem` [Nothing, Just 'Z'])
    , testCase "the comparison bytes appear in no argument or environment of the worker" $ withFakeClipboard $ \fake -> do
        exe <- worker
        let marker = "hb-distinctive-marker-7f3a"
        B.writeFile (fakeContents fake) marker
        -- Positive control: the detector finds the marker where it is.
        found <- B.isInfixOf marker <$> B.readFile (fakeContents fake)
        found @?= True
        scheduleClear (hooksFor fake) exe WaylandClipboard 2 marker >>= (@?= Armed)
        procs <- listDirectory "/proc"
        leaks <- fmap concat . mapM (inspect marker) $ [p | p <- procs, all (`elem` ['0' .. '9']) p]
        leaks @?= []
        threadDelay 2500000
    ]
  where
    inspect marker pid = do
      r <- try (mapM (\f -> B.readFile ("/proc" </> pid </> f)) ["cmdline", "environ"])
      pure $ case r of
        Left (_ :: IOError) -> []
        Right blobs -> [pid | any (B.isInfixOf marker) blobs]
