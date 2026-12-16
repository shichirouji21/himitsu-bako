-- | R2 and R3: the one function that starts a process, and the only places
-- that signal one.
--
-- Every child starts here, by an absolute path (C13-resolved, or the path the
-- operating system reports for this executable), with the command's own
-- environment; D15's single override is applied here and nowhere else.
-- There is no shell. Ruling (b) of the cp-baseline review: the process
-- library's descriptor-closing loop is not used; instead, under one lock held
-- across both steps, every open descriptor above 2 is marked close-on-exec
-- from the operating system's own listing, then the child is started. If the
-- listing cannot be read, no child is started.
module HimitsuBako.Shell.Process
  ( Spawner
  , newSpawner
  , In (..)
  , Out (..)
  , Child (..)
  , ChildExit (..)
  , spawn
  , waitChild
  , stopChild
  , stopAll
  , signalName
  ) where

import Control.Concurrent (forkIO, threadDelay)
import Control.Concurrent.MVar (MVar, modifyMVar_, newEmptyMVar, newMVar, putMVar, readMVar, takeMVar, withMVar)
import Control.Exception (IOException, SomeException, mask_, try)
import Control.Monad (forM_, unless)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (isPrefixOf)
import qualified Data.ByteString.Char8 as BC (pack)
import qualified Data.Map.Strict as Map
import System.Directory (listDirectory)
import System.Exit (ExitCode (..))
import System.IO (Handle)
import System.Posix.IO (FdOption (CloseOnExec), OpenFileFlags (cloexec), OpenMode (ReadOnly, WriteOnly), defaultFileFlags, fdToHandle, openFd, setFdOption)
import System.Posix.Signals (sigKILL, sigTERM, signalProcess)
import System.Posix.Types (CPid, Fd (..))
import System.Process
  ( CreateProcess (..)
  , ProcessHandle
  , StdStream (..)
  , createProcess
  , getPid
  , getProcessExitCode
  , proc
  , waitForProcess
  )
import qualified System.Posix.Env.ByteString as Env (getEnvironment)

import HimitsuBako.Core.FsString (toFsString)

