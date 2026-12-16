-- | The official age tools as child processes (section 5.1, A1-A9). Secrets,
-- payloads and keys travel on pipes only; age's stderr is captured, never
-- passed through.
module HimitsuBako.Shell.Age
  ( AgeTools (..)
  , findAge
  , Decrypt (..)
  , decryptRecord
  , decryptAll
  , encryptPayload
  , recipientOf
  , generateKey
  ) where

import Control.Concurrent (forkIO)
import Control.Concurrent.MVar (newEmptyMVar, putMVar, takeMVar)
import Control.Concurrent.QSem (newQSem, signalQSem, waitQSem)
import Control.Exception (IOException, SomeException, bracket_, evaluate, finally, try)
import Control.Monad (forM)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (drop, dropWhileEnd, hGetContents, hPut, isPrefixOf, null)
import qualified Data.ByteString.Char8 as BC (lines, pack)
import System.IO (hClose)

import HimitsuBako.Core.Error (ToolFailure (..), renderOsError, renderToolFailure)
import HimitsuBako.Core.Identity (KeyLine, keyLineBytes, readIdentity)
import HimitsuBako.Core.Records (Outcome (..))
import HimitsuBako.Core.Secret (decodePayload)
import HimitsuBako.Shell.Files (recordHeader)
import HimitsuBako.Shell.Probe (lookPath)
import HimitsuBako.Shell.Process (Child (..), ChildExit (..), In (..), Out (..), Spawner, signalName, spawn, waitChild)

data AgeTools = AgeTools
  { agePath :: ByteString
  , ageKeygenPath :: ByteString
  }

-- | Both tools per C13, or Nothing (D9: "age is not installed ...").
findAge :: (ByteString -> Maybe ByteString) -> IO (Maybe AgeTools)
findAge env = do
  a <- lookPath env (BC.pack "age")
  k <- lookPath env (BC.pack "age-keygen")
  pure (AgeTools <$> a <*> k)

-- | Run a tool: stdin bytes in, stdout and stderr captured, exit observed.
runTool :: Spawner -> ByteString -> [ByteString] -> ByteString -> IO (Either ByteString (ChildExit, ByteString, ByteString))
runTool sp exe args input = do
  started <- spawn sp exe args Nothing InPipe OutPipe OutPipe False
  case started of
    Left why -> pure (Left why)
    Right c -> case (childIn c, childOut c, childErr c) of
      (Just hin, Just hout, Just herr) -> do
        errBox <- newEmptyMVar
        outBox <- newEmptyMVar
        _ <- forkIO (try (B.hGetContents herr >>= evaluate) >>= putMVar errBox)
        _ <- forkIO (try (B.hGetContents hout >>= evaluate) >>= putMVar outBox)
        -- A broken pipe while feeding a tool that then exits is no separate failure (A5).
        _ <- try (B.hPut hin input `finally` hClose hin) :: IO (Either IOException ())
        out <- takeMVar outBox
        err <- takeMVar errBox
        ex <- waitChild sp c
        pure $ Right (ex, either (const mempty) id (out :: Either IOException ByteString), either (const mempty) id (err :: Either IOException ByteString))
      _ -> waitChild sp c >> pure (Left (BC.pack "the tool's pipes were not created"))

failure :: ChildExit -> ToolFailure
failure (Exited n) = ExitStatus n
failure (Signalled s) = KilledBy (signalName s)

-- | One record, as A5 classifies it, with the payload or the cause.
data Decrypt = DecryptOk ByteString | DecryptUnreadable ByteString | DecryptFailure ByteString

decryptRecord :: Spawner -> AgeTools -> KeyLine -> ByteString -> IO Decrypt
decryptRecord sp tools key path = do
  h <- recordHeader path
  case h of
    Left (True, e) -> pure (DecryptUnreadable (renderOsError e))
    Left (False, e) -> pure (DecryptFailure (renderOsError e))
    Right () -> do
      r <- runTool sp (agePath tools) (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (keyLineBytes key <> BC.pack "\n")
      pure $ case r of
        Left why -> DecryptFailure why
        -- A payload that fails C5 is unreadable for discovery (see `outcome`);
        -- the caller that wanted this record says "has invalid payload".
        Right (Exited 0, out, _) -> DecryptOk out
        Right (Exited 1, _, err) -> DecryptUnreadable (ageMessage err)
        Right (ex, _, err) -> DecryptFailure (renderToolFailure (failure ex) <> firstLine err)

outcome :: Decrypt -> Outcome
outcome d = case d of
  DecryptOk p -> maybe Unreadable (Decrypted . fst) (decodePayload p)
  DecryptUnreadable _ -> Unreadable
  DecryptFailure c -> ToolFailureOutcome c

-- | age's own error line without its "age: error: " prefix.
ageMessage :: ByteString -> ByteString
ageMessage err = case BC.lines err of
  (l : _) | BC.pack "age: error: " `B.isPrefixOf` l -> B.drop 12 l
  (l : _) -> l
  [] -> BC.pack "age failed"

firstLine :: ByteString -> ByteString
firstLine err = case BC.lines err of
  (l : _) | not (B.null l) -> BC.pack " (" <> l <> BC.pack ")"
  _ -> mempty

-- | Every record, at most `bound` age processes at a time; results in the
-- order of the paths given, whatever order the children finish in (A6).
decryptAll :: Int -> Spawner -> AgeTools -> KeyLine -> [ByteString] -> IO [(ByteString, Outcome)]
decryptAll bound sp tools key paths = do
  sem <- newQSem bound
  boxes <- forM paths $ \p -> do
    box <- newEmptyMVar
    _ <- forkIO $ do
      r <- try (bracket_ (waitQSem sem) (signalQSem sem) (decryptRecord sp tools key p))
      putMVar box $ case r of
        Left e -> ToolFailureOutcome (BC.pack (show (e :: SomeException)))
        Right d -> outcome d
    pure (p, box)
  forM boxes $ \(p, box) -> (,) p <$> takeMVar box

-- | age -e -r RECIPIENT, payload on stdin, ciphertext captured (A4).
encryptPayload :: Spawner -> AgeTools -> ByteString -> ByteString -> IO (Either ByteString ByteString)
encryptPayload sp tools recipient payload = do
  r <- runTool sp (agePath tools) [BC.pack "-e", BC.pack "-r", recipient] payload
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> Right out
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)

-- | age-keygen -y with the key on stdin: the recipient (A3).
recipientOf :: Spawner -> AgeTools -> KeyLine -> IO (Either ByteString ByteString)
recipientOf sp tools key = do
  r <- runTool sp (ageKeygenPath tools) [BC.pack "-y"] (keyLineBytes key <> BC.pack "\n")
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> case filter (not . B.null) (BC.lines out) of
      (l : _) -> Right (B.dropWhileEnd (== 13) l)
      [] -> Left (BC.pack "age-keygen printed no recipient")
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)

-- | age-keygen: a new X25519 key line, checked like any identity.
generateKey :: Spawner -> AgeTools -> IO (Either ByteString KeyLine)
generateKey sp tools = do
  r <- runTool sp (ageKeygenPath tools) [] mempty
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> case [l | l <- BC.lines out, BC.pack "AGE-SECRET-KEY-1" `B.isPrefixOf` l] of
      (l : _) -> either (const (Left (BC.pack "age-keygen printed an invalid key"))) Right (readIdentity l)
      [] -> Left (BC.pack "age-keygen printed no key")
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)
