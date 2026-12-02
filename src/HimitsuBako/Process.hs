-- | Running external tools with binary standard streams.
--
-- Every child started here is owned until it has been reaped: input is fed
-- and output drained concurrently so that neither side can deadlock, the
-- exit status and every stream are checked, and on a timeout, an error or an
-- asynchronous exception the child is terminated, killed if necessary and
-- reaped. Streams that a tool's long-lived descendants could inherit (for
-- example the selection owner some Linux clipboard writers fork) are
-- connected to the null device rather than to a pipe or to the caller.
module HimitsuBako.Process
  ( Spec (..)
  , Input (..)
  , Output (..)
  , ErrorOutput (..)
  , Result (..)
  , RunFailure (..)
  , spec
  , runTool
  , findProgram
  ) where

import Control.Concurrent.Async (concurrently, wait, withAsync)
import Control.Exception (IOException, bracket, handle, mask, onException, throwIO, try)
import Control.Monad (void, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Maybe (isNothing)
import GHC.IO.Exception (IOErrorType (..), IOException (..))
import HimitsuBako.Platform (forceKill, inputPipe, nullDevicePath)
import System.Directory (findExecutable)
import System.Exit (ExitCode (..))
import GHC.IO.Handle (hDuplicate)
import System.IO (Handle, IOMode (..), hClose, hSetBinaryMode, openBinaryFile)
import System.Process
  ( CreateProcess (..)
  , ProcessHandle
  , StdStream (..)
  , createProcess
  , getProcessExitCode
  , proc
  , terminateProcess
  , waitForProcess
  )
import System.Timeout (timeout)

data Input = NoInput | FeedBytes ByteString

data Output = CaptureOutput | OutputTo Handle | DiscardOutput

data ErrorOutput = CaptureErrors | DiscardErrors | InheritErrors
  deriving stock (Eq)

data Spec = Spec
  { specProgram :: FilePath
  , specArgs :: [String]
  , specInput :: Input
  , specOutput :: Output
  , specErrors :: ErrorOutput
  , specTimeoutMicros :: Maybe Int
  , -- | Start the child without a controlling terminal (Unix: new session),
    -- so that it cannot prompt on the terminal.
    specDetachTerminal :: Bool
  , -- | A successful exit counts only if the child consumed all input.
    specRequireInput :: Bool
  }

spec :: FilePath -> [String] -> Spec
spec program args =
  Spec
    { specProgram = program
    , specArgs = args
    , specInput = NoInput
    , specOutput = CaptureOutput
    , specErrors = DiscardErrors
    , specTimeoutMicros = Nothing
    , specDetachTerminal = False
    , specRequireInput = True
    }

data Result = Result
  { resultExit :: ExitCode
  , resultOutput :: ByteString
  , resultErrors :: ByteString
  }

data RunFailure
  = LaunchFailed IOException
  | TimedOut
  | StreamFailed IOException
  | -- | Exited successfully without consuming all of its input.
    InputNotConsumed

instance Show RunFailure where
  show = \case
    LaunchFailed e -> "could not start: " ++ ioe_description e
    TimedOut -> "timed out"
    StreamFailed e -> "stream failure: " ++ ioe_description e
    InputNotConsumed -> "exited without reading all of its input"

findProgram :: String -> IO (Maybe FilePath)
findProgram = findExecutable

-- | Run a tool to completion. Handles given through 'OutputTo' stay open
-- for the caller (the child receives a duplicate, because process closes
-- handles it is given).
--
-- Input accounting: for 'FeedBytes' the parent keeps its own duplicate of
-- the pipe's read end. Once the child has exited, anything still in the
-- pipe was not consumed by it; the parent drains and counts that remainder
-- (which also releases a writer blocked on a full pipe). A child that exits
-- successfully without consuming all of its input is reported as
-- 'InputNotConsumed' when 'specRequireInput' is set, so a partial transfer
-- never counts as success.
runTool :: Spec -> IO (Either RunFailure Result)
runTool s0 =
  withOutput (specOutput s0) $ \output -> withNull $ \nullIn nullOut -> withInput (specInput s0) $ \input -> do
    let s = s0 {specOutput = output}
    let cp =
          (proc (specProgram s) (specArgs s))
            { std_in = maybe (UseHandle nullIn) (\(childEnd, _, _) -> UseHandle childEnd) input
            , std_out = case specOutput s of
                CaptureOutput -> CreatePipe
                OutputTo h -> UseHandle h
                DiscardOutput -> UseHandle nullOut
            , std_err = case specErrors s of
                CaptureErrors -> CreatePipe
                DiscardErrors -> UseHandle nullOut
                InheritErrors -> Inherit
            , close_fds = True
            , new_session = specDetachTerminal s
            }
    mask $ \restore -> do
      started <- try (createProcess cp)
      case started of
        Left e -> pure (Left (LaunchFailed e))
        Right (_, mOut, mErr, ph) -> (`onException` (closeAll [mOut, mErr] >> reap ph)) . restore $ do
          let bytesToFeed = case specInput s of
                FeedBytes bytes -> bytes
                NoInput -> B.empty
              feed = case input of
                Just (_, writeEnd, _) -> do
                  r <- tryIO (B.hPut writeEnd bytesToFeed >> hClose writeEnd)
                  case r of
                    Right () -> pure True
                    Left e
                      | ioe_type e == ResourceVanished -> void (tryIO (hClose writeEnd)) >> pure False
                      | otherwise -> throwIO e
                Nothing -> pure True
              remainder = case input of
                Just (_, _, keep) -> B.length <$> B.hGetContents keep
                Nothing -> pure 0
              drain = maybe (pure B.empty) B.hGetContents
              body = withAsync feed $ \feeder -> do
                (out, err) <- concurrently (drain mOut) (drain mErr)
                code <- waitForProcess ph
                left <- remainder
                written <- wait feeder
                pure (Result code out err, written && left == 0)
          outcome <- try (maybe (Just <$> body) (`timeout` body) (specTimeoutMicros s))
          let closeInput = maybe (pure ()) (\(_, w, k) -> closeAll [Just w, Just k]) input
          case outcome of
            Right (Just (result, consumed))
              | resultExit result == ExitSuccess && specRequireInput s && not consumed -> pure (Left InputNotConsumed)
              | otherwise -> pure (Right result)
            Right Nothing -> closeInput >> closeAll [mOut, mErr] >> reap ph >> pure (Left TimedOut)
            Left e -> closeInput >> closeAll [mOut, mErr] >> reap ph >> pure (Left (StreamFailed e))
  where
    withOutput (OutputTo h) act = bracket (hDuplicate h) (void . tryIO . hClose) (act . OutputTo)
    withOutput other act = act other
    withNull act =
      bracket (openBinaryFile nullDevicePath ReadMode) hClose $ \nullIn ->
        bracket (openBinaryFile nullDevicePath WriteMode) hClose $ \nullOut ->
          act nullIn nullOut
    -- The child's end is closed by createProcess; the parent keeps the write
    -- end and a duplicate of the read end for accounting.
    withInput NoInput act = act Nothing
    withInput (FeedBytes _) act =
      bracket
        ( do
            (readEnd, writeEnd) <- inputPipe
            keep <- hDuplicate readEnd
            mapM_ (`hSetBinaryMode` True) [readEnd, writeEnd, keep]
            pure (readEnd, writeEnd, keep)
        )
        (\(r, w, k) -> closeAll [Just r, Just w, Just k])
        (act . Just)
    closeAll = mapM_ (maybe (pure ()) (void . tryIO . hClose))

-- | Terminate, then kill after a short grace period, and reap.
reap :: ProcessHandle -> IO ()
reap ph = handle ignoreAll $ do
  done <- getProcessExitCode ph
  when (isNothing done) $ do
    terminateProcess ph
    exited <- timeout 500000 (waitForProcess ph)
    when (isNothing exited) $ do
      forceKill ph
      void (waitForProcess ph)
  where
    ignoreAll :: IOException -> IO ()
    ignoreAll _ = pure ()

tryIO :: IO a -> IO (Either IOException a)
tryIO = try
