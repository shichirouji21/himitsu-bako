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

import Control.Concurrent.Async (concurrently)
import Control.Exception (IOException, bracket, catch, handle, mask, onException, throwIO, try)
import Control.Monad (void, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Maybe (isNothing)
import GHC.IO.Exception (IOErrorType (..), IOException (..))
import HimitsuBako.Platform (forceKill, nullDevicePath)
import System.Directory (findExecutable)
import System.Exit (ExitCode (..))
import GHC.IO.Handle (hDuplicate)
import System.IO (Handle, IOMode (..), hClose, openBinaryFile)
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

instance Show RunFailure where
  show = \case
    LaunchFailed e -> "could not start: " ++ ioe_description e
    TimedOut -> "timed out"
    StreamFailed e -> "stream failure: " ++ ioe_description e

findProgram :: String -> IO (Maybe FilePath)
findProgram = findExecutable

-- | Run a tool to completion. Handles given through 'OutputTo' stay open
-- for the caller (the child receives a duplicate, because process closes
-- handles it is given).
runTool :: Spec -> IO (Either RunFailure Result)
runTool s0 =
  withOutput (specOutput s0) $ \output -> withNull $ \nullIn nullOut -> do
    let s = s0 {specOutput = output}
    let cp =
          (proc (specProgram s) (specArgs s))
            { std_in = case specInput s of
                NoInput -> UseHandle nullIn
                FeedBytes _ -> CreatePipe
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
        Right (mIn, mOut, mErr, ph) -> (`onException` reap ph) . restore $ do
          let feed = case (mIn, specInput s) of
                (Just h, FeedBytes bytes) -> ignoreVanished (B.hPut h bytes) >> ignoreVanished (hClose h)
                _ -> pure ()
              drain = maybe (pure B.empty) B.hGetContents
              body = do
                ((out, err), ()) <- concurrently (concurrently (drain mOut) (drain mErr)) feed
                code <- waitForProcess ph
                pure (Result code out err)
          outcome <- try (maybe (Just <$> body) (`timeout` body) (specTimeoutMicros s))
          case outcome of
            Right (Just result) -> pure (Right result)
            Right Nothing -> closeAll [mIn, mOut, mErr] >> reap ph >> pure (Left TimedOut)
            Left e -> closeAll [mIn, mOut, mErr] >> reap ph >> pure (Left (StreamFailed e))
  where
    withOutput (OutputTo h) act = bracket (hDuplicate h) (void . tryIO . hClose) (act . OutputTo)
    withOutput other act = act other
    withNull act =
      bracket (openBinaryFile nullDevicePath ReadMode) hClose $ \nullIn ->
        bracket (openBinaryFile nullDevicePath WriteMode) hClose $ \nullOut ->
          act nullIn nullOut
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

ignoreVanished :: IO () -> IO ()
ignoreVanished act =
  act `catch` \e -> case ioe_type e of
    ResourceVanished -> pure ()
    _ -> throwIO e

tryIO :: IO a -> IO (Either IOException a)
tryIO = try
