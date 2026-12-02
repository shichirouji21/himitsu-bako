-- | Clipboard access through the platform's command-line tools.
--
-- Tool diagnostics are not forwarded. Writers get the null device for
-- standard output and error, so that a selection owner forked by the tool
-- (wl-copy, xclip) never holds a pipe of ours or the caller's streams.
module HimitsuBako.Clipboard
  ( ClipboardEnv (..)
  , observeClipboardEnv
  , clipboardProgramNames
  , chooseReader
  , chooseWriter
  , readWith
  , writeWith
  , toolTimeoutMicros
  ) where

import Data.ByteString (ByteString)
import Data.Maybe (isJust)
import qualified Data.Map.Strict as Map
import HimitsuBako.Backend
import HimitsuBako.Messages (Failure (..))
import HimitsuBako.Process
import System.Environment (lookupEnv)
import System.Exit (ExitCode (..))

-- | What the shell observed once: the session kind and which tool
-- programs are on PATH (resolved to absolute paths).
data ClipboardEnv = ClipboardEnv
  { clipSession :: Session
  , clipPrograms :: Map.Map String FilePath
  }

observeClipboardEnv :: IO ClipboardEnv
observeClipboardEnv = do
  wayland <- anySet ["WAYLAND_DISPLAY", "WAYLAND_SOCKET"]
  x11 <- anySet ["DISPLAY"]
  let names = concat [maybe [] (pure . toolProgram) (readerTool b) ++ [toolProgram (writerTool b)] | b <- allBackends]
  found <- traverse (\n -> fmap (n,) <$> findProgram n) names
  pure (ClipboardEnv (Session wayland x11) (Map.fromList [p | Just p <- found]))
  where
    anySet = fmap (any isNonEmpty) . traverse lookupEnv
    isNonEmpty = maybe False (not . null)

clipboardProgramNames :: ClipboardEnv -> [String]
clipboardProgramNames = Map.keys . clipPrograms

available :: ClipboardEnv -> String -> Bool
available env name = isJust (Map.lookup name (clipPrograms env))

chooseReader :: ClipboardEnv -> Either Failure (Backend, Tool)
chooseReader env = case selectReader (clipSession env) (available env) of
  Just b | Just t <- readerTool b -> Right (b, t)
  _ -> Left NoClipboardReader

chooseWriter :: ClipboardEnv -> Either Failure Backend
chooseWriter env = maybe (Left NoClipboardWriter) Right (selectWriter (clipSession env) (available env))

-- | Bound for one clipboard tool run.
toolTimeoutMicros :: Int
toolTimeoutMicros = 20 * 1000000

resolve :: ClipboardEnv -> Tool -> Either Failure FilePath
resolve env t = maybe (Left (ClipboardToolFailed (toolProgram t) "not found")) Right (Map.lookup (toolProgram t) (clipPrograms env))

readWith :: ClipboardEnv -> Tool -> IO (Either Failure ByteString)
readWith env t = case resolve env t of
  Left e -> pure (Left e)
  Right program -> do
    r <- runTool (spec program (toolArgs t)) {specTimeoutMicros = Just toolTimeoutMicros}
    pure $ case r of
      Left failure -> Left (ClipboardToolFailed (toolProgram t) (show failure))
      Right res -> case resultExit res of
        ExitSuccess -> Right (resultOutput res)
        ExitFailure n -> Left (ClipboardToolFailed (toolProgram t) ("exit status " ++ show n))

writeWith :: ClipboardEnv -> Backend -> ByteString -> IO (Either Failure ())
writeWith env backend bytes = do
  let t = writerTool backend
  case resolve env t of
    Left e -> pure (Left e)
    Right program -> do
      r <-
        runTool
          (spec program (toolArgs t))
            { specInput = FeedBytes bytes
            , specOutput = DiscardOutput
            , specTimeoutMicros = Just toolTimeoutMicros
            }
      pure $ case r of
        Left failure -> Left (ClipboardToolFailed (toolProgram t) (show failure))
        Right res -> case resultExit res of
          ExitSuccess -> Right ()
          ExitFailure n -> Left (ClipboardToolFailed (toolProgram t) ("exit status " ++ show n))
