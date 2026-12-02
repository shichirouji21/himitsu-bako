{-# LANGUAGE CPP #-}

-- | Platform-specific primitives behind one interface. The POSIX
-- implementation serves Linux and macOS; Windows has its own module.
module HimitsuBako.Platform
  ( module Impl
  , forceKill
  , inputPipe
  , closeFdsOnSpawn
  ) where

import System.IO (Handle)
import System.Process (ProcessHandle)
#if defined(mingw32_HOST_OS)
import HimitsuBako.Platform.Windows as Impl
import GHC.IO.Handle (hDuplicate)
import System.Process (createPipe, terminateProcess)
#else
import HimitsuBako.Platform.Posix as Impl
import System.Posix.Signals (signalProcess, sigKILL)
import System.Process (getPid)
#endif

-- | A pipe for a child's standard input: (child end, parent write end,
-- parent-held duplicate of the read end for input accounting).
inputPipe :: IO (Handle, Handle, Handle)
#if defined(mingw32_HOST_OS)
inputPipe = do
  (r, w) <- createPipe
  keep <- hDuplicate r
  pure (r, w, keep)
#else
inputPipe = createInputPipe
#endif

-- | Whether process must close inherited descriptors in each child. On
-- POSIX the descriptor invariant in Platform.Posix makes it unnecessary
-- (and the close loop is slow); Windows handles are not inherited unless
-- marked, which process manages.
closeFdsOnSpawn :: Bool
#if defined(mingw32_HOST_OS)
closeFdsOnSpawn = True
#else
closeFdsOnSpawn = False
#endif

-- | Last-resort termination of a child that ignored a polite request.
forceKill :: ProcessHandle -> IO ()
#if defined(mingw32_HOST_OS)
forceKill = terminateProcess
#else
forceKill ph = getPid ph >>= maybe (pure ()) (signalProcess sigKILL)
#endif
