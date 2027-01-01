-- | Where a command gets the store's identity: on macOS from identity.enclave,
-- which a key of this Mac's Secure Enclave protects, or from identity.txt in a
-- store that was not migrated. The Linux form of the module has the same
-- interface.
--
-- No plaintext identity is published here (that function belongs to the Linux
-- form), identity.enclave is never replaced, changed or removed, and macOS asks
-- its user once per command.
module HimitsuBako.Shell.Store
  ( Identity
  , identityKey
  , forUse
  , forSave
  , withoutRecords
  , recipientRule
  , stillThere
  , identityCommand
  ) where

import Control.Exception (IOException, try)
import Control.Monad (forM_, unless, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (isPrefixOf, null)
import qualified Data.ByteString.Char8 as BC (pack)
import System.IO (hIsTerminalDevice, stderr, stdin)
import System.Posix.Terminal (TerminalState (Immediately), getTerminalAttributes, setTerminalAttributes)

import HimitsuBako.Core.Args (IdentityCommand (..))
import HimitsuBako.Core.Enclave (Failure (..), Refusal, failure)
import HimitsuBako.Core.Error (AppError (..), errorText)
import HimitsuBako.Core.Identity (IdentityProblem (..), KeyLine, keyLineBytes, readIdentity)
import HimitsuBako.Core.Location (StoreLayout (..))
import HimitsuBako.Core.Name (trimTypedLine)
import HimitsuBako.Core.ProtectedFile (decodeProtected, encodeProtected)
import HimitsuBako.Core.Protection
import HimitsuBako.Core.Records (Discovery (..))
import HimitsuBako.Core.StoreState (Action (..), Look (..), Operation (..), StoreState (..), action)
import HimitsuBako.Shell.Age (Age, AgeKeygen, decryptWithPassphrase, encryptWithPassphrase, generateKey)
import HimitsuBako.Shell.Command (App, Ctx (..), catchApp, discover, failWith, guard, io, needAge, orFail, say)
import HimitsuBako.Shell.Enclave (Interaction (MayAsk), seal, syncFully, unseal)
import HimitsuBako.Shell.Files
  ( BackupPlace (..)
  , PlainFault (..)
  , PlainFile (..)
  , Published (..)
  , RecipientRule (..)
  , Retired (..)
  , backupPlace
  , ensureStoreDirs
  , examinePlain
  , flushBackup
  , flushPath
  , lookAt
  , observeStore
  , openTerminal
  , publishProtected
  , readProtected
  , recordsOf
  , removeTemp
  , retirePlain
  , writeBackup
  )
import HimitsuBako.Shell.Plain (loadPlain, plainForSave)
import HimitsuBako.Shell.Prompt (prompt)
import HimitsuBako.Shell.Signals (emit, keeping, releaseTemp, restoringTerminal)

data Identity
  = Plain KeyLine
  | Opened KeyLine ByteString  -- ^ with the bytes of identity.enclave that were opened

identityKey :: Identity -> KeyLine
identityKey i = case i of
  Plain k -> k
  Opened k _ -> k

refuse :: StoreLayout -> Problem -> App a
refuse st = failWith . RawFailure . problemText st

-- | The refusals of the core's table.
refused :: StoreLayout -> StoreState -> Action -> App a
refused st s a = case a of
  RefuseNothing -> refuse st NoIdentityYet
  RefuseIdentity -> refuse st (HasIdentity (if s == Legacy then identityFile st else protectedFile st))
  RefuseBoth -> refuse st TwoIdentities
  RefuseLost -> refuse st NoIdentityForRecords
  RefuseUnclear e -> refuse st (StateUnclear e)
  _ -> failWith Internal

-- ---------------------------------------------------------------- the identity for a command

-- | For reveal, rename and delete.
forUse :: Ctx -> StoreLayout -> App Identity
forUse _ st = do
  s <- io (observeStore st)
  case action Use s of
    AsBefore -> Plain <$> loadPlain st
    Unprotect -> unprotect st (BC.pack "open your secret store")
    a -> refused st s a

-- | For a save, which creates the identity of a new store.
forSave :: Ctx -> StoreLayout -> Age -> AgeKeygen -> App Identity
forSave ctx st age keygen = do
  s <- io (observeStore st)
  case action Save s of
    AsBefore -> plainForSave st >>= maybe (refuse st IdentityChangedMeanwhile) (pure . Plain)
    Unprotect -> unprotect st (BC.pack "save to your secret store")
    Provision -> do
      backup <- askForBackup ctx st AskNew
      key <- generateKey (cSpawner ctx) keygen `orFail` AgeFailed
      made <- protect ctx st age (BC.pack "protect the identity of your new secret store") backup ((== s) <$> observeStore st) key
      case made of
        Nothing -> forSave ctx st age keygen
        Just file -> do
          say ctx (provisioned st)
          forM_ backup (say ctx . backupWritten)
          pure (Opened key file)
    a -> refused st s a

-- | Before a reading command says that a store has no secrets yet.
withoutRecords :: StoreLayout -> App ()
withoutRecords st = do
  s <- io (observeStore st)
  case action Use s of
    AsBefore -> pure ()
    Unprotect -> pure ()
    a -> refused st s a

-- | W3, for the identity that a save uses.
recipientRule :: Identity -> RecipientRule
recipientRule i = case i of
  Plain _ -> PlainOrProtected
  Opened _ _ -> ProtectedOnly

-- | Directly before a save commits its record: the identity it encrypts to is
-- still the store's only one. Left: why not.
stillThere :: StoreLayout -> Identity -> IO (Either ByteString ())
stillThere st i = case i of
  Plain _ -> pure (Right ())
  Opened _ file -> do
    plain <- lookAt (identityFile st)
    now <- readProtected (protectedFile st)
    pure $ case (plain, now) of
      (There, _) -> no TwoIdentities
      (NoLook e, _) -> no (StateUnclear e)
      (Missing, Right bytes) | bytes == file -> Right ()
      _ -> no IdentityChangedMeanwhile
  where
    no = Left . problemText st

-- | identity.enclave, after macOS has asked its user: the one question of a
-- command that uses a protected identity.
unprotect :: StoreLayout -> ByteString -> App Identity
unprotect st why = do
  file <- io (readProtected (protectedFile st)) >>= either (refuse st . FileUnreadable) pure
  sealed <- either (refuse st . FileFormat) pure (decodeProtected file)
  line <- io (unseal MayAsk why sealed) >>= either (refuse st . NotOpened) pure
  key <- either (const (refuse st ContentNoKey)) pure (readIdentity line)
  pure (Opened key file)

-- ---------------------------------------------------------------- a new protected identity

-- | The one sequence for a new, an imported and a restored key: protect it and
-- open it again (the one question), then the backup, then the publication, for
-- which nobody is waited for any more. Nothing: another command was faster; what
-- this one made is gone. Otherwise the bytes of the published file, which this
-- command has opened and compared.
--
-- The backup is registered for removal from its creation to the publication,
-- and the same step that publishes ends that (`keeping`).
protect :: Ctx -> StoreLayout -> Age -> ByteString -> Maybe ByteString -> IO Bool -> KeyLine -> App (Maybe ByteString)
protect ctx st age why backup ready key = do
  sealed <- io (seal (keyLineBytes key)) >>= either (refuse st . NotSealed) pure
  let file = encodeProtected sealed
  again <- either (const (refuse st SealedOtherwise)) pure (decodeProtected file)
  line <- io (unseal MayAsk why again) >>= either (refuse st . newlySealed) pure
  unless (line == keyLineBytes key) (refuse st SealedOtherwise)
  forM_ backup (makeBackup ctx st age key)
  published <-
    (publishProtected syncFully (guard ctx) (keeping (cLife ctx) kept) ready st file `orFail` (RawFailure . problemText st . NotWritten))
      `catchApp` \e -> maybe (failWith e) (\f -> discard ctx f e) backup
  case published of
    FoundTheirs -> do
      forM_ backup (io . dropBackup ctx)
      say ctx (overtaken backup)
      pure Nothing
    PublishedOurs -> do
      (flushPath syncFully (storeDir st) `orFail` (RawFailure . problemText st . NotConfirmed)) `saying` backup
      pure (Just file)
  where
    kept = maybe [] pure backup

-- | No advice about a file that does not exist yet.
newlySealed :: Refusal -> Problem
newlySealed r
  | failure r `elem` [Cancelled, NoQuestion, NotAuthorized] = NotOpened r
  | otherwise = NotSealed r

-- | A failure after the publication: the backup stays, and the text says so.
saying :: App a -> Maybe ByteString -> App a
saying act backup = act `catchApp` \e -> failWith (maybe e (\f -> RawFailure (withBackupKept f (errorText e))) backup)

dropBackup :: Ctx -> ByteString -> IO ()
dropBackup ctx file = removeTemp file >> releaseTemp (cLife ctx) file

-- | A failure after the backup was made and before the publication.
discard :: Ctx -> ByteString -> AppError -> App a
discard ctx file e = io (dropBackup ctx file) >> failWith (RawFailure (withBackupRemoved file (errorText e)))

-- ---------------------------------------------------------------- the backup

-- | The explicit answer of a person, before anything is made: only a terminal
-- on standard input answers, never a pipe, whatever it holds.
askForBackup :: Ctx -> StoreLayout -> Asking -> App (Maybe ByteString)
askForBackup ctx st asking = do
  terminal <- io (try (hIsTerminalDevice stdin) :: IO (Either IOException Bool))
  unless (terminal == Right True) (refuse st NoTerminal)
  say ctx (warning asking)
  line <- ask question
  case answer line of
    Nothing -> refuse st NotAnswered
    Just SkipBackup -> pure Nothing
    Just MakeBackup -> do
      file <- trimTypedLine <$> ask placeQuestion
      newBackup st file
      pure (Just file)
  where
    ask text = prompt (emit (cLife ctx) stderr) text `orFail` RawFailure

-- | A name for a new backup, and a terminal where age can ask.
newBackup :: StoreLayout -> ByteString -> App ()
newBackup st file = do
  named st file
  place <- io (backupPlace st file)
  case place of
    PlaceFree -> pure ()
    PlaceTaken -> refuse st (BackupExists file)
    PlaceInStore -> refuse st (BackupInStore file)
    PlaceError e -> refuse st (BackupUnplaced e)
  passphraseTerminal st

named :: StoreLayout -> ByteString -> App ()
named st file = do
  when (B.null file) (refuse st NoBackupName)
  when (BC.pack "~" `B.isPrefixOf` file) (refuse st (BackupTilde file))

passphraseTerminal :: StoreLayout -> App ()
passphraseTerminal st = io openTerminal >>= maybe (refuse st NoPassphraseTerminal) (const (pure ()))

-- | age asks on the terminal; whatever ends it, the terminal is then as before.
-- The descriptor stays open until the command ends: a signal may need it.
atTerminal :: Ctx -> IO a -> IO a
atTerminal ctx act = do
  terminal <- openTerminal
  settings <- maybe (pure Nothing) (\fd -> either none (Just . (,) fd) <$> try (getTerminalAttributes fd)) terminal
  case settings of
    Nothing -> act
    Just (fd, was) -> restoringTerminal (cLife ctx) (setTerminalAttributes fd was Immediately) act
  where
    none :: IOException -> Maybe a
    none _ = Nothing

-- | The backup written, opened again from the file, compared, and on stable
-- storage. It stays registered for removal; on a failure here it is gone.
makeBackup :: Ctx -> StoreLayout -> Age -> KeyLine -> ByteString -> App ()
makeBackup ctx st age key file = do
  say ctx passphraseNotice
  text <- atTerminal ctx (encryptWithPassphrase (cSpawner ctx) age key) `orFail` failedWith
  writeBackup syncFully (guard ctx) file text `orFail` failedWith
  check `catchApp` discard ctx file
  where
    failedWith = RawFailure . problemText st . BackupFailed file
    check = do
      back <- atTerminal ctx (decryptWithPassphrase (cSpawner ctx) age file) `orFail` (RawFailure . problemText st . BackupUnopened file)
      unless (either (const False) ((== keyLineBytes key) . keyLineBytes) (readIdentity back)) (refuse st (BackupDiffers file))
      flushBackup syncFully file `orFail` failedWith

-- ---------------------------------------------------------------- the commands on the identity

identityCommand :: Ctx -> StoreLayout -> IdentityCommand -> App ()
identityCommand ctx st c = case c of
  MigrateIdentity -> migrate ctx st
  BackupIdentity file -> backUp ctx st file
  RestoreIdentity file -> restore ctx st file

migrate :: Ctx -> StoreLayout -> App ()
migrate ctx st = do
  s <- io (observeStore st)
  case action Migrate s of
    AlreadyProtected -> say ctx (alreadyProtected st)
    MigrateNow -> do
      age <- needAge ctx
      plain <- plainIdentity st
      backup <- askForBackup ctx st AskMigrate
      let unchanged = do
            now <- observeStore st
            file <- examinePlain st
            pure (now == s && either (const False) (samePlain plain) file)
      made <- protect ctx st age (BC.pack "protect the identity of your secret store") backup unchanged (plainKey plain)
      case made of
        Nothing -> migrate ctx st
        Just file -> do
          retire st file plain `saying` backup
          say ctx (migrated st)
          forM_ backup (say ctx . backupWritten)
    FinishMigration -> finish ctx st
    a -> refused st s a
  where
    samePlain a b = plainBytes a == plainBytes b && plainPlace a == plainPlace b

-- | Both files are there: an unfinished migration, or an identity that another
-- version made beside a protected one.
finish :: Ctx -> StoreLayout -> App ()
finish ctx st = do
  age <- needAge ctx
  plain <- plainIdentity st
  file <- io (readProtected (protectedFile st)) >>= either (refuse st . BesidePlain . FileUnreadable) pure
  sealed <- either (refuse st . BesidePlain . FileFormat) pure (decodeProtected file)
  line <- io (unseal MayAsk (BC.pack "finish protecting the identity of your secret store") sealed) >>= either (refuse st . BesidePlain . NotOpened) pure
  key <- either (const (refuse st (BesidePlain ContentNoKey))) pure (readIdentity line)
  if keyLineBytes key == keyLineBytes (plainKey plain)
    then do
      -- The command that published it may have ended before the disk confirmed it.
      flushPath syncFully (protectedFile st) `orFail` notConfirmed
      flushPath syncFully (storeDir st) `orFail` notConfirmed
      retire st file plain
      say ctx (migrated st)
      say ctx finished
    else do
      paths <- io (recordsOf (secretsDir st)) >>= either (refuse st . StateUnclear) pure
      first <- length . readable <$> discover ctx age (plainKey plain) paths
      second <- length . readable <$> discover ctx age key paths
      refuse st (Differing (length paths) first second)
  where
    notConfirmed = RawFailure . problemText st . NotConfirmed

plainIdentity :: StoreLayout -> App PlainFile
plainIdentity st = io (examinePlain st) >>= either fault pure
  where
    fault f = case f of
      PlainError e -> failWith (IdentityRead e)
      PlainNoFile -> refuse st PlainIsNoFile
      PlainNames n -> refuse st (PlainHasNames n)
      PlainIsRecipient -> refuse st PlainIsRecipientFile
      PlainFurtherLine -> refuse st PlainHasFurtherLine
      PlainNoKey NoIdentity -> failWith (IdentityEmpty (identityFile st))
      PlainNoKey (InvalidIdentity c) -> failWith (IdentityInvalid (identityFile st) c)

-- | The removal of the plaintext identity (retirePlain has its conditions).
retire :: StoreLayout -> ByteString -> PlainFile -> App ()
retire st opened plain = do
  r <- io (retirePlain st opened plain)
  case r of
    Retired -> () <$ io (flushPath syncFully (storeDir st))
    PlainChanged -> refuse st PlainWasChanged
    ProtectedChanged -> refuse st ProtectedWasChanged
    RetireError e -> refuse st (PlainNotRemoved e)

backUp :: Ctx -> StoreLayout -> ByteString -> App ()
backUp ctx st file = do
  s <- io (observeStore st)
  case action Backup s of
    AsBefore -> make (loadPlain st)
    Unprotect -> make (identityKey <$> unprotect st (BC.pack "make a backup of the identity of your secret store"))
    a -> refused st s a
  where
    make access = do
      newBackup st file
      age <- needAge ctx
      key <- access
      makeBackup ctx st age key file
      io (releaseTemp (cLife ctx) file)
      say ctx (backupWritten file)

restore :: Ctx -> StoreLayout -> ByteString -> App ()
restore ctx st file = do
  s <- io (observeStore st)
  case action Restore s of
    RestoreNew -> from s (const (pure Nothing))
    RestoreLost -> from s (fmap Just . opens)
    a -> refused st s a
  where
    from s try_ = do
      named st file
      passphraseTerminal st
      age <- needAge ctx
      content <- atTerminal ctx (decryptWithPassphrase (cSpawner ctx) age file) `orFail` (RawFailure . problemText st . BackupUnopened file)
      key <- either (const (refuse st (BackupNoKey file))) pure (readIdentity content)
      records <- try_ (age, key)
      ensureStoreDirs st `orFail` CreateStoreDir
      made <- protect ctx st age (BC.pack "protect the restored identity of your secret store") Nothing ((== s) <$> observeStore st) key
      maybe (restore ctx st file) (const (say ctx (restored st records))) made
    opens (age, key) = do
      paths <- io (recordsOf (secretsDir st)) >>= either (refuse st . StateUnclear) pure
      n <- length . readable <$> discover ctx age key paths
      when (n == 0) (refuse st (BackupOpensNothing file (length paths)))
      pure (length paths, n)
