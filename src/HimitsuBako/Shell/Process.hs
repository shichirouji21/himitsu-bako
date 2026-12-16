-- | R2 and R3: the one function that starts a process, and the only places
-- that signal one.
--
-- Every child starts here, by an absolute path (C13-resolved, or the path the
-- operating system reports for this executable), with the command's own
-- environment; D15's single override is applied here and nowhere else.
-- There is no shell. The process library's descriptor-closing loop is not
-- used (it tries every possible descriptor, which is slow with a high limit);
-- instead, under one lock held
-- across both steps, every open descriptor above 2 is marked close-on-exec
-- from the operating system's own listing, then the child is started. If the
-- listing cannot be read, no child is started.
module HimitsuBako.Shell.Process
  ( Spawner
  , newSpawner
  , In (..)
  , Out (..)
  , Child
  , childIn
  , childOut
  , childErr
  , ChildExit (..)
  , spawn
  , waitChild
  , closeSpawner
  , detach
  , stopOne
  , stopAll
  , signalName
  ) where

import Control.Concurrent (forkIO, threadDelay)
import Control.Concurrent.MVar (MVar, modifyMVar_, newEmptyMVar, newMVar, putMVar, readMVar, withMVar)
import Control.Exception (IOException, SomeException, mask_, try, uninterruptibleMask_)
import Control.Monad (filterM, forM_)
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
import qualified System.Posix.Env.ByteString as Env (getEnvironmentPrim)

import HimitsuBako.Core.Error (ioCause)
import HimitsuBako.Core.FsString (toFsString)
import HimitsuBako.Core.Location (parseEnviron)

-- | The lock held across the close-on-exec pass and the start, whether children may still start (False once the
-- command is ending), and the children alive (for C2's cleanup, A7).
data Spawner = Spawner
  { spLock :: MVar Bool
  , spLive :: MVar (Map.Map CPid ProcessHandle)
  }

newSpawner :: IO Spawner
newSpawner = Spawner <$> newMVar True <*> newMVar Map.empty

-- | No child starts after this returns: starts happen under the same lock.
closeSpawner :: Spawner -> IO ()
closeSpawner sp = modifyMVar_ (spLock sp) (const (pure False))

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
          vars <- parseEnviron <$> Env.getEnvironmentPrim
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
        withMVar (spLock sp) $ \open -> mask_ $
          if not open
            then pure (Left (BC.pack "the command is ending"))
            else do
              marked <- cloexecAll
              case marked of
                Left why -> pure (Left why)
                Right () -> do
                  (hi, ho, he, ph) <- createProcess cp
                  pid <- getPid ph
                  forM_ pid $ \p -> modifyMVar_ (spLive sp) (pure . Map.insert p ph)
                  pure (Right (Child hi ho he ph pid))
      pure $ case r of
        -- Go's form for a start that fails (C10, D8): "fork/exec <path>: <cause>".
        Left err -> Left (BC.pack "fork/exec " <> exe <> BC.pack ": " <> ioCause (show (err :: IOException)))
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

-- | The child is no longer the command's: a signal's cleanup and the
-- command's own end leave it alone (the cleaner after a completed handoff).
detach :: Spawner -> Child -> IO ()
detach sp c = forM_ (childPid c) $ \p -> modifyMVar_ (spLive sp) (pure . Map.delete p)

-- | R3: end the children given, by process id (never a group, 0 or -1):
-- SIGTERM to each still running, up to 1 s for them to go, SIGKILL to the
-- rest, and up to `killRounds` x 20 ms for those to be reaped.
endChildren :: Int -> [(CPid, ProcessHandle)] -> IO ()
endChildren killRounds cs = do
  running <- filterM (\(_, ph) -> (== Nothing) <$> getProcessExitCode ph) cs
  forM_ running $ \(pid, _) -> try (signalProcess sigTERM pid) :: IO (Either IOException ())
  rest <- waitGone 50 running
  forM_ rest $ \(pid, _) -> try (signalProcess sigKILL pid) :: IO (Either IOException ())
  _ <- waitGone killRounds rest
  pure ()
  where
    -- Up to n rounds of 20 ms; the children not yet gone.
    waitGone :: Int -> [(CPid, ProcessHandle)] -> IO [(CPid, ProcessHandle)]
    waitGone n xs = do
      alive <- filterM (\(_, ph) -> (== Nothing) <$> getProcessExitCode ph) xs
      if null alive || n <= 0 then pure alive else threadDelay 20000 >> waitGone (n - 1) alive

-- | End one child (a tool past its bound, a cleaner whose handoff failed).
-- The process id comes from the child itself: Child is exported without its
-- constructor, so no caller can name another process (R3). It takes at most
-- 2 s (SIGTERM, 1 s, SIGKILL, 1 s to be reaped) and cannot be interrupted, so
-- a bound running out during a stop does not start the stop again (CL4).
stopOne :: Spawner -> Child -> IO ()
stopOne sp c = uninterruptibleMask_ $ forM_ (childPid c) $ \p -> do
  endChildren 50 [(p, childHandle c)]
  modifyMVar_ (spLive sp) (pure . Map.delete p)

-- | End every child still alive. Call after 'closeSpawner', so the set is
-- complete.
stopAll :: Spawner -> IO ()
stopAll sp = do
  live <- Map.toList <$> readMVar (spLive sp)
  endChildren 250 live
  modifyMVar_ (spLive sp) (const (pure Map.empty))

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
