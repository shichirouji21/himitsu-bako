-- | The official age tools as child processes (A1-A9). Secrets,
-- payloads and keys travel on pipes only; age's stderr is captured, never
-- passed through.
module HimitsuBako.Shell.Age
  ( Age
  , AgeKeygen
  , findAge
  , findKeygen
  , Decrypt (..)
  , decryptRecord
  , decryptAll
  , outcome
  , encryptPayload
  , recipientOf
  , generateKey
  , encryptWithPassphrase
  , decryptWithPassphrase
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

import HimitsuBako.Core.Error (ToolFailure (..), ioCause, renderOsError, renderToolFailure)
import HimitsuBako.Core.Identity (KeyLine, keyLineBytes, readIdentity)
import HimitsuBako.Core.Records (Outcome (..))
import HimitsuBako.Core.Secret (Payload, decodePayload, mkPayload, payloadBytes)
import HimitsuBako.Shell.Files (Header (..), recordHeader)
import HimitsuBako.Shell.Probe (lookPath)
import HimitsuBako.Shell.Process (ChildExit (..), In (..), Out (..), Spawner, childErr, childIn, childOut, signalName, spawn, waitChild)

-- | The resolved `age` (C13).
newtype Age = Age ByteString

-- | The resolved `age-keygen` (C13).
newtype AgeKeygen = AgeKeygen ByteString

-- | D9: each tool is looked up where a command needs it; Nothing gives D9's message.
findAge :: (ByteString -> Maybe ByteString) -> IO (Maybe Age)
findAge env = fmap Age <$> lookPath env (BC.pack "age")

findKeygen :: (ByteString -> Maybe ByteString) -> IO (Maybe AgeKeygen)
findKeygen env = fmap AgeKeygen <$> lookPath env (BC.pack "age-keygen")

-- | Run a tool: stdin bytes in, stdout and stderr captured, exit observed.
-- Left: the start failed, or a pipe of the tool could not be read (a tool
-- failure, A5).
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
        pure $ case (out :: Either IOException ByteString, err :: Either IOException ByteString) of
          (Right o, Right e) -> Right (ex, o, e)
          (Left e, _) -> Left (readFailure e)
          (_, Left e) -> Left (readFailure e)
      _ -> waitChild sp c >> pure (Left (BC.pack "the tool's pipes were not created"))
  where
    readFailure e = BC.pack "read |0: " <> ioCause (show e)

failure :: ChildExit -> ToolFailure
failure (Exited n) = ExitStatus n
failure (Signalled s) = KilledBy (signalName s)

-- | One record, as A5 classifies it, with the payload or the cause.
data Decrypt = DecryptOk Payload | DecryptUnreadable ByteString | DecryptFailure ByteString

decryptRecord :: Spawner -> Age -> KeyLine -> ByteString -> IO Decrypt
decryptRecord sp (Age age) key path = do
  h <- recordHeader path
  case h of
    HeaderUnreadable e -> pure (DecryptUnreadable (renderOsError e))
    HeaderFailure e -> pure (DecryptFailure (renderOsError e))
    HeaderOk -> do
      r <- runTool sp age (map BC.pack ["-d", "-i", "-", "--"] ++ [path]) (keyLineBytes key <> BC.pack "\n")
      pure $ case r of
        Left why -> DecryptFailure why
        -- A payload that fails C5 is unreadable for discovery (see `outcome`);
        -- the caller that wanted this record says "has invalid payload".
        Right (Exited 0, out, _) -> DecryptOk (mkPayload out)
        Right (Exited 1, _, err) -> DecryptUnreadable (ageMessage err)
        Right (ex, _, err) -> DecryptFailure (renderToolFailure (failure ex) <> firstLine err)

-- | Discovery's view of a record: the name only (a copy, C14), never the payload.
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
decryptAll :: Int -> Spawner -> Age -> KeyLine -> [ByteString] -> IO [(ByteString, Outcome)]
decryptAll bound sp age key paths = do
  sem <- newQSem bound
  boxes <- forM paths $ \p -> do
    box <- newEmptyMVar
    _ <- forkIO $ do
      r <- try (bracket_ (waitQSem sem) (signalQSem sem) (decryptRecord sp age key p >>= evaluate . outcome))
      putMVar box $ case r of
        Left (_ :: SomeException) -> ToolFailureOutcome (BC.pack "internal error")
        Right o -> o
    pure (p, box)
  forM boxes $ \(p, box) -> (,) p <$> takeMVar box

-- | age -e -r RECIPIENT, payload on stdin, ciphertext captured (A4).
encryptPayload :: Spawner -> Age -> ByteString -> Payload -> IO (Either ByteString ByteString)
encryptPayload sp (Age age) recipient payload = do
  r <- runTool sp age [BC.pack "-e", BC.pack "-r", recipient] (payloadBytes payload)
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> Right out
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)

-- | age-keygen -y with the key on stdin: the recipient (A3).
recipientOf :: Spawner -> AgeKeygen -> KeyLine -> IO (Either ByteString ByteString)
recipientOf sp (AgeKeygen keygen) key = do
  r <- runTool sp keygen [BC.pack "-y"] (keyLineBytes key <> BC.pack "\n")
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> case filter (not . B.null) (BC.lines out) of
      (l : _) -> Right (B.dropWhileEnd (== 13) l)
      [] -> Left (BC.pack "age-keygen printed no recipient")
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)

-- | age-keygen: a new X25519 key line, checked like any identity.
generateKey :: Spawner -> AgeKeygen -> IO (Either ByteString KeyLine)
generateKey sp (AgeKeygen keygen) = do
  r <- runTool sp keygen [] mempty
  pure $ case r of
    Left why -> Left why
    Right (Exited 0, out, _) -> case [l | l <- BC.lines out, BC.pack "AGE-SECRET-KEY-1" `B.isPrefixOf` l] of
      (l : _) -> either (const (Left (BC.pack "age-keygen printed an invalid key"))) Right (readIdentity l)
      [] -> Left (BC.pack "age-keygen printed no key")
    Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)

-- | age -p with the key on stdin. age asks for the passphrase itself, on the
-- terminal; it never passes through this program.
encryptWithPassphrase :: Spawner -> Age -> KeyLine -> IO (Either ByteString ByteString)
encryptWithPassphrase sp (Age age) key = withPassphrase <$> runTool sp age [BC.pack "-p"] (keyLineBytes key <> BC.pack "\n")

-- | age -d on a file that a passphrase encrypts (A9: never read as an option or
-- as standard input).
decryptWithPassphrase :: Spawner -> Age -> ByteString -> IO (Either ByteString ByteString)
decryptWithPassphrase sp (Age age) file = withPassphrase <$> runTool sp age [BC.pack "-d", BC.pack "--", named] mempty
  where
    named = if BC.pack "/" `B.isPrefixOf` file then file else BC.pack "./" <> file

withPassphrase :: Either ByteString (ChildExit, ByteString, ByteString) -> Either ByteString ByteString
withPassphrase r = case r of
  Left why -> Left why
  Right (Exited 0, out, _) -> Right out
  Right (Exited 1, _, err) -> Left (ageMessage err)
  Right (ex, _, err) -> Left (renderToolFailure (failure ex) <> firstLine err)
