-- | The commands: observe (arguments, environment, files, tools) into data,
-- decide with the pure core, act through the shell, in the baseline's order
-- of effects (C7, C14). Every expected failure leaves as "Error: ..." with
-- status 1 (INV-07); SIGINT, SIGTERM and SIGHUP end the command by that
-- signal after cleanup (C2).
module HimitsuBako.App
  ( main
  ) where

import Control.Concurrent (myThreadId)
import Control.Exception (IOException, SomeException, catch, fromException, try)
import Control.Monad (forM_, unless, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hPut, null)
import qualified Data.ByteString.Char8 as BC (pack)
import System.Environment (getProgName)
import GHC.IO.Encoding (setFileSystemEncoding, setForeignEncoding, setLocaleEncoding)
import System.Exit (ExitCode (..), exitWith)
import System.IO (hFlush, hSetBinaryMode, mkTextEncoding, stderr, stdin, stdout)
import System.Info (os)
import qualified System.Posix.Env.ByteString as Env (getArgs, getEnvironment)

import HimitsuBako.Core.Args (Command (..), Request (..), command, interpret)
import HimitsuBako.Core.Error (AppError (..), OsErrorKind (..), osKind, renderError, usage, versionLine)
import HimitsuBako.Core.FsString (fromFsString)
import HimitsuBako.Core.Identity (IdentityProblem (..), KeyLine, readIdentity)
import HimitsuBako.Core.Location (Platform (..), StoreLayout (..), resolveStore)
import HimitsuBako.Core.Name (StoredName, storedBytes, toStored, trimTypedLine, validateEntered)
import HimitsuBako.Core.Quote (goQuote)
import HimitsuBako.Core.Records (Discovery (..), Record (..), discovery, fzfInput, matchesFor, parseSelection)
import HimitsuBako.Core.Secret (Secret, decodePayload, encodePayload, mkSecret, secretBytes, secretNull)
import HimitsuBako.Core.Tools (Backend (..), Role (..), chooseBackend, d15Tmpdir)
import HimitsuBako.Shell.Age (AgeTools, Decrypt (..), decryptAll, decryptRecord, encryptPayload, findAge, generateKey, recipientOf)
import HimitsuBako.Shell.Clipboard (readClipboard, writeClipboard)
import HimitsuBako.Shell.Files
  ( IdentityPresence (..)
  , Published (..)
  , commitCiphertext
  , ensureStoreDirs
  , identityPresence
  , listRecords
  , newRecordPath
  , publishIdentity
  , readWhole
  , removeFile
  , statSecretsDir
  , writeRecipient
  )
import HimitsuBako.Shell.Fzf (runFzf)
import HimitsuBako.Shell.Probe (lookPath, runtimeDir, sessionFacts)
import HimitsuBako.Shell.Process (Spawner, newSpawner, stopAll)
import HimitsuBako.Shell.Prompt (prompt)
import HimitsuBako.Shell.Signals (Interrupted (..), dieBy, installInterruptHandlers)

-- ---------------------------------------------------------------- plumbing

-- | IO that can fail with an AppError.
newtype App a = App {runApp :: IO (Either AppError a)}

instance Functor App where
  fmap f (App m) = App (fmap (fmap f) m)

instance Applicative App where
  pure = App . pure . Right
  App f <*> App x = App $ do
    a <- f
    case a of
      Left e -> pure (Left e)
      Right g -> fmap g <$> x

instance Monad App where
  App m >>= k = App $ do
    a <- m
    case a of
      Left e -> pure (Left e)
      Right x -> runApp (k x)

io :: IO a -> App a
io = App . fmap Right

failWith :: AppError -> App a
failWith = App . pure . Left

orFail :: IO (Either e a) -> (e -> AppError) -> App a
orFail m f = App (either (Left . f) Right <$> m)

say :: ByteString -> App ()
say t = io (B.hPut stderr t)

data Ctx = Ctx
  { cSpawner :: Spawner
  , cEnv :: ByteString -> Maybe ByteString
  }

-- | Discovery runs at most this many age processes at once (A6).
discoveryBound :: Int
discoveryBound = 8

data Ending = Done | ShowHelp

-- ---------------------------------------------------------------- entry

