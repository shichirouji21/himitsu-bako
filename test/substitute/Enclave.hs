-- | A stand-in for platform/macos/HimitsuBako/Shell/Enclave.hs in test builds
-- (nix/substitute.nix): the same interface, no native code, no question and no
-- protection. What it seals is readable to anybody who has this file. It is
-- never part of the product.
--
-- The directory named by HB_SUBSTITUTE controls it; without one it refuses.
--
--   answers           one word a line, for each unseal of a process in turn; "ok" when there are no more:
--                     ok, cancel, silent, denied, busy, content, other
--   no-enclave        seal refuses
--   machine           the name of this Mac ("here" when missing); what another one sealed does not open
--   stop-EVENT-N      at a process's Nth EVENT (seal, unseal, flush) it writes at-EVENT-N and waits for go-EVENT-N
--   fail-flush-N      the Nth flush fails with the error number in the file
--   log               written here: PROCESS EVENT, and the text of each question
module HimitsuBako.Shell.Enclave
  ( Interaction (..)
  , seal
  , unseal
  , syncFully
  ) where

import Control.Concurrent (threadDelay)
import Control.Monad (unless, when)
import Data.Bits (xor)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import System.Directory (doesFileExist)
import System.Environment (lookupEnv)
import System.Posix.Process (getProcessID)
import System.Posix.Types (Fd)
import System.Posix.Unistd (fileSynchronise)

import HimitsuBako.Core.Enclave (Refusal (..), Sealed (..), Step (..))

data Interaction = MayAsk | MustNotAsk
  deriving (Eq)

-- | Also what a check of the built executables looks for.
marker :: ByteString
marker = BC.pack "HB-SUBSTITUTE-ENCLAVE"

seal :: ByteString -> IO (Either Refusal Sealed)
seal plain = controlled (Left (Refusal MakeKey marker 1)) $ \dir -> do
  n <- event dir "seal" ""
  none <- doesFileExist (dir ++ "/no-enclave")
  here <- machine dir
  pid <- getProcessID
  let key = marker <> BC.pack (":" ++ here ++ ":" ++ show pid ++ "." ++ show n)
  pure (if none then Left (Refusal MakeKey (BC.pack "NSOSStatusErrorDomain") (-25293)) else Right (Sealed key (hidden plain <> B.singleton (B.foldl' (+) 0 plain))))

unseal :: Interaction -> ByteString -> Sealed -> IO (Either Refusal ByteString)
unseal interaction reason (Sealed key out) = controlled (Left (Refusal OpenKey marker 1)) $ \dir -> do
  here <- machine dir
  if not ((marker <> BC.pack (":" ++ here ++ ":")) `B.isPrefixOf` key)
    then pure (Left (Refusal OpenKey (BC.pack "CryptoTokenKit") (-3)))
    else do
      n <- event dir "unseal" (BC.unpack reason)
      given <- contents (dir ++ "/answers")
      let word = case drop (n - 1) (lines given) of
            (w : _) -> w
            [] -> "ok"
          plain = hidden (B.take (B.length out - 1) out)
          no step domain code = pure (Left (Refusal step (BC.pack domain) code))
      case word of
        _ | interaction == MustNotAsk -> no UnsealLine "com.apple.LocalAuthentication" (-1004)
        "cancel" -> no UnsealLine "com.apple.LocalAuthentication" (-2)
        "silent" -> no UnsealLine "com.apple.LocalAuthentication" (-1004)
        "denied" -> no UnsealLine "com.apple.LocalAuthentication" (-1)
        "busy" -> no UnsealLine "CryptoTokenKit" (-2)
        "other" -> no UnsealLine "com.example.unknown" 77
        "ok" | B.length out > 1 && B.last out == B.foldl' (+) 0 plain -> pure (Right plain)
        _ -> no UnsealLine "NSOSStatusErrorDomain" (-50)

syncFully :: Fd -> IO (Either Int ())
syncFully fd = controlled (Left 5) $ \dir -> do
  n <- event dir "flush" ""
  failing <- contents (dir ++ "/fail-flush-" ++ show n)
  if null failing then Right <$> fileSynchronise fd else pure (Left (read failing))

-- | Enough that a search for the key does not find it in the file.
hidden :: ByteString -> ByteString
hidden = B.map (`xor` 0x5A)

controlled :: a -> (FilePath -> IO a) -> IO a
controlled without act = lookupEnv "HB_SUBSTITUTE" >>= maybe (pure without) act

contents :: FilePath -> IO String
contents path = do
  there <- doesFileExist path
  if there then BC.unpack <$> B.readFile path else pure ""

machine :: FilePath -> IO String
machine dir = (\m -> if null m then "here" else takeWhile (/= '\n') m) <$> contents (dir ++ "/machine")

-- | Logged, counted for this process, and held where the test asks for it.
event :: FilePath -> String -> String -> IO Int
event dir name text = do
  pid <- show <$> getProcessID
  B.appendFile (dir ++ "/log") (BC.pack (pid ++ " " ++ name ++ (if null text then "" else ' ' : text) ++ "\n"))
  n <- length . filter (\l -> take 2 (words l) == [pid, name]) . lines <$> contents (dir ++ "/log")
  let at = name ++ "-" ++ show n
  stop <- doesFileExist (dir ++ "/stop-" ++ at)
  when stop $ do
    B.writeFile (dir ++ "/at-" ++ at) (BC.pack pid)
    waitFor (dir ++ "/go-" ++ at)
  pure n
  where
    waitFor path = do
      there <- doesFileExist path
      unless there (threadDelay 2000 >> waitFor path)
