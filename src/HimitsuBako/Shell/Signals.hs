-- | C2: SIGINT, SIGTERM and SIGHUP end the command by that same signal,
-- after its cleanup (children stopped, temporary files removed), with no
-- further output. The self-signal here is R3's one exception.
module HimitsuBako.Shell.Signals
  ( Interrupted (..)
  , installInterruptHandlers
  , dieBy
  ) where

import Control.Concurrent (ThreadId, throwTo)
import Control.Exception (Exception)
import System.Exit (ExitCode (..), exitWith)
import System.Posix.Signals (Handler (Catch, Default), Signal, installHandler, raiseSignal, sigHUP, sigINT, sigTERM)

newtype Interrupted = Interrupted Signal
  deriving (Show)

instance Exception Interrupted

-- | The signal becomes an exception in the main thread, so that bracketed
-- cleanups run before the command ends.
installInterruptHandlers :: ThreadId -> IO ()
installInterruptHandlers main =
  mapM_
    (\s -> installHandler s (Catch (throwTo main (Interrupted s))) Nothing)
    [sigINT, sigTERM, sigHUP]

-- | End this process by the signal it caught (default disposition restored).
dieBy :: Signal -> IO a
dieBy s = do
  _ <- installHandler s Default Nothing
  raiseSignal s
  exitWith (ExitFailure (128 + fromIntegral s))