main :: IO ()
main = do
  -- Bytes in, bytes out whatever the locale (INV-06): Strings that cross into
  -- the process library or come from the system round-trip every byte.
  enc <- mkTextEncoding "UTF-8//ROUNDTRIP"
  setLocaleEncoding enc
  setFileSystemEncoding enc
  setForeignEncoding enc
  me <- myThreadId
  installInterruptHandlers me
  mapM_ (`hSetBinaryMode` True) [stdin, stdout, stderr]
  sp <- newSpawner
  code <-
    ( do
        args <- Env.getArgs
        vars <- Env.getEnvironment
        prog <- fromFsString <$> getProgName
        let ctx = Ctx sp (`lookup` vars)
            platform = if os == "darwin" then MacOS else Linux
        r <- runApp (request ctx platform args)
        case r of
          Right Done -> pure ExitSuccess
          Right ShowHelp -> B.hPut stderr (usage prog) >> pure ExitSuccess
          Left e -> B.hPut stderr (renderError prog e) >> pure (ExitFailure 1)
    )
      `catch` \(e :: SomeException) -> case fromException e of
        Just (Interrupted s) -> stopAll sp >> dieBy s
        Nothing -> do
          stopAll sp
          -- A closed stdout or stderr ends the command without a trace (D12);
          -- anything else unexpected still leaves through the Error: form.
          _ <- try (B.hPut stderr (BC.pack "Error: " <> BC.pack (show e) <> BC.pack "\n")) :: IO (Either IOException ())
          pure (ExitFailure 1)
  exitWith code

request :: Ctx -> Platform -> [ByteString] -> App Ending
request ctx platform args = case interpret args of
  Left e -> failWith (ArgErr e)
  Right Help -> pure ShowHelp
  Right Version -> io (B.hPut stdout versionLine >> hFlush stdout) >> pure Done
  Right (Act mode timeout rest) -> do
    st <- either (failWith . ConfigDir) pure (resolveStore platform (cEnv ctx))
    cmd <- either (failWith . ArgErr) pure (command mode timeout rest)
    case cmd of
      CmdSave -> save ctx st
      CmdDelete -> delete ctx st
      CmdRename -> rename ctx st
      CmdRevealFzf t -> revealFzf ctx st t
      CmdRevealName n t -> revealName ctx st n t
    pure Done

-- ---------------------------------------------------------------- shared steps

ageTools :: Ctx -> App AgeTools
ageTools ctx = io (findAge (cEnv ctx)) >>= maybe (failWith AgeMissing) pure

loadIdentity :: StoreLayout -> App KeyLine
loadIdentity st = do
  content <- readWhole (identityFile st) `orFail` IdentityRead
  case readIdentity content of
    Right k -> pure k
    Left NoIdentity -> failWith (IdentityEmpty (identityFile st))
    Left (InvalidIdentity c) -> failWith (IdentityInvalid (identityFile st) c)

-- | The baseline's ensureStoreForRead: secrets/ present and non-empty, then
-- the identity.
openForRead :: StoreLayout -> App ([ByteString], KeyLine)
openForRead st = do
  s <- io (statSecretsDir (secretsDir st))
  case s of
    Left e | osKind e == NotFound -> failWith NoSecretsYet
    Left e -> failWith (SecretsDirUnreadable e)
    Right () -> pure ()
  paths <- io (listRecords (secretsDir st))
  when (null paths) (failWith NoSecretsYet)
  key <- loadIdentity st
  pure (paths, key)

-- | Every record decrypted (A5, A6); a tool failure ends the command.
discover :: Ctx -> AgeTools -> KeyLine -> [ByteString] -> App Discovery
discover ctx tools key paths = do
  outs <- io (decryptAll discoveryBound (cSpawner ctx) tools key paths)
  either (failWith . AgeFailed) pure (discovery outs)

warnUnreadable :: Discovery -> App ()
warnUnreadable d = forM_ (unreadable d) $ \p ->
  say (BC.pack "Warning: skipping unreadable secret file " <> goQuote p <> BC.pack "\n")

-- | fzf over the readable records (C9, D5).
choose :: Ctx -> StoreLayout -> ByteString -> App (AgeTools, KeyLine, Record)
choose ctx st promptText = do
  (paths, key) <- openForRead st
  fzf <- io (lookPath (cEnv ctx) (BC.pack "fzf")) >>= maybe (failWith FzfMissing) pure
  tools <- ageTools ctx
  d <- discover ctx tools key paths
  warnUnreadable d
  when (null (readable d)) (failWith NoReadable)
  out <- io (runFzf (cSpawner ctx) fzf promptText (fzfInput d)) >>= maybe (failWith NoSelection) pure
  r <- maybe (failWith InvalidSelection) pure (parseSelection d out)
  pure (tools, key, r)

