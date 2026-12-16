-- | Clipboard tools (C10): the reader with the null device as stdin and the
-- command's stderr; the writer with the command's stdout and stderr. A failing
-- tool is an error; after the writer exits nothing waits on descriptors its
-- background process may keep (A8).
module HimitsuBako.Shell.Clipboard
  ( readClipboard
  , writeClipboard
  ) where

import Control.Concurrent (forkIO)
import Control.Concurrent.MVar (newEmptyMVar, putMVar, takeMVar)
import Control.Exception (IOException, evaluate, finally, try)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hGetContents, hPut)
import System.IO (hClose)

import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Error (ToolFailure (..), ioCause)
import HimitsuBako.Core.Secret (Secret, mkSecret, secretBytes)
import HimitsuBako.Shell.Process (Child (..), ChildExit (..), In (..), Out (..), Spawner, signalName, spawn, waitChild)

failure :: ChildExit -> ToolFailure
failure (Exited n) = ExitStatus n
failure (Signalled s) = KilledBy (signalName s)

-- | The clipboard's content (a Secret). A reader whose output cannot be read
-- has failed: never "clipboard is empty" (A5).
readClipboard :: Spawner -> ByteString -> [ByteString] -> IO (Either ToolFailure Secret)
readClipboard sp exe args = do
  started <- spawn sp exe args Nothing InNull OutPipe OutInherit False
  case started of
    Left why -> pure (Left (StartFailed why))
    Right c -> do
      out <- case childOut c of
        Just hout -> try (B.hGetContents hout >>= evaluate) :: IO (Either IOException ByteString)
        Nothing -> pure (Left (userError "no pipe"))
      ex <- waitChild sp c
      pure $ case (ex, out) of
        (Exited 0, Right bytes) -> Right (mkSecret bytes)
        (Exited 0, Left e) -> Left (OutputFailed (BC.pack "read |0: " <> ioCause (show e)))
        _ -> Left (failure ex)

-- | `override` is D15's TMPDIR for wl-copy (decided by the caller).
writeClipboard :: Spawner -> ByteString -> [ByteString] -> Maybe (ByteString, ByteString) -> Secret -> IO (Either ToolFailure ())
writeClipboard sp exe args override secret = do
  let bytes = secretBytes secret
  started <- spawn sp exe args override InPipe OutInherit OutInherit False
  case started of
    Left why -> pure (Left (StartFailed why))
    Right c -> do
      done <- newEmptyMVar
      -- A writer that exits without reading leaves a broken pipe; its exit decides.
      _ <- forkIO $ do
        _ <- case childIn c of
          Just hin -> try (B.hPut hin bytes `finally` hClose hin) :: IO (Either IOException ())
          Nothing -> pure (Right ())
        putMVar done ()
      ex <- waitChild sp c
      _ <- takeMVar done
      pure $ case ex of
        Exited 0 -> Right ()
        _ -> Left (failure ex)
