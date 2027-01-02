-- | The command's lifetime (C2, A7, W1, W2, D12): one owner decides that the
-- command is ending, and nothing outlives that decision.
--
-- The phase is Running until the first of: a caught SIGINT, SIGTERM or SIGHUP
-- (Stopping), or the command's own end (Finishing). Leaving Running closes
-- the spawner under its lock, so no child starts afterwards; every child still
-- alive is stopped and reaped; every registered temporary file is removed; a
-- terminal that a tool had changed gets its settings back.
-- A caught signal then ends the process by that signal, with no output;
-- later signals change nothing, and a signal during Finishing ends the process
-- by it at once. Output is written only while Running; a write that fails
-- (a closed stdout or stderr) ends the command quietly with status 1 (D12).
-- The self-signal in 'dieBy' is R3's one exception.
module HimitsuBako.Shell.Signals
  ( Lifecycle
  , newLifecycle
  , installHandlers
  , emit
  , guardTemp
  , guardOwn
  , releaseTemp
  , releaseWith
  , keeping
  , restoringTerminal
  , finish
  , interrupted
  , dieBy
  ) where

import Control.Concurrent (threadDelay)
import Control.Concurrent.MVar (MVar, modifyMVar, modifyMVar_, newMVar, readMVar)
import Control.Exception (IOException, SomeException, try)
import Control.Monad (forM_, forever, void)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hPut)
import qualified Data.Map.Strict as Map
import System.Exit (ExitCode (..))
import System.IO (Handle)
import System.Posix.Process (exitImmediately)
import System.Posix.Signals (Handler (Catch, Default, Ignore), Signal, installHandler, raiseSignal, sigCHLD, sigHUP, sigINT, sigTERM, sigTTOU)

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

import HimitsuBako.Shell.Process (Spawner, closeSpawner, stopAll)

data Phase = Running | Stopping | Finishing
  deriving (Eq)

data State = State
  { phase :: Phase
  , temps :: Map.Map ByteString (IO ())  -- ^ by name, and how each is removed
  , terminal :: Maybe (IO ())  -- ^ gives the terminal back its settings
  }

data Lifecycle = Lifecycle
  { lcState :: MVar State
  , lcSpawner :: Spawner
  , lcRemove :: ByteString -> IO ()  -- ^ the files module's removal of a temporary file (R1)
  }

newLifecycle :: Spawner -> (ByteString -> IO ()) -> IO Lifecycle
newLifecycle sp remove = do
  st <- newMVar (State Running Map.empty Nothing)
  pure (Lifecycle st sp remove)

-- | The signals that end the command (C2), handled whatever their disposition
-- on entry (D17).
handledSignals :: [Signal]
handledSignals = [sigINT, sigTERM, sigHUP]

-- | The C library's signal(2), the product's one foreign declaration. It sets
-- the kernel's disposition and nothing else. The unix library's
-- installHandler cannot serve where it is used ('finish'): setting Default it
-- also empties the runtime's dispatch entry, so a signal the runtime has
-- caught but not yet handed to its handler would be dropped. A null pointer is
-- SIG_DFL.
foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

-- | Also restores SIGCHLD's default: inherited as ignored, it would let the
-- kernel reap the command's children before the command waits for them, and
-- the children would inherit it (the baseline's runtime catches SIGCHLD
-- whatever it inherits, so its children start with the default).
installHandlers :: Lifecycle -> IO ()
installHandlers lc = do
  _ <- installHandler sigCHLD Default Nothing
  forM_ handledSignals $ \s -> installHandler s (Catch (onSignal lc s)) Nothing

-- | Runs in a thread of its own for each delivery.
onSignal :: Lifecycle -> Signal -> IO ()
onSignal lc s = do
  left <- modifyMVar (lcState lc) $ \st -> case phase st of
    Stopping -> pure (st, Nothing)
    _ -> pure (State Stopping Map.empty Nothing, Just st)
  case left of
    Nothing -> pure ()  -- the first signal is already ending the command
    Just was -> cleanup lc was >> dieBy s

-- | GHC's own SIGINT handler, active until 'installHandlers' replaces it,
-- throws UserInterrupt to the main thread, possibly after ours is installed:
-- the main thread then ends the command as a caught SIGINT does.
interrupted :: Lifecycle -> IO a
interrupted lc = onSignal lc sigINT >> waitForEnd

-- | Leave Running: no child may start, every child ends, temporary files go,
-- and then the terminal is as it was: a tool that reads a passphrase and is
-- ended leaves the echo off. A process in the background would be stopped for
-- changing a terminal, unless it ignores the signal for it.
cleanup :: Lifecycle -> State -> IO ()
cleanup lc was = do
  attempt (closeSpawner (lcSpawner lc))
  attempt (stopAll (lcSpawner lc))
  forM_ (Map.elems (temps was)) attempt
  forM_ (terminal was) $ \restore -> attempt (installHandler sigTTOU Ignore Nothing >> restore)
  where
    attempt :: IO () -> IO ()
    attempt m = void (try m :: IO (Either SomeException ()))

