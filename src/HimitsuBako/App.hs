-- | The commands: observe (arguments, environment, files, tools) into data,
-- decide with the pure core, act through the shell, in the baseline's order
-- of effects (C7, C14). Every expected failure leaves as "Error: ..." with
-- status 1 (INV-07). The command's lifetime (signals, output, temporary
-- files, children) belongs to the lifecycle of Shell.Signals (C2, A7, D12).
module HimitsuBako.App
  ( main
  ) where

import Control.Exception (AsyncException (UserInterrupt), SomeException, fromException, try)
import Control.Monad (forM_, unless, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (hPut)
import qualified Data.ByteString.Char8 as BC (pack)
import GHC.IO.Encoding (setFileSystemEncoding, setForeignEncoding, setLocaleEncoding)
import System.Environment (getProgName)
import System.Exit (ExitCode (..))
import System.IO (BufferMode (NoBuffering), hSetBinaryMode, hSetBuffering, mkTextEncoding, stderr, stdin, stdout)
import qualified System.Posix.Env.ByteString as Env (getArgs, getEnvironmentPrim)

import HimitsuBako.Core.Args (Command (..), Request (..), command, interpret)
import HimitsuBako.Core.Clear (cleanerArgument)
import HimitsuBako.Core.Error (AppError (..), OsErrorKind (..), osKind, renderError, usage, versionLine)
import HimitsuBako.Core.FsString (fromFsString)
import HimitsuBako.Core.Identity (KeyLine)
import HimitsuBako.Core.Location (Platform, StoreLayout (..), parseEnviron, resolveStore)
import HimitsuBako.Core.Name (StoredName, storedBytes, toStored, trimTypedLine, validateEntered)
import HimitsuBako.Core.Quote (goQuote)
import HimitsuBako.Core.Records (Discovery (..), Record (..), fzfInput, matchesFor, parseSelection, removeDuplicate)
import HimitsuBako.Core.Secret (Secret, decodePayload, encodePayload, samePayload, secretNull)
import HimitsuBako.Core.Tools (Backend (..), Role (..), d15Tmpdir)
import HimitsuBako.Shell.Age (Age, Decrypt (..), decryptRecord, encryptPayload, outcome, recipientOf)
import HimitsuBako.Shell.Cleaner (runCleaner, scheduleClear)
import HimitsuBako.Shell.Clipboard (readClipboard, resolveTool, writeClipboard)
import HimitsuBako.Shell.Command (App (..), Ctx (..), catchApp, discover, failWith, guard, io, needAge, needKeygen, orFail, say)
import HimitsuBako.Shell.Files
  ( commitCiphertext
  , ensureStoreDirs
  , listRecords
  , newRecordPath
  , removeFile
  , removeTemp
  , statSecretsDir
  , writeRecipient
  )
import HimitsuBako.Shell.Fzf (runFzf)
import HimitsuBako.Shell.Platform (currentPlatform)
import HimitsuBako.Shell.Probe (lookPath, runtimeDir)
import HimitsuBako.Shell.Process (newSpawner)
import HimitsuBako.Shell.Prompt (prompt)
import HimitsuBako.Shell.Signals (emit, finish, installHandlers, interrupted, newLifecycle)
import HimitsuBako.Shell.Store (forSave, forUse, identityCommand, identityKey, recipientRule, stillThere, withoutRecords)

data Ending = Done | ShowHelp

-- ---------------------------------------------------------------- entry

main :: IO ()
main = do
  -- First of all: from here until the process is gone, SIGINT, SIGTERM and
  -- SIGHUP end the command through the lifecycle (C2).
  sp <- newSpawner
  life <- newLifecycle sp removeTemp
  installHandlers life
  -- Bytes in, bytes out whatever the locale (INV-06): Strings that cross into
  -- the process library or come from the system round-trip every byte.
  enc <- mkTextEncoding "UTF-8//ROUNDTRIP"
  setLocaleEncoding enc
  setFileSystemEncoding enc
  setForeignEncoding enc
  mapM_ (`hSetBinaryMode` True) [stdin, stdout, stderr]
  -- Unbuffered: a write either reaches its descriptor or fails at once (D12).
  mapM_ (`hSetBuffering` NoBuffering) [stdout, stderr]
  args <- Env.getArgs
  vars <- parseEnviron <$> Env.getEnvironmentPrim
  -- The hidden entry of the cleaner (CL1): argv exactly one argument.
  when (args == [cleanerArgument]) $ do
    c <- try (runCleaner sp (`lookup` vars))
    case c of
      Left (ex :: SomeException) | Just UserInterrupt <- fromException ex -> interrupted life
      _ -> finish life (pure ()) ExitSuccess
  r <- try $ do
    prog <- fromFsString <$> getProgName
    let ctx = Ctx sp life (`lookup` vars)
    (,) prog <$> runApp (request ctx currentPlatform args)
  case r of
    Right (_, Right Done) -> finish life (pure ()) ExitSuccess
    Right (prog, Right ShowHelp) -> finish life (B.hPut stderr (usage currentPlatform prog)) ExitSuccess
    Right (prog, Left e) -> finish life (B.hPut stderr (renderError currentPlatform prog e)) (ExitFailure 1)
    Left (ex :: SomeException)
      | Just UserInterrupt <- fromException ex -> interrupted life
      | otherwise -> finish life (B.hPut stderr (renderError currentPlatform (BC.pack "himitsu-bako") Internal)) (ExitFailure 1)

request :: Ctx -> Platform -> [ByteString] -> App Ending
request ctx platform args = case interpret platform args of
  Left e -> failWith (ArgErr e)
  Right Help -> pure ShowHelp
  Right Version -> io (emit (cLife ctx) stdout versionLine) >> pure Done
  Right (Act mode timeout rest) -> do
    st <- either (failWith . ConfigDir) pure (resolveStore platform (cEnv ctx))
    cmd <- either (failWith . ArgErr) pure (command mode timeout rest)
    case cmd of
      CmdSave -> save ctx st
      CmdDelete -> delete ctx st
      CmdRename -> rename ctx st
      CmdRevealFzf t -> revealFzf ctx st t
      CmdRevealName n t -> revealName ctx st n t
      CmdIdentity c -> identityCommand ctx st c
    pure Done

-- ---------------------------------------------------------------- shared steps

-- | The baseline's ensureStoreForRead: secrets/ present and non-empty, then
-- the identity, which a command gets here or in `save`, once.
openForRead :: Ctx -> StoreLayout -> App ([ByteString], KeyLine)
openForRead ctx st = do
  s <- io (statSecretsDir (secretsDir st))
  case s of
    Left e | osKind e == NotFound -> noneYet
    Left e -> failWith (SecretsDirUnreadable e)
    Right () -> pure ()
  paths <- io (listRecords (secretsDir st))
  when (null paths) noneYet
  key <- identityKey <$> forUse ctx st
  pure (paths, key)
  where
    noneYet = withoutRecords st >> failWith NoSecretsYet

warnUnreadable :: Ctx -> Discovery -> App ()
warnUnreadable ctx d = forM_ (unreadable d) $ \p ->
  say ctx (BC.pack "Warning: skipping unreadable secret file " <> goQuote p <> BC.pack "\n")

-- | fzf over the readable records (C9, D5). Rename also needs age-keygen,
-- checked before fzf starts (D9).
choose :: Ctx -> StoreLayout -> ByteString -> Bool -> App (Age, KeyLine, Record)
choose ctx st promptText alsoKeygen = do
  (paths, key) <- openForRead ctx st
  fzf <- io (lookPath (cEnv ctx) (BC.pack "fzf")) >>= maybe (failWith FzfMissing) pure
  age <- needAge ctx
  when alsoKeygen (() <$ needKeygen ctx)
  d <- discover ctx age key paths
  warnUnreadable ctx d
  when (null (readable d)) (failWith NoReadable)
  out <- io (runFzf (cSpawner ctx) fzf promptText (fzfInput d)) >>= maybe (failWith NoSelection) pure
  r <- maybe (failWith InvalidSelection) pure (parseSelection d out)
  pure (age, key, r)

-- | The chosen record decrypted again (C14).
secretOf :: Ctx -> Age -> KeyLine -> Record -> App Secret
secretOf ctx age key r = do
  let name = storedBytes (recordName r)
  dec <- io (decryptRecord (cSpawner ctx) age key (recordPath r))
  case dec of
    DecryptOk payload -> maybe (failWith (InvalidPayload name)) (pure . snd) (decodePayload payload)
    DecryptUnreadable cause -> failWith (DecryptFailed name cause)
    DecryptFailure cause -> failWith (AgeFailed cause)

clipboardTool :: Ctx -> Role -> App (Backend, ByteString)
clipboardTool ctx role =
  io (resolveTool (cEnv ctx) role) >>= maybe (failWith (if role == Reader then NoReader else NoWriter)) pure

-- | The reveal's write and, with a positive timeout, the clear (C12): the
-- Secret goes to the writer's stdin and to the cleaner's, nowhere else (CL1).
copyToClipboard :: Ctx -> Secret -> Integer -> App ()
copyToClipboard ctx secret timeout = do
  (b, path) <- clipboardTool ctx Writer
  rd <- io (runtimeDir (cEnv ctx))
  let override = (\d -> (BC.pack "TMPDIR", d)) <$> d15Tmpdir (backendTool b) Writer (not (secretNull secret)) rd
  writeClipboard (cSpawner ctx) path (backendArgs b) override secret Nothing `orFail` ToolFailed
  -- As 1.1.0: a cleaner for every positive timeout, an empty secret's too
  -- (the cleaner decides: it ends at once without touching the clipboard,
  -- CL3); the notice after a complete handoff, the warning when there is
  -- none (CL6).
  when (timeout > 0) $ do
    scheduled <- io (scheduleClear (cSpawner ctx) timeout secret)
    case scheduled of
      -- CL6: no notice; the reveal still ends with status 0.
      Left why -> say ctx (BC.pack "Warning: could not schedule clipboard clear: " <> why <> BC.pack "\n")
      Right () -> say ctx (BC.pack ("Clipboard will be cleared in " ++ show timeout ++ "s.\n"))

-- ---------------------------------------------------------------- reveal

revealName :: Ctx -> StoreLayout -> ByteString -> Integer -> App ()
revealName ctx st raw timeout = do
  (paths, key) <- openForRead ctx st
  name <- either (failWith . BadName) pure (validateEntered raw)
  age <- needAge ctx
  d <- discover ctx age key paths
  case matchesFor (toStored name) d of
    [] -> failWith (NotFoundName raw)
    (r : _) -> do
      secret <- secretOf ctx age key r
      copyToClipboard ctx secret timeout

revealFzf :: Ctx -> StoreLayout -> Integer -> App ()
revealFzf ctx st timeout = do
  (age, key, r) <- choose ctx st (BC.pack "secret> ") False
  secret <- secretOf ctx age key r
  copyToClipboard ctx secret timeout

-- ---------------------------------------------------------------- delete

delete :: Ctx -> StoreLayout -> App ()
delete ctx st = do
  (_, _, r) <- choose ctx st (BC.pack "delete secret> ") False
  let name = storedBytes (recordName r)
  removeFile (recordPath r) `orFail` DeleteFailed name
  say ctx (BC.pack "Deleted " <> goQuote name <> BC.pack ".\n")

-- ---------------------------------------------------------------- rename

rename :: Ctx -> StoreLayout -> App ()
rename ctx st = do
  (age, key, r) <- choose ctx st (BC.pack "rename secret> ") True
  keygen <- needKeygen ctx
  let old = recordName r
  line <- prompt (emit (cLife ctx) stderr) (BC.pack "New secret name: ") `orFail` ReadNameFailed
  new <- toStored <$> either (failWith . BadName) pure (validateEntered (trimTypedLine line))
  if new == old
    then say ctx (BC.pack "Secret is already named " <> goQuote (storedBytes old) <> BC.pack ".\n")
    else do
      -- Looked up and decrypted after the prompt (C14).
      paths <- io (listRecords (secretsDir st))
      d <- discover ctx age key paths
      unless (null (matchesFor new d)) (failWith (AlreadyExists (storedBytes new)))
      secret <- secretOf ctx age key r
      recipient <- recipientOf (cSpawner ctx) keygen key `orFail` AgeFailed
      writeRecord ctx age key (secretsDir st) (recordPath r) new secret recipient (pure (Right ()))
        `catchApp` \e -> case e of
          AgeFailed c -> failWith (RenameFailed (storedBytes old) (BC.pack "age failed: " <> c))
          RawFailure c -> failWith (RenameFailed (storedBytes old) c)
          other -> failWith other
      say ctx (BC.pack "Renamed " <> goQuote (storedBytes old) <> BC.pack " to " <> goQuote (storedBytes new) <> BC.pack ".\n")

-- | Encrypt, then W1's commit with P1's verification: the new file must
-- decrypt, with the store identity, to exactly the intended payload. `ready`
-- is the last look before the commit.
writeRecord :: Ctx -> Age -> KeyLine -> ByteString -> ByteString -> StoredName -> Secret -> ByteString -> IO (Either ByteString ()) -> App ()
writeRecord ctx age key dir target name secret recipient ready = do
  let payload = encodePayload name secret
  ct <- encryptPayload (cSpawner ctx) age recipient payload `orFail` AgeFailed
  let verify tmp = do
        back <- decryptRecord (cSpawner ctx) age key tmp
        case back of
          DecryptOk p | samePayload p payload -> ready
          DecryptOk _ -> no (BC.pack "the new ciphertext does not decrypt to the intended payload")
          DecryptUnreadable c -> no (BC.pack "the new ciphertext does not decrypt: " <> c)
          DecryptFailure c -> no (BC.pack "age failed: " <> c)
  commitCiphertext (guard ctx) dir target ct verify `orFail` RawFailure
  where
    no = pure . Left

-- ---------------------------------------------------------------- save

save :: Ctx -> StoreLayout -> App ()
save ctx st = do
  ensureStoreDirs st `orFail` CreateStoreDir
  -- D9: a save runs both tools; both are checked here, after C7's
  -- directory step and before anything is created or prompted.
  age <- needAge ctx
  keygen <- needKeygen ctx
  identity <- forSave ctx st age keygen
  let key = identityKey identity
  recipient <- recipientOf (cSpawner ctx) keygen key `orFail` AgeFailed
  w <- io (writeRecipient (recipientRule identity) st recipient)
  case w of
    Left (Left p) -> failWith (RecipientIsIdentity p)
    Left (Right c) -> failWith (RecipientWrite c)
    Right () -> pure ()
  line <- prompt (emit (cLife ctx) stderr) (BC.pack "Secret name: ") `orFail` ReadNameFailed
  name <- toStored <$> either (failWith . BadName) pure (validateEntered (trimTypedLine line))
  (rb, readerPath) <- clipboardTool ctx Reader
  secret <- readClipboard (cSpawner ctx) readerPath (backendArgs rb) Nothing `orFail` ToolFailed
  when (secretNull secret) (failWith ClipboardEmpty)
  paths <- io (listRecords (secretsDir st))
  d <- discover ctx age key paths
  let matches = matchesFor name d
  target <- case matches of
    (r : _) -> pure (recordPath r)
    [] -> newRecordPath (secretsDir st) `orFail` RawFailure
  writeRecord ctx age key (secretsDir st) target name secret recipient (stillThere st identity)
  -- D16: each further duplicate is looked at again and removed only if it
  -- still decrypts to the saved name; otherwise it stays.
  forM_ (drop 1 matches) $ \dup -> do
    again <- io (decryptRecord (cSpawner ctx) age key (recordPath dup))
    when (removeDuplicate name (outcome again)) $ io (removeFile (recordPath dup)) >> pure ()
  say ctx (BC.pack "Saved " <> goQuote (storedBytes name) <> BC.pack ".\n")
