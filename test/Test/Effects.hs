-- | Tests of the I/O shell against the real operating system: subprocess
-- ownership, file primitives, the mutation lock and the cleaner handoff.
-- Clipboard effects use substitute tools on a private PATH, with session
-- variables that name no real display, so no test can reach a desktop
-- clipboard.
module Test.Effects (effectTests) where

import Control.Concurrent (threadDelay)
import Control.Exception (Exception, throwIO, try)
import Control.Monad (forM_)
import qualified Data.ByteString as B
import Data.Maybe (fromMaybe, isJust)
import GHC.Clock (getMonotonicTimeNSec)
import HimitsuBako.Backend (Backend (..))
import HimitsuBako.Cleaner
import HimitsuBako.CleanerProtocol (Frame (..), encodeFrame)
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
    [ processTests
    , fileTests
    , lockTests
    , cleanerTests
    ]

withTemp :: (FilePath -> IO a) -> IO a
withTemp act = withSystemTempDirectory "hb-test" $ \d -> setFileMode d 0o700 >> act d

program :: String -> IO FilePath
program name = fromMaybe (error ("test needs " ++ name)) <$> findExecutable name

elapsedSeconds :: IO a -> IO (a, Double)
elapsedSeconds act = do
  t0 <- getMonotonicTimeNSec
  r <- act
  t1 <- getMonotonicTimeNSec
  pure (r, fromIntegral (t1 - t0) / 1e9)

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
    , testCase "a child that stops reading does not deadlock the feeder" $ do
        sh <- program "sh"
        Right r <- runTool (spec sh ["-c", "exit 0"]) {specInput = FeedBytes (B.replicate (4 * 1024 * 1024) 65), specTimeoutMicros = Just 10000000}
        resultExit r @?= ExitSuccess
    , testCase "timeout terminates and reaps the child promptly" $ do
        sh <- program "sh"
        (r, secs) <- elapsedSeconds (runTool (spec sh ["-c", "trap '' TERM; sleep 30"]) {specTimeoutMicros = Just 200000})
        case r of
          Left TimedOut -> pure ()
          _ -> assertFailure "expected a timeout"
        assertBool ("took " ++ show secs) (secs < 5)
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
        B.writeFile (d </> "stage") "new"
        B.writeFile (d </> "final") "old"
        publishNoClobber (d </> "stage") (d </> "final") >>= (@?= Left ())
        B.readFile (d </> "final") >>= (@?= "old")
        doesFileExist (d </> "stage") >>= (@?= True)
        B.writeFile (d </> "stage2") "two"
        publishNoClobber (d </> "stage2") (d </> "fresh") >>= (@?= Right ())
        B.readFile (d </> "fresh") >>= (@?= "two")
        doesFileExist (d </> "stage2") >>= (@?= False)
    , testCase "replacement keeps an independent hard link and never writes through an alias" $ withTemp $ \d -> do
        B.writeFile (d </> "identity") "KEY"
        PF.createLink (d </> "identity") (d </> "hard")
        createSymbolicLink (d </> "identity") (d </> "soft")
        forM_ ["hard", "soft"] $ \alias -> do
          B.writeFile (d </> "stage") "RECIPIENT"
          publishReplace (d </> "stage") (d </> alias)
          B.readFile (d </> alias) >>= (@?= "RECIPIENT")
          B.readFile (d </> "identity") >>= (@?= "KEY")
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
        (outcome, secs) <- elapsedSeconds (scheduleClear (hooksFor fake) exe WaylandClipboard 1 "secret\n")
        outcome @?= Armed
        assertBool ("scheduling must not wait for the deadline: " ++ show secs) (secs < 0.9)
        B.readFile (fakeContents fake) >>= (@?= "secret\n")
        threadDelay 2000000
        B.readFile (fakeContents fake) >>= (@?= "")
        logLines fake >>= (@?= ["read", "write"])
    , testCase "a changed clipboard is left alone" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret"
        scheduleClear (hooksFor fake) exe WaylandClipboard 1 "secret" >>= (@?= Armed)
        B.writeFile (fakeContents fake) "something else"
        threadDelay 2000000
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
        threadDelay 2500000
        B.readFile (fakeContents fake) >>= (@?= "")
    , testCase "cancellation after all bytes arrived but before commit: worker never acts" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret"
        r <- try (scheduleClear (hooksFor fake) {afterReady = throwIO Cancel} exe WaylandClipboard 1 "secret")
        case r of
          Left Cancel -> pure ()
          Right o -> assertFailure ("expected cancellation, got " ++ show o)
        threadDelay 2000000
        B.readFile (fakeContents fake) >>= (@?= "secret")
        logLines fake >>= (@?= [])
    , testCase "cancellation immediately after commit: worker stays independent and clears" $ withFakeClipboard $ \fake -> do
        exe <- worker
        B.writeFile (fakeContents fake) "secret"
        r <- try (scheduleClear (hooksFor fake) {afterCommit = throwIO Cancel} exe WaylandClipboard 1 "secret")
        case r of
          Left Cancel -> pure ()
          Right o -> assertFailure ("expected cancellation, got " ++ show o)
        threadDelay 2000000
        B.readFile (fakeContents fake) >>= (@?= "")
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
