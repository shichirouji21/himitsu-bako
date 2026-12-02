-- | Delayed conditional clipboard clearing by a detached instance of this
-- executable.
--
-- The parent hands the comparison bytes to the worker over an anonymous
-- pipe (never through arguments, the environment or a file). The handoff is
-- two-phase: the worker validates the complete frame and answers READY; the
-- parent then commits. Before the commit the parent owns the worker and
-- terminates it on any failure or cancellation, and the worker itself
-- refuses to act without a commit. After the commit the worker is
-- intentionally independent and the parent never touches it again. The
-- parent reports a scheduled clear only after the worker confirms it is
-- armed.
--
-- Ownership: from spawn until the commit transition has completed, the
-- parent owns the worker. Any failure or cancellation in that interval,
-- including one that interrupts delivery of the commit, closes both pipe
-- ends and terminates and reaps the worker; independently, the worker never
-- acts unless it has read the commit byte followed by end of input. The
-- commit transition (write the commit byte, close the pipe, record the
-- commitment) runs with asynchronous exceptions blocked, so a cancellation
-- lands strictly before it (worker stopped) or strictly after it (worker
-- independent). Afterwards the parent only reads the confirmation, closes
-- its read end and reaps the worker in the background if and when it
-- exits; it never signals it.
module HimitsuBako.Cleaner
  ( workerArgument
  , HandoffHooks (..)
  , noHooks
  , ScheduleOutcome (..)
  , scheduleClear
  , runWorker
  ) where

import Control.Concurrent (forkIO, threadDelay)
import Control.Exception (IOException, SomeException, mask, onException, try, uninterruptibleMask_)
import Control.Monad (void, when)
import qualified Data.ByteString as B
import Data.IORef (newIORef, readIORef, writeIORef)
import Data.Maybe (isNothing)
import GHC.Clock (getMonotonicTimeNSec)
import HimitsuBako.Backend (Backend, matchingReader)
import HimitsuBako.CleanerPolicy
import HimitsuBako.CleanerProtocol
import HimitsuBako.Clipboard
import HimitsuBako.Platform (closeFdsOnSpawn, detachProcess, detachStandardStreams, forceKill, isolateDescriptors, openNullDevice)
import Numeric.Natural (Natural)
import System.Exit (ExitCode (..))
import System.IO (BufferMode (..), Handle, IOMode (..), hClose, hFlush, hSetBinaryMode, hSetBuffering, stdin, stdout)
import System.Process
import System.Timeout (timeout)

-- | The hidden first argument that starts a worker.
workerArgument :: String
workerArgument = "--internal-clipboard-cleaner"

-- | Test seams at the two handoff boundaries and for the worker's
-- environment; production uses 'noHooks' (the worker inherits ours).
data HandoffHooks = HandoffHooks
  { afterReady :: IO ()
  , afterCommit :: IO ()
  , workerEnvironment :: Maybe [(String, String)]
  , handoffTimeoutMicros :: Int
  }

noHooks :: HandoffHooks
noHooks = HandoffHooks (pure ()) (pure ()) Nothing (10 * 1000000)

data ScheduleOutcome
  = Armed
  | -- | The worker was not committed and has been stopped.
    NotArmed String
  | -- | Committed, but the worker did not confirm in time.
    Unconfirmed
  deriving stock (Eq, Show)