-- | Write while Running (main thread). Once the command is ending, nothing
-- more is written: this thread waits for the signal's end of the process.
emit :: Lifecycle -> Handle -> ByteString -> IO ()
emit lc h bytes = do
  st <- readMVar (lcState lc)
  if phase st /= Running
    then waitForEnd
    else do
      r <- try (B.hPut h bytes) :: IO (Either IOException ())
      either (const (finish lc (pure ()) (ExitFailure 1))) pure r

-- | Create a temporary file only while Running, registered from the moment it
-- exists until 'releaseTemp'. The creation runs under the lifecycle's lock, so
-- a signal's cleanup either sees it registered or prevents it.
guardTemp :: Lifecycle -> ByteString -> IO (Either e a) -> IO (Either e a)
guardTemp lc path = guardOwn lc path (const (lcRemove lc path))

-- | The same for a file under a name that others can use as well: what removes
-- it is made from what was created, so that it can tell the file from another
-- one that stands at the name by then.
guardOwn :: Lifecycle -> ByteString -> (a -> IO ()) -> IO (Either e a) -> IO (Either e a)
guardOwn lc path removal create = do
  r <- modifyMVar (lcState lc) $ \st ->
    if phase st /= Running
      then pure (st, Nothing)
      else do
        x <- create
        pure (either (const st) (\made -> st {temps = Map.insert path (removal made) (temps st)}) x, Just x)
  maybe waitForEnd pure r

-- | The temporary file was renamed, linked and removed, or removed.
releaseTemp :: Lifecycle -> ByteString -> IO ()
releaseTemp lc path = modifyMVar_ (lcState lc) $ \st -> pure st {temps = Map.delete path (temps st)}

-- | The end of a registration together with the end of what its removal needs,
-- a descriptor for example. Once the command is ending, the removal may be
-- running: then both are left to the end of the process.
releaseWith :: Lifecycle -> ByteString -> IO () -> IO ()
releaseWith lc path end = modifyMVar_ (lcState lc) $ \st ->
  if phase st == Running then end >> pure st {temps = Map.delete path (temps st)} else pure st

-- | A step that succeeds together with the end of these files' registration:
-- both happen under the lifecycle's lock, so a signal finds the step not taken
-- and the files still registered, or the step taken and the files kept.
keeping :: Lifecycle -> [ByteString] -> IO (Either e a) -> IO (Either e a)
keeping lc paths step = do
  r <- modifyMVar (lcState lc) $ \st ->
    if phase st /= Running
      then pure (st, Nothing)
      else do
        x <- step
        pure (either (const st) (const st {temps = foldr Map.delete (temps st) paths}) x, Just x)
  maybe waitForEnd pure r

-- | While a tool may change the terminal: `restore` runs when the tool is done,
-- and when the command ends before that.
restoringTerminal :: Lifecycle -> IO () -> IO a -> IO a
restoringTerminal lc restore act = do
  modifyMVar_ (lcState lc) $ \st -> pure st {terminal = Just restore}
  x <- act
  modifyMVar_ (lcState lc) $ \st -> restore >> pure st {terminal = Nothing}
  pure x

-- | The command's own end (main thread): leave Running, clean up, write the
-- final text, exit. If a signal is already ending the command, wait for it.
finish :: Lifecycle -> IO () -> ExitCode -> IO a
finish lc final code = do
  left <- modifyMVar (lcState lc) $ \st -> case phase st of
    Running -> pure (st {phase = Finishing, temps = Map.empty, terminal = Nothing}, Just st)
    _ -> pure (st, Nothing)
  case left of
    Nothing -> waitForEnd
    Just was -> do
      cleanup lc was
      r <- try final :: IO (Either IOException ())
      let status = either (const (ExitFailure 1)) (const code) r
      -- From here on the kernel ends the process for any of the three signals
      -- (the default, never the disposition inherited on entry: D17), while
      -- the runtime keeps the handler for one it has already caught. That one
      -- is handled by a thread of its own, which the runtime starts a moment
      -- later: the wait gives it that moment, and it ends the command by the
      -- signal (the phase is Finishing), so this thread never wakes. Then end
      -- at once: during the runtime's own shutdown (exitWith) no handler runs.
      -- Output is unbuffered.
      forM_ handledSignals $ \s -> c_signal s nullFunPtr
      threadDelay 5000
      exitImmediately status

waitForEnd :: IO a
waitForEnd = forever (threadDelay 1000000)

-- | End this process by the signal it caught (default disposition restored).
dieBy :: Signal -> IO a
dieBy s = do
  _ <- installHandler s Default Nothing
  raiseSignal s
  -- Only if the signal did not end the process: leave with the shell's status.
  exitImmediately (ExitFailure (128 + fromIntegral s))