-- | The chosen record decrypted again (C14).
secretOf :: Ctx -> AgeTools -> KeyLine -> Record -> App Secret
secretOf ctx tools key r = do
  let name = storedBytes (recordName r)
  dec <- io (decryptRecord (cSpawner ctx) tools key (recordPath r))
  case dec of
    DecryptOk payload -> maybe (failWith (InvalidPayload name)) (pure . snd) (decodePayload payload)
    DecryptUnreadable cause -> failWith (DecryptFailed name cause)
    DecryptFailure cause -> failWith (AgeFailed cause)

clipboardTool :: Ctx -> Role -> App (Backend, ByteString)
clipboardTool ctx role = do
  let names = map BC.pack ["pbpaste", "pbcopy", "wl-paste", "wl-copy", "xclip", "xsel"]
  found <- io (mapM (\n -> (,) n <$> lookPath (cEnv ctx) n) names)
  session <- io (sessionFacts (cEnv ctx))
  let available n = maybe False (/= Nothing) (lookup n found)
  case chooseBackend role available session of
    Nothing -> failWith (if role == Reader then NoReader else NoWriter)
    Just b -> case lookup (backendName b) found of
      Just (Just path) -> pure (b, path)
      _ -> failWith (if role == Reader then NoReader else NoWriter)

copyToClipboard :: Ctx -> Secret -> Integer -> App ()
copyToClipboard ctx secret timeout = do
  (b, path) <- clipboardTool ctx Writer
  rd <- io (runtimeDir (cEnv ctx))
  let override = (\d -> (BC.pack "TMPDIR", d)) <$> d15Tmpdir (backendTool b) Writer (not (secretNull secret)) rd
  writeClipboard (cSpawner ctx) path (backendArgs b) override (secretBytes secret) `orFail` ToolFailed
  -- Interim state of cp-store: the cleaner arrives at cp-cleaner.
  when (timeout > 0) $
    say (BC.pack "Warning: could not schedule clipboard clear: the clipboard cleaner is not available in this build\n")

-- ---------------------------------------------------------------- reveal

revealName :: Ctx -> StoreLayout -> ByteString -> Integer -> App ()
revealName ctx st raw timeout = do
  (paths, key) <- openForRead st
  name <- either (failWith . BadName) pure (validateEntered raw)
  tools <- ageTools ctx
  d <- discover ctx tools key paths
  case matchesFor (toStored name) d of
    [] -> failWith (NotFoundName raw)
    (r : _) -> do
      secret <- secretOf ctx tools key r
      copyToClipboard ctx secret timeout

revealFzf :: Ctx -> StoreLayout -> Integer -> App ()
revealFzf ctx st timeout = do
  (tools, key, r) <- choose ctx st (BC.pack "secret> ")
  secret <- secretOf ctx tools key r
  copyToClipboard ctx secret timeout

-- ---------------------------------------------------------------- delete

delete :: Ctx -> StoreLayout -> App ()
delete ctx st = do
  (_, _, r) <- choose ctx st (BC.pack "delete secret> ")
  let name = storedBytes (recordName r)
  removeFile (recordPath r) `orFail` DeleteFailed name
  say (BC.pack "Deleted " <> goQuote name <> BC.pack ".\n")

-- ---------------------------------------------------------------- rename

rename :: Ctx -> StoreLayout -> App ()
rename ctx st = do
  (tools, key, r) <- choose ctx st (BC.pack "rename secret> ")
  let old = recordName r
  line <- prompt (BC.pack "New secret name: ") `orFail` ReadNameFailed
  new <- toStored <$> either (failWith . BadName) pure (validateEntered (trimTypedLine line))
  if new == old
    then say (BC.pack "Secret is already named " <> goQuote (storedBytes old) <> BC.pack ".\n")
    else do
      -- Looked up and decrypted after the prompt (C14).
      paths <- io (listRecords (secretsDir st))
      d <- discover ctx tools key paths
      unless (null (matchesFor new d)) (failWith (AlreadyExists (storedBytes new)))
      secret <- secretOf ctx tools key r
      recipient <- recipientOf (cSpawner ctx) tools key `orFail` AgeFailed
      writeRecord ctx tools key (secretsDir st) (recordPath r) new secret recipient
        `catchApp` \e -> case e of
          AgeFailed c -> failWith (RenameFailed (storedBytes old) (BC.pack "age failed: " <> c))
          RawFailure c -> failWith (RenameFailed (storedBytes old) c)
          other -> failWith other
      say (BC.pack "Renamed " <> goQuote (storedBytes old) <> BC.pack " to " <> goQuote (storedBytes new) <> BC.pack ".\n")