scheduleClear :: HandoffHooks -> FilePath -> Backend -> Natural -> B.ByteString -> IO ScheduleOutcome
scheduleClear hooks exe backend seconds value =
  mask $ \restore -> do
    nullErr <- try (openNullDevice WriteMode)
    case nullErr of
      Left (e :: IOException) -> pure (NotArmed (show e))
      Right errSink -> do
        let cp =
              detachProcess
                (proc exe [workerArgument])
                  { std_in = CreatePipe
                  , std_out = CreatePipe
                  , std_err = UseHandle errSink
                  , close_fds = closeFdsOnSpawn
                  , env = workerEnvironment hooks
                  }
        isolation <- if closeFdsOnSpawn then pure (Right ()) else isolateDescriptors
        started <- case isolation of
          Left why -> pure (Left ("could not start the cleaner: " ++ why))
          Right () -> either (\(e :: IOException) -> Left ("could not start the cleaner: " ++ show e)) Right <$> try (createProcess cp)
        hClose errSink
        case started of
          Left why -> pure (NotArmed why)
          Right (Just toWorker, Just fromWorker, _, ph) -> do
            committed <- newIORef False
            -- After the commit the worker is independent: it is reaped in
            -- the background whenever it exits, on the normal path and when
            -- the caller is cancelled, and never signalled.
            let reapLater = void (forkIO (void (tryIO (waitForProcess ph))))
                abandon = do
                  isCommitted <- readIORef committed
                  closeQuietly toWorker
                  closeQuietly fromWorker
                  if isCommitted then reapLater else stopWorker ph
            outcome <- restore (handshake toWorker fromWorker committed) `onException` abandon
            let release = closeQuietly fromWorker >> reapLater
            case outcome of
              Armed -> release >> pure Armed
              Unconfirmed -> release >> pure Unconfirmed
              NotArmed why -> abandon >> pure (NotArmed why)
          Right (_, _, _, ph) -> stopWorker ph >> pure (NotArmed "the cleaner has no pipes")
  where
    handshake toWorker fromWorker committed = do
      hSetBinaryMode toWorker True
      hSetBinaryMode fromWorker True
      -- Unbuffered, so an abandoned write leaves nothing for the close to
      -- flush into a pipe nobody reads.
      hSetBuffering toWorker NoBuffering
      -- The frame goes in pieces, each of which must be accepted within the
      -- handoff timeout: a worker that stops reading is detected promptly,
      -- while a large value that keeps moving is not cut off.
      let within :: IO a -> IO (Maybe a)
          within = timeout (handoffTimeoutMicros hooks)
          deliver = \case
            [] -> within (B.hGet fromWorker 1)
            piece : rest -> within (B.hPut toWorker piece) >>= maybe (pure Nothing) (const (deliver rest))
      sent <- try (deliver (encodeHeader backend seconds (B.length value) : segments value))
      case sent of
        Right (Just reply) | reply == B.singleton readyByte -> do
          afterReady hooks
          -- The commit transition: delivered and recorded with asynchronous
          -- exceptions blocked. One byte into a pipe whose reader has
          -- consumed the frame, then a close with nothing buffered, cannot
          -- block.
          commit <- try . uninterruptibleMask_ $ do
            B.hPut toWorker (B.singleton commitByte)
            hClose toWorker
            writeIORef committed True
          case commit of
            Left (e :: IOException) -> pure (NotArmed ("the cleaner stopped before it was committed: " ++ show e))
            Right () -> do
              afterCommit hooks
              ack <- tryIO (timeout (handoffTimeoutMicros hooks) (B.hGet fromWorker 1))
              pure $ case ack of
                Right (Just reply') | reply' == B.singleton armedByte -> Armed
                _ -> Unconfirmed
        Right _ -> pure (NotArmed "the cleaner did not become ready")
        Left (e :: IOException) -> pure (NotArmed ("the cleaner did not accept the handoff: " ++ show e))

tryIO :: IO a -> IO (Either IOException a)
tryIO = try

closeQuietly :: Handle -> IO ()
closeQuietly h = void (try (hClose h) :: IO (Either IOException ()))

-- | Stop and reap an uncommitted worker. Closing its input already makes it
-- exit; termination covers a worker that is stuck.
stopWorker :: ProcessHandle -> IO ()
stopWorker ph = do
  r <- try $ do
    exited <- timeout 1000000 (waitForProcess ph)
    when (isNothing exited) $ do
      terminateProcess ph
      again <- timeout 1000000 (waitForProcess ph)
      when (isNothing again) (forceKill ph >> void (waitForProcess ph))
  case r of
    Left (_ :: SomeException) -> pure ()
    Right () -> pure ()

handoffMicros :: Int
handoffMicros = 10 * 1000000

-- | The worker: receive and validate the frame, acknowledge, require the
-- commit followed by end of input, confirm, then wait and clear only an
-- exact match through the backend that wrote.
runWorker :: IO ExitCode
runWorker = do
  hSetBinaryMode stdin True
  hSetBinaryMode stdout True
  received <- tryIO receive
  case received of
    Right (Just frame) -> do
      acknowledged <- try $ do
        B.hPut stdout (B.singleton readyByte)
        hFlush stdout
      case acknowledged of
        Left (_ :: IOException) -> pure (ExitFailure 1)
        Right () -> do
          commit <- tryIO (timeout handoffMicros ((,) <$> B.hGet stdin 1 <*> B.hGet stdin 1))
          case commit of
            Right (Just (c, rest)) | c == B.singleton commitByte && B.null rest -> do
              -- Committed. Confirm, release the pipes and act independently.
              _ <- try (B.hPut stdout (B.singleton armedByte) >> hFlush stdout) :: IO (Either IOException ())
              -- Release the pipes by pointing the standard descriptors at
              -- the null device (closing them would let later descriptors
              -- take standard slots).
              _ <- tryIO detachStandardStreams
              waitAndClear frame
              pure ExitSuccess
            _ -> pure (ExitFailure 1)
    _ -> pure (ExitFailure 1)
  where
    receive = do
      header <- readExactly headerLength
      case decodeHeader <$> header of
        Just (Right (backend, seconds, len)) -> fmap (Frame backend seconds) <$> readExactly len
        _ -> pure Nothing

-- | Exactly @n@ bytes of standard input, read in pieces of at most
-- 'segmentLength', each within the handoff timeout. 'Nothing' on end of
-- input or a sender that stalls. Memory grows only with bytes received,
-- never with a declared length.
readExactly :: Int -> IO (Maybe B.ByteString)
readExactly = go []
  where
    go acc 0 = pure (Just (B.concat (reverse acc)))
    go acc remaining = do
      piece <- timeout handoffMicros (B.hGetSome stdin (min segmentLength remaining))
      case piece of
        Just p | not (B.null p) -> go (p : acc) (remaining - B.length p)
        _ -> pure Nothing

waitAndClear :: Frame -> IO ()
waitAndClear frame = do
  start <- getMonotonicTimeNSec
  let deadline = deadlineNanos (toInteger start) (frameTimeoutSeconds frame)
      sleepUntil = do
        now <- getMonotonicTimeNSec
        let micros = remainingMicros deadline (toInteger now)
        when (micros > 0) (threadDelay micros >> sleepUntil)
  sleepUntil
  env <- observeClipboardEnv
  case matchingReader (frameBackend frame) (`elem` availableNames env) of
    Nothing -> pure ()
    Just reader -> do
      observed <- readWith env reader
      let observation = either (const ObservationFailed) ObservedContents observed
      case decideClear (frameValue frame) observation of
        ClearClipboard -> void (writeWith env (frameBackend frame) B.empty)
        LeaveClipboard -> pure ()
  where
    availableNames = clipboardProgramNames
