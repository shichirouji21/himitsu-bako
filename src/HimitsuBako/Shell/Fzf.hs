-- | fzf (C9): in the command's own session and process group, stdin a pipe
-- carrying the list, stdout captured, stderr the command's. Any failure is
-- "no secret selected".
module HimitsuBako.Shell.Fzf
  ( runFzf
  ) where

import Control.Concurrent (forkIO)
import Control.Exception (IOException, evaluate, finally, try)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hGetContents, hPut)
import System.IO (hClose)

import HimitsuBako.Core.Tools (fzfArgs)
import HimitsuBako.Shell.Process (ChildExit (..), In (..), Out (..), Spawner, childIn, childOut, spawn, waitChild)

-- | Just stdout when fzf exited 0.
runFzf :: Spawner -> ByteString -> ByteString -> ByteString -> IO (Maybe ByteString)
runFzf sp exe prompt input = do
  started <- spawn sp exe (fzfArgs prompt) Nothing InPipe OutPipe OutInherit False
  case started of
    Left _ -> pure Nothing
    Right c -> case (childIn c, childOut c) of
      (Just hin, Just hout) -> do
        _ <- forkIO ((try (B.hPut hin input `finally` hClose hin) :: IO (Either IOException ())) >> pure ())
        out <- try (B.hGetContents hout >>= evaluate) :: IO (Either IOException ByteString)
        ex <- waitChild sp c
        pure $ case (ex, out) of
          (Exited 0, Right o) -> Just o
          _ -> Nothing
      _ -> waitChild sp c >> pure Nothing
