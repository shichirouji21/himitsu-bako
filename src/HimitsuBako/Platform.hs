{-# LANGUAGE CPP #-}

-- | Platform-specific primitives behind one interface. The POSIX
-- implementation serves Linux and macOS; Windows has its own module.
module HimitsuBako.Platform
  ( module Impl
  , forceKill
  , inputPipe
  ) where

import System.IO (Handle)
import System.Process (ProcessHandle)
#if defined(mingw32_HOST_OS)
import HimitsuBako.Platform.Windows as Impl
import System.Process (createPipe, terminateProcess)
#else
import HimitsuBako.Platform.Posix as Impl
import System.Posix.Signals (signalProcess, sigKILL)
import System.Process (getPid)
#endif

-- | A pipe for a child's standard input (child end, parent end).
inputPipe :: IO (Handle, Handle)
#if defined(mingw32_HOST_OS)
inputPipe = createPipe
#else
inputPipe = createInputPipe
#endif

-- | Last-resort termination of a child that ignored a polite request.
forceKill :: ProcessHandle -> IO ()
#if defined(mingw32_HOST_OS)
forceKill = terminateProcess
#else
forceKill ph = getPid ph >>= maybe (pure ()) (signalProcess sigKILL)
#endif