catchApp :: App a -> (AppError -> App a) -> App a
catchApp (App m) h = App $ m >>= either (runApp . h) (pure . Right)

-- | Encrypt, then W1's commit with P1's verification: the new file must
-- decrypt, with the store identity, to exactly the intended payload.
writeRecord :: Ctx -> AgeTools -> KeyLine -> ByteString -> ByteString -> StoredName -> Secret -> ByteString -> App ()
writeRecord ctx tools key dir target name secret recipient = do
  let payload = encodePayload name secret
  ct <- encryptPayload (cSpawner ctx) tools recipient payload `orFail` AgeFailed
  let verify tmp = do
        back <- decryptRecord (cSpawner ctx) tools key tmp
        pure $ case back of
          DecryptOk p | p == payload -> Right ()
          DecryptOk _ -> Left (BC.pack "the new ciphertext does not decrypt to the intended payload")
          DecryptUnreadable c -> Left (BC.pack "the new ciphertext does not decrypt: " <> c)
          DecryptFailure c -> Left (BC.pack "age failed: " <> c)
  commitCiphertext dir target ct verify `orFail` RawFailure

-- ---------------------------------------------------------------- save

save :: Ctx -> StoreLayout -> App ()
save ctx st = do
  ensureStoreDirs st `orFail` CreateStoreDir
  key <- storeIdentity ctx st
  tools <- ageTools ctx
  recipient <- recipientOf (cSpawner ctx) tools key `orFail` AgeFailed
  w <- io (writeRecipient st recipient)
  case w of
    Left (Left p) -> failWith (RecipientIsIdentity p)
    Left (Right c) -> failWith (RecipientWrite c)
    Right () -> pure ()
  line <- prompt (BC.pack "Secret name: ") `orFail` ReadNameFailed
  name <- toStored <$> either (failWith . BadName) pure (validateEntered (trimTypedLine line))
  (rb, readerPath) <- clipboardTool ctx Reader
  clip <- readClipboard (cSpawner ctx) readerPath (backendArgs rb) `orFail` ToolFailed
  when (B.null clip) (failWith ClipboardEmpty)
  let secret = mkSecret clip
  paths <- io (listRecords (secretsDir st))
  d <- discover ctx tools key paths
  let matches = matchesFor name d
  target <- case matches of
    (r : _) -> pure (recordPath r)
    [] -> newRecordPath (secretsDir st) `orFail` OsFailure
  writeRecord ctx tools key (secretsDir st) target name secret recipient
  -- D16: each further duplicate is looked at again and removed only if it
  -- still decrypts to the saved name; otherwise it stays.
  forM_ (drop 1 matches) $ \dup -> do
    again <- io (decryptRecord (cSpawner ctx) tools key (recordPath dup))
    case again of
      DecryptOk p | fmap fst (decodePayload p) == Just name -> io (removeFile (recordPath dup)) >> pure ()
      _ -> pure ()
  say (BC.pack "Saved " <> goQuote (storedBytes name) <> BC.pack ".\n")

-- | The identity for a save: the existing one, or a new one (W2), after
-- D4's and D6's refusals.
storeIdentity :: Ctx -> StoreLayout -> App KeyLine
storeIdentity ctx st = do
  presence <- io (identityPresence (identityFile st))
  case presence of
    IdentityPresent -> loadIdentity st
    _ -> do
      paths <- io (listRecords (secretsDir st))
      if not (null paths)
        then do
          -- Looked up again after the listing: a concurrent first save is no lost identity.
          again <- io (identityPresence (identityFile st))
          if again == IdentityPresent then loadIdentity st else failWith (IdentityMissingWithSecrets (identityFile st))
        else
          if presence == IdentityDangling
            then failWith (IdentityDanglingLink (identityFile st))
            else createIdentity ctx st

createIdentity :: Ctx -> StoreLayout -> App KeyLine
createIdentity ctx st = do
  tools <- ageTools ctx
  say (BC.pack "Creating local age identity at " <> identityFile st <> BC.pack "\n")
  key <- generateKey (cSpawner ctx) tools `orFail` AgeFailed
  published <- publishIdentity st key `orFail` IdentityWrite
  case published of
    PublishedOurs -> pure key
    FoundTheirs -> loadIdentity st
