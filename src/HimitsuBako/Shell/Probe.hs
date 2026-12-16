-- | Read-only looks at the file system for the pure rules: C13 lookups, D3's
-- session facts, D15's runtime directory. Nothing here creates or changes a
-- file.
module HimitsuBako.Shell.Probe
  ( lookPath
  , sessionFacts
  , runtimeDir
  ) where

import Control.Exception (IOException, try)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (null)
import qualified Data.ByteString.Char8 as BC (pack)
import System.Posix.Files.ByteString
  ( FileStatus
  , fileAccess
  , fileOwner
  , getFileStatus
  , getSymbolicLinkStatus
  , isDirectory
  , isSocket
  )
import System.Posix.User (getEffectiveUserID)

import HimitsuBako.Core.Location (joinPath)
import HimitsuBako.Core.Tools (Candidate (..), Probe (..), RuntimeDir (..), Session (..), firstHit, pathCandidates)

type Env = ByteString -> Maybe ByteString

-- | C13: the tool's absolute path, or Nothing when it is unavailable.
lookPath :: Env -> ByteString -> IO (Maybe ByteString)
lookPath env name = go (pathCandidates (env (BC.pack "PATH")) name)
  where
    go [] = pure Nothing
    go (c : cs) = do
      p <- probe (candidatePath c)
      if p == Executable then pure (firstHit [(c, p)]) else go cs

probe :: ByteString -> IO Probe
probe path = do
  st <- try (getFileStatus path) :: IO (Either IOException FileStatus)
  case st of
    Left _ -> pure Absent
    Right s
      | isDirectory s -> pure Directory
      | otherwise -> do
          ok <- try (fileAccess path False False True) :: IO (Either IOException Bool)
          pure (if ok == Right True then Executable else NotExecutable)

-- | D3: WAYLAND_DISPLAY, DISPLAY and a wayland-0 socket in XDG_RUNTIME_DIR.
sessionFacts :: Env -> IO Session
sessionFacts env = do
  let nonEmpty k = maybe False (not . B.null) (env (BC.pack k))
  sock <- case env (BC.pack "XDG_RUNTIME_DIR") of
    Just d | not (B.null d) -> do
      st <- try (getSymbolicLinkStatus (joinPath d (BC.pack "wayland-0"))) :: IO (Either IOException FileStatus)
      pure (either (const False) isSocket st)
    _ -> pure False
  pure Session {waylandDisplay = nonEmpty "WAYLAND_DISPLAY", display = nonEmpty "DISPLAY", wayland0 = sock}

-- | D15: what XDG_RUNTIME_DIR is.
runtimeDir :: Env -> IO (Maybe RuntimeDir)
runtimeDir env = case env (BC.pack "XDG_RUNTIME_DIR") of
  Just d | not (B.null d) -> do
    st <- try (getFileStatus d) :: IO (Either IOException FileStatus)
    me <- getEffectiveUserID
    w <- try (fileAccess d False True True) :: IO (Either IOException Bool)
    pure $ case st of
      Left _ -> Just (RuntimeDir d False False False)
      Right s -> Just (RuntimeDir d (isDirectory s) (fileOwner s == me) (w == Right True))
  _ -> pure Nothing