-- | The lock of ruling (b) and the children alive (for C2's cleanup, A7).
data Spawner = Spawner
  { spLock :: MVar ()
  , spLive :: MVar (Map.Map CPid ProcessHandle)
  }

newSpawner :: IO Spawner
newSpawner = Spawner <$> newMVar () <*> newMVar Map.empty

data In = InNull | InPipe
data Out = OutInherit | OutPipe | OutNull

data Child = Child
  { childIn :: Maybe Handle
  , childOut :: Maybe Handle
  , childErr :: Maybe Handle
  , childHandle :: ProcessHandle
  , childPid :: Maybe CPid
  }

data ChildExit = Exited Int | Signalled Int
  deriving (Eq, Show)

-- | R2. Left: the start failed (the reason, for messages).
spawn :: Spawner -> ByteString -> [ByteString] -> Maybe (ByteString, ByteString) -> In -> Out -> Out -> Bool -> IO (Either ByteString Child)
spawn sp exe args override i o e newSession
  | not (BC.pack "/" `B.isPrefixOf` exe) = pure (Left (BC.pack "not an absolute path"))
  | otherwise = do
      env <- case override of
        Nothing -> pure Nothing
        Just (k, v) -> do
          vars <- Env.getEnvironment
          pure (Just [(toFsString a, toFsString b) | (a, b) <- (k, v) : filter ((/= k) . fst) vars])
      -- The null device: the one write-open outside the files module (R1).
      let nullDev mode = do
            fd <- openFd "/dev/null" mode defaultFileFlags {cloexec = True}
            UseHandle <$> fdToHandle fd
          stream x = case x of
            OutInherit -> pure Inherit
            OutPipe -> pure CreatePipe
            OutNull -> nullDev WriteOnly
      r <- try $ do
        so <- stream o
        se <- stream e
        si <- case i of
          InNull -> nullDev ReadOnly
          InPipe -> pure CreatePipe
        let cp =
              (proc (toFsString exe) (map toFsString args))
                { std_in = si
                , std_out = so
                , std_err = se
                , close_fds = False
                , new_session = newSession
                , delegate_ctlc = False
                , env = env
                }
        withMVar (spLock sp) $ \_ -> mask_ $ do
          marked <- cloexecAll
          case marked of
            Left why -> pure (Left why)
            Right () -> do
              (hi, ho, he, ph) <- createProcess cp
              pid <- getPid ph
              forM_ pid $ \p -> modifyMVar_ (spLive sp) (pure . Map.insert p ph)
              pure (Right (Child hi ho he ph pid))
      pure $ case r of
        Left err -> Left (BC.pack (show (err :: IOException)))
        Right x -> x

-- | Every descriptor above 2 close-on-exec, from /dev/fd. Called under the lock.
cloexecAll :: IO (Either ByteString ())
cloexecAll = do
  r <- try (listDirectory "/dev/fd")
  case r of
    Left err -> pure (Left (BC.pack ("cannot list /dev/fd: " ++ show (err :: IOException))))
    Right names -> do
      forM_ names $ \n -> case reads n of
        [(fd, "")] | fd > (2 :: Int) -> do
          _ <- try (setFdOption (Fd (fromIntegral fd)) CloseOnExec True) :: IO (Either IOException ())
          pure ()
        _ -> pure ()
      pure (Right ())

-- | Wait in a helper thread, so that the caller stays interruptible (C2).
waitChild :: Spawner -> Child -> IO ChildExit
waitChild sp c = do
  box <- newEmptyMVar
  _ <- forkIO (try (waitForProcess (childHandle c)) >>= putMVar box)
  r <- readMVar box
  forM_ (childPid c) $ \p -> modifyMVar_ (spLive sp) (pure . Map.delete p)
  pure $ case r of
    Left (_ :: SomeException) -> Exited 255
    Right ExitSuccess -> Exited 0
    Right (ExitFailure n)
      | n < 0 -> Signalled (negate n)
      | otherwise -> Exited n

-- | R3: SIGTERM to this child by its process id, then SIGKILL after the bound;
-- reaped. Never a group, 0 or -1.
stopChild :: Int -> CPid -> ProcessHandle -> IO ()
stopChild boundMs pid ph = do
  done <- getProcessExitCode ph
  case done of
    Just _ -> pure ()
    Nothing -> do
      _ <- try (signalProcess sigTERM pid) :: IO (Either IOException ())
      gone <- poll (boundMs `div` 20)
      unless gone $ do
        _ <- try (signalProcess sigKILL pid) :: IO (Either IOException ())
        _ <- poll 250
        pure ()
  where
    poll :: Int -> IO Bool
    poll 0 = pure False
    poll n = do
      x <- getProcessExitCode ph
      case x of
        Just _ -> pure True
        Nothing -> threadDelay 20000 >> poll (n - 1)

-- | Stop every child still alive (on a signal or an error path).
stopAll :: Spawner -> IO ()
stopAll sp = do
  live <- takeMVar (spLive sp)
  putMVar (spLive sp) Map.empty
  forM_ (Map.toList live) $ \(pid, ph) -> stopChild 1000 pid ph

-- | Go's names of signals, for "signal: <name>" (C10; others may differ: D8).
signalName :: Int -> ByteString
signalName n = BC.pack $ case n of
  1 -> "hangup"
  2 -> "interrupt"
  3 -> "quit"
  4 -> "illegal instruction"
  5 -> "trace/breakpoint trap"
  6 -> "aborted"
  8 -> "floating point exception"
  9 -> "killed"
  11 -> "segmentation fault"
  13 -> "broken pipe"
  14 -> "alarm clock"
  15 -> "terminated"
  _ -> "signal " ++ show n
