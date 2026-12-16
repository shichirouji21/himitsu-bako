-- | The clipboard cleaner (CL1-CL8): the parent's handoff and the
-- cleaner process itself (the hidden entry). Its lifetime against signals and
-- the command's end is the lifecycle's (Shell.Signals); docs/contract.md
-- (CL6) lists the instants of a start.
module HimitsuBako.Shell.Cleaner
  ( scheduleClear
  , runCleaner
  ) where

import Control.Concurrent (threadDelay)
import Control.Exception (IOException, try)
import Control.Monad (when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hGetSome, hPut, null)
import qualified Data.ByteString.Char8 as BC (pack)
import System.Environment (getExecutablePath)
import System.IO (hClose, stdin)
import System.Timeout (timeout)

import HimitsuBako.Core.Clear (cleanerArgument, delayChunks, handoffHeader, parseHandoff, shouldClear)
import HimitsuBako.Core.Error (ioCause)
import HimitsuBako.Core.FsString (fromFsString)
import HimitsuBako.Core.Secret (Secret, mkSecret, secretBytes, secretLength, secretNull)
import HimitsuBako.Core.Tools (Backend (..), Role (..))
import HimitsuBako.Shell.Clipboard (readClipboard, resolveTool, writeClipboard)
import HimitsuBako.Shell.Process (In (..), Out (..), Spawner, childIn, detach, spawn, stopOne)

-- | CL4, the arithmetic after the deadline:
--   the reader runs at most readerBoundMs (4.5 s), reader and writer together
--   at most toolsBudgetMs (6 s); a tool past either is stopped by stopOne:
--   SIGTERM, at most 1 s, SIGKILL, at most 1 s to be reaped, uninterruptibly,
--   so the budget running out during a stop waits for it, and each tool is
--   stopped at most once. One stop at most ends the phase (a stopped reader
--   leaves no writer). Worst case: 6 s + 2 s = 8 s (a reader stopped at 4.5 s
--   ends by 6.5 s), plus the cleaner's own exit: under 10 s on every path,
--   whatever a stopped tool does. A machine slowed down for a few seconds
--   still leaves the tools time to start (3 s per tool did not).
readerBoundMs, toolsBudgetMs :: Int
readerBoundMs = 4500
toolsBudgetMs = 6000

-- | Start the cleaner and hand it the secret: Right once the handoff is
-- complete and the cleaner is no longer the command's (detached); Left the
-- cause for the warning, after ending a cleaner that got only part of it.
scheduleClear :: Spawner -> Integer -> Secret -> IO (Either ByteString ())
scheduleClear sp seconds secret = do
  -- The path the operating system reports for this executable; when it
  -- cannot (the file replaced or removed meanwhile), the start fails (CL6).
  path <- try getExecutablePath
  started <- case path of
    Left e -> pure (Left (BC.pack "executable path: " <> ioCause (show (e :: IOException))))
    Right self -> spawn sp (fromFsString self) [cleanerArgument] Nothing InPipe OutNull OutNull True
  case started of
    Left why -> pure (Left why)
    Right c -> case childIn c of
      Nothing -> stopOne sp c >> pure (Left (BC.pack "the cleaner's pipe was not created"))
      Just h -> do
        r <- try $ do
          B.hPut h (handoffHeader (seconds * 1000) (secretLength secret))
          B.hPut h (secretBytes secret)
          hClose h
        case r of
          Left e -> do
            _ <- try (hClose h) :: IO (Either IOException ())
            stopOne sp c
            pure (Left (BC.pack "write |1: " <> ioCause (show (e :: IOException))))
          Right () -> detach sp c >> pure (Right ())

readAll :: [ByteString] -> IO ByteString
readAll acc = do
  chunk <- B.hGetSome stdin 65536
  if B.null chunk then pure (mconcat (reverse acc)) else readAll (chunk : acc)

-- | The cleaner process: read the handoff to end of file, wait the delay in
-- full, read the clipboard once, clear it only when it still holds exactly
-- the complete, non-empty secret (CL3). Anything else ends it without a
-- clipboard write. Signals are the lifecycle's (CL5).
runCleaner :: Spawner -> (ByteString -> Maybe ByteString) -> IO ()
runCleaner sp env = do
  -- Read to end of file without closing stdin: an open descriptor 0 is never
  -- reused by the cleaner's own opens (the null device of its reader).
  input <- try (readAll []) :: IO (Either IOException ByteString)
  case either (const Nothing) parseHandoff input of
    Nothing -> pure ()
    -- Nothing to clear: end at once, as 1.1.0 does (CL3).
    Just (_, secret) | secretNull secret -> pure ()
    Just (delayMs, secret) -> do
      mapM_ threadDelay (delayChunks delayMs)
      _ <- timeout (toolsBudgetMs * 1000) $ do
        reader <- resolveTool env Reader
        case reader of
          Nothing -> pure ()
          Just (rb, rpath) -> do
            got <- readClipboard sp rpath (backendArgs rb) (Just readerBoundMs)
            when (shouldClear secret (either (const Nothing) Just got)) $ do
              writer <- resolveTool env Writer
              case writer of
                Nothing -> pure ()
                -- The clear: empty content, no D15 override; bounded by the shared budget.
                Just (wb, wpath) -> () <$ writeClipboard sp wpath (backendArgs wb) Nothing (mkSecret mempty) Nothing
      pure ()
