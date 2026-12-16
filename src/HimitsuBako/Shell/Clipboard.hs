-- | Clipboard tools (C10): the reader with the null device as stdin and the
-- command's stderr; the writer with the command's stdout and stderr. A failing
-- tool is an error; after the writer exits nothing waits on descriptors its
-- background process may keep (A8). With a bound (the cleaner, CL4), a tool
-- that has not finished in time is ended by its process id and counts as
-- failed.
module HimitsuBako.Shell.Clipboard
  ( resolveTool
  , readClipboard
  , writeClipboard
  ) where

import Control.Concurrent (forkIO)
import Control.Concurrent.MVar (newEmptyMVar, newMVar, putMVar, swapMVar, takeMVar)
import Control.Monad (unless)
import Control.Exception (IOException, evaluate, finally, onException, try, uninterruptibleMask_)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hGetContents, hPut)
import qualified Data.ByteString.Char8 as BC (pack)
import System.IO (hClose)
import System.Timeout (timeout)

import HimitsuBako.Core.Error (ToolFailure (..), ioCause)
import HimitsuBako.Core.Secret (Secret, mkSecret, secretBytes)
import HimitsuBako.Core.Tools (Backend (..), Role, chooseBackend)
import HimitsuBako.Shell.Probe (lookPath, sessionFacts)
import HimitsuBako.Shell.Process (Child, ChildExit (..), In (..), Out (..), Spawner, childIn, childOut, signalName, spawn, stopOne, waitChild)

failure :: ChildExit -> ToolFailure
failure (Exited n) = ExitStatus n
failure (Signalled s) = KilledBy (signalName s)

-- | The tool for a role (C13, D3) and its resolved path, or Nothing.
resolveTool :: (ByteString -> Maybe ByteString) -> Role -> IO (Maybe (Backend, ByteString))
resolveTool env role = do
  let names = map BC.pack ["pbpaste", "pbcopy", "wl-paste", "wl-copy", "xclip", "xsel"]
  found <- mapM (\n -> (,) n <$> lookPath env n) names
  session <- sessionFacts env
  let available n = maybe False (/= Nothing) (lookup n found)
  pure $ case chooseBackend role available session of
    Just b | Just (Just path) <- lookup (backendName b) found -> Just (b, path)
    _ -> Nothing

-- | Run `wait` within the bound (milliseconds), or end the child and fail.
-- Interrupted from outside (the cleaner's shared budget), it ends the child
-- before passing the interruption on. The child is stopped at most once: the
-- flag is set before the stop, and both happen inside one uninterruptible
-- mask, so an interruption that arrives during the bound's own stop reaches
-- the handler only after the flag is set, and the handler finds it set. Only
-- this thread uses the flag.
bounded :: Spawner -> Child -> Maybe Int -> IO (Either ToolFailure a) -> IO (Either ToolFailure a)
bounded sp c bound wait = do
  stopped <- newMVar False
  let stopOnce = uninterruptibleMask_ $ do
        done <- swapMVar stopped True
        unless done (stopOne sp c)
      run = case bound of
        Nothing -> wait
        Just ms -> do
          r <- timeout (ms * 1000) wait
          case r of
            Just x -> pure x
            Nothing -> stopOnce >> pure (Left TimedOut)
  run `onException` stopOnce

-- | The clipboard's content (a Secret). A reader whose output cannot be read
-- has failed: never "clipboard is empty" (A5).
readClipboard :: Spawner -> ByteString -> [ByteString] -> Maybe Int -> IO (Either ToolFailure Secret)
readClipboard sp exe args bound = do
  started <- spawn sp exe args Nothing InNull OutPipe OutInherit False
  case started of
    Left why -> pure (Left (StartFailed why))
    Right c -> bounded sp c bound $ do
      out <- case childOut c of
        Just hout -> try (B.hGetContents hout >>= evaluate) :: IO (Either IOException ByteString)
        Nothing -> pure (Left (userError "no pipe"))
      ex <- waitChild sp c
      pure $ case (ex, out) of
        (Exited 0, Right bytes) -> Right (mkSecret bytes)
        (Exited 0, Left e) -> Left (OutputFailed (BC.pack "read |0: " <> ioCause (show e)))
        _ -> Left (failure ex)

-- | `override` is D15's TMPDIR for wl-copy (decided by the caller; never for
-- the cleaner's clear).
writeClipboard :: Spawner -> ByteString -> [ByteString] -> Maybe (ByteString, ByteString) -> Secret -> Maybe Int -> IO (Either ToolFailure ())
writeClipboard sp exe args override secret bound = do
  let bytes = secretBytes secret
  started <- spawn sp exe args override InPipe OutInherit OutInherit False
  case started of
    Left why -> pure (Left (StartFailed why))
    Right c -> bounded sp c bound $ do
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
