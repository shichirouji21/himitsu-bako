-- | What the program says about a protected identity (macOS): the questions,
-- the results, and every reason for which a command ends. Pure.
module HimitsuBako.Core.Protection
  ( Problem (..)
  , problemText
  , Answer (..)
  , answer
  , Asking (..)
  , warning
  , question
  , placeQuestion
  , passphraseNotice
  , migrated
  , provisioned
  , restored
  , backupWritten
  , backupLost
  , finished
  , alreadyProtected
  , overtaken
  , BackupNow (..)
  , withBackup
  , Origin (..)
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC (pack)

import HimitsuBako.Core.Enclave (Failure (..), Refusal (..), failure)
import HimitsuBako.Core.Error (OsError, renderOsError)
import HimitsuBako.Core.Identity (trimSpace)
import HimitsuBako.Core.Location (StoreLayout (..))
import HimitsuBako.Core.ProtectedFile (Unreadable (..))
import HimitsuBako.Core.Quote (goQuote)

-- | Which of the three made a protected identity.
data Origin = NewStore | Migration | Restoration
  deriving (Eq, Show)

data Problem
  = TwoIdentities
  | NoIdentityForRecords
  | NoIdentityYet
  | HasIdentity ByteString
  | StateUnclear OsError
  | NotOpened Refusal
  | NotSealed Refusal
  | SealedOtherwise  -- ^ what was unsealed is not what was sealed
  | FileUnreadable OsError
  | FileFormat Unreadable
  | ContentNoKey
  | NoTerminal
  | NoPassphraseTerminal
  | NotAnswered
  | PlainIsNoFile
  | PlainHasNames Int
  | PlainIsRecipientFile
  | PlainHasFurtherLine
  | PlainHasFurtherKey
  | EnclaveIsLink
  | PlainWasChanged
  | ProtectedWasChanged
  | PlainNotRemoved OsError
  | NoBackupName
  | BackupTilde ByteString
  | BackupExists ByteString
  | BackupInStore ByteString
  | BackupUnplaced OsError
  | BackupFailed ByteString ByteString  -- ^ file, cause
  | BackupDiffers ByteString
  | BackupNotStanding ByteString (Maybe Bool)  -- ^ for a publication: whether the store changed too
  | BackupUnopened ByteString ByteString  -- ^ file, cause
  | BackupNoKey ByteString
  | BackupOpensNothing ByteString Int
  | NotWritten ByteString
  | NotConfirmed Origin ByteString
  | IdentityChangedMeanwhile
  | Differing Int Int Int  -- ^ records, opened with identity.txt, opened with identity.enclave
  | BesidePlain Problem  -- ^ the same with the protected file, where identity.txt is there too

-- | A file that this Mac cannot use is put away, never deleted, and only where
-- the reason is known: an error that explains nothing leads to no advice.
problemText :: StoreLayout -> Problem -> ByteString
problemText st (BesidePlain p) =
  explain st (BC.pack "; " <> goQuote (identityFile st) <> BC.pack " is untouched, and moving the other file aside (do not delete it) returns the store to it") p
problemText st p = explain st (BC.pack ". If you have a backup: move that file aside (do not delete it) and run himitsu-bako --restore FILE") p

explain :: StoreLayout -> ByteString -> Problem -> ByteString
explain st aside p = case p of
  BesidePlain q -> explain st aside q
  TwoIdentities ->
    s "the store has two identities, " <> plain <> s " and " <> enclave
      <> s "; himitsu-bako --migrate finishes an unfinished migration, or says how the two differ"
  NoIdentityForRecords ->
    s "the store " <> goQuote (storeRoot st)
      <> s " contains secrets and no identity; put its identity file back, or restore a backup of it with himitsu-bako --restore FILE"
  NoIdentityYet -> s "the store " <> goQuote (storeRoot st) <> s " has no identity yet; the first save creates one"
  HasIdentity f -> s "the store already has the identity " <> goQuote f <> s ", and an identity is never replaced; to use another one, move that file aside first (do not delete it)"
  StateUnclear e -> s "could not tell whether the store has an identity: " <> renderOsError e
  NotOpened r -> case failure r of
    Cancelled -> notOpened <> s "the request was cancelled"
    NoQuestion -> notOpened <> s "macOS cannot ask for Touch ID or the password in this session"
    NotAuthorized -> notOpened <> s "macOS did not authorize it (" <> code r <> s ")"
    KeyUnusable -> s "this Mac cannot open " <> enclave <> s ": the file is from another Mac, or this Mac was erased or repaired since, or the file is damaged" <> aside
    NotDecrypted -> s "the content of " <> enclave <> s " could not be decrypted" <> aside
    _ -> notOpened <> unexplained r
  NotSealed r -> s "this Mac's Secure Enclave did not protect the identity: " <> unexplained r
  SealedOtherwise -> s "the protected identity did not open to the same key; nothing was changed"
  FileUnreadable e -> renderOsError e
  FileFormat OtherVersion -> enclave <> s " was written by another version of himitsu-bako"
  FileFormat Malformed -> enclave <> s " is damaged, or is no file of himitsu-bako" <> aside
  ContentNoKey -> s "the content of " <> enclave <> s " is not an age identity" <> aside
  NoTerminal -> s "this needs a terminal: the program asks whether to make a backup of the identity first. No identity was created or changed"
  NoPassphraseTerminal -> s "this needs a terminal: age asks there for the passphrase of the backup"
  NotAnswered -> s "neither \"backup\" nor \"skip\" was answered. No identity was created or changed"
  PlainIsNoFile -> plain <> s " is not a regular file (a symbolic link, for example); nothing was changed"
  PlainHasNames n ->
    plain <> s (" has " ++ show n ++ " names (hard links), and the others would keep the key unprotected; remove them first. ")
      <> s "If the store directory has a file .hb-identity-*, an interrupted save left it. Nothing was changed"
  PlainIsRecipientFile -> plain <> s " and " <> goQuote (recipientFile st) <> s " are the same file; nothing was changed"
  PlainHasFurtherLine -> plain <> s " holds a further line besides the key, which would be lost; move it elsewhere first. Nothing was changed"
  PlainHasFurtherKey -> plain <> s " holds another secret key in a comment, which would be lost; move it elsewhere first. Nothing was changed"
  EnclaveIsLink -> enclave <> s " is a symbolic link, and without " <> plain <> s " the key would lie only where it leads; put the file itself there first. Nothing was changed"
  PlainWasChanged -> plain <> s " is no longer the file that was imported, and was not removed; himitsu-bako --migrate says what to do"
  ProtectedWasChanged -> enclave <> s " is no longer the file that this command opened, so " <> plain <> s " was not removed; himitsu-bako --migrate says what to do"
  PlainNotRemoved e ->
    s "the identity is protected, and the unprotected file could not be removed: " <> renderOsError e
      <> s ". Until it is gone no other command runs. Either make it removable (a file that Finder calls locked is not) and run himitsu-bako --migrate again, or move "
      <> enclave <> s " aside (do not delete it) to go back to the unprotected identity"
  NoBackupName -> s "the backup needs a file name"
  BackupTilde f -> s "the name " <> goQuote f <> s " begins with ~, which is not replaced by the home directory here; write the whole path, or ./~ for a file of that name"
  BackupExists f -> goQuote f <> s " exists already; a backup never replaces a file"
  BackupInStore f -> goQuote f <> s " lies in the store; a backup belongs on another disk or machine"
  BackupUnplaced e -> s "the backup cannot be written there: " <> renderOsError e
  BackupFailed f c -> s "no backup was made at " <> goQuote f <> s ": " <> c
  BackupDiffers f -> s "the backup " <> goQuote f <> s " did not open to the same identity"
  BackupNotStanding f publication ->
    goQuote f <> s " is no longer the backup that was checked, so there is no backup" <> case publication of
      Nothing -> mempty
      Just False -> s ". This command published no identity"
      Just True -> s ". This command published no identity, and something else changed the store meanwhile"
  BackupUnopened f c -> s "could not open the backup " <> goQuote f <> s ": " <> c
  BackupNoKey f -> s "the backup " <> goQuote f <> s " does not hold an age identity"
  BackupOpensNothing f n -> s "the identity in " <> goQuote f <> s (" opens none of the " ++ show n ++ " records of this store; nothing was changed")
  NotWritten c -> s "failed to write the protected identity: " <> c
  NotConfirmed origin c ->
    s "the protected identity " <> enclave <> s " was written, and the disk did not confirm it (" <> c <> s "). " <> case origin of
      NewStore -> s "No secret was saved; save it again"
      Migration -> plain <> s " is still there; himitsu-bako --migrate confirms and finishes"
      Restoration -> s "The store can be used, and nothing has to be repeated; keep the backup"
  IdentityChangedMeanwhile -> s "the identity of the store was changed meanwhile; nothing was saved"
  Differing n a b ->
    plain <> s " and " <> enclave <> s (" hold different identities. Of " ++ show n ++ " records the first opens " ++ show a ++ " and the second " ++ show b)
      <> s ". Nothing was changed. Keep the one that opens your secrets and move the other file aside (do not delete it): what only identity.txt opens stays readable with age -d -i"
  where
    s = BC.pack
    plain = goQuote (identityFile st)
    enclave = goQuote (protectedFile st)
    notOpened = s "the identity was not opened: "
    code r = errorDomain r <> s (" " ++ show (errorCode r))
    unexplained r = s (show (refusedStep r)) <> s ", " <> (if errorDomain r == mempty then s "no reason given" else code r)

-- ---------------------------------------------------------------- the backup question

-- | What is about to happen to the identity.
data Asking = AskNew | AskMigrate
  deriving (Eq, Show)

data Answer = MakeBackup | SkipBackup
  deriving (Eq, Show)

-- | The whole word and nothing else; any other text ends the command.
answer :: ByteString -> Maybe Answer
answer line
  | word == BC.pack "backup" = Just MakeBackup
  | word == BC.pack "skip" = Just SkipBackup
  | otherwise = Nothing
  where
    word = trimSpace line

warning :: Asking -> ByteString
warning asking =
  BC.pack $
    ( case asking of
        AskNew -> "This creates the identity of a new store, the key to all its secrets.\n"
        AskMigrate -> "This protects the identity of the store, the key to all its secrets, and removes the unprotected file with its comments.\n"
    )
      ++ "From then on only this Mac can open it, and macOS asks for Touch ID or your password each time.\n"
      ++ ( case asking of
            AskNew -> ""
            AskMigrate -> "If other machines use the same store directory, they can no longer open it.\n"
         )
      ++ "If this Mac is lost, erased or repaired and there is no backup of the identity, all secrets are lost.\n"

question :: ByteString
question = BC.pack "Type backup to make one now, or skip to go on without one: "

placeQuestion :: ByteString
placeQuestion = BC.pack "New file for the backup: "

passphraseNotice :: ByteString
passphraseNotice =
  BC.pack
    "age asks for a passphrase twice, and a third time to check the backup. Without the passphrase nobody can open the backup: keep it in a safe place. If you leave it empty, age makes one and shows it here once.\n"

-- ---------------------------------------------------------------- results

backupWritten :: ByteString -> ByteString
backupWritten f = BC.pack "The backup " <> goQuote f <> BC.pack " was checked and opens to this identity, with its passphrase only. It does not hold the secrets themselves.\n"

-- | After the publication, when the file is not the one that was checked.
backupLost :: ByteString -> ByteString
backupLost f = BC.pack "Warning: " <> goQuote f <> BC.pack " is no longer the backup that was checked. Make another one now: himitsu-bako --backup FILE\n"

provisioned :: StoreLayout -> ByteString
provisioned st = BC.pack "Created the protected identity " <> goQuote (protectedFile st) <> BC.pack ".\n"

restored :: StoreLayout -> Maybe (Int, Int) -> ByteString
restored st records =
  BC.pack "Restored the identity as " <> goQuote (protectedFile st) <> BC.pack ", protected by this Mac.\n" <> case records of
    Just (n, opened) | opened < n -> BC.pack ("It does not open " ++ show (n - opened) ++ " of the " ++ show n ++ " records.\n")
    _ -> mempty

migrated :: StoreLayout -> ByteString
migrated st =
  BC.pack "The identity is now protected, in " <> goQuote (protectedFile st) <> BC.pack "; " <> goQuote (identityFile st)
    <> BC.pack " was removed. Older copies of that file, in backups or snapshots, still hold the key.\n"

finished :: ByteString
finished = BC.pack "This command did not check a backup; himitsu-bako --backup FILE makes one.\n"

alreadyProtected :: StoreLayout -> ByteString
alreadyProtected st = BC.pack "The identity is protected already, in " <> goQuote (protectedFile st) <> BC.pack ".\n"

-- | The store is not what it was when the command began, and is looked at again.
overtaken :: Maybe (ByteString, BackupNow) -> ByteString
overtaken backup = BC.pack "The store changed meanwhile, and is looked at again" <> maybe mempty (uncurry backupNow) backup <> BC.pack ".\n"

-- | What was seen of a backup after the command gave it up, or kept it.
data BackupNow
  = BackupRemoved
  | BackupAway
  | BackupOther
  | BackupStuck OsError
  | BackupStays
  | BackupChanged

-- | A reason, and after it what became of the backup.
withBackup :: ByteString -> BackupNow -> ByteString -> ByteString
withBackup file now why = why <> backupNow file now

backupNow :: ByteString -> BackupNow -> ByteString
backupNow file now = case now of
  BackupRemoved -> s "; the backup " <> f <> s " was removed"
  BackupAway -> s "; the backup " <> f <> s " is no longer there"
  BackupOther -> s "; " <> f <> s " is another file by now, and was left alone"
  BackupStuck e -> s "; the backup " <> f <> s " could not be removed (" <> renderOsError e <> s "), and does not count as one"
  BackupStays -> s "; the backup " <> f <> s " was checked and stays"
  BackupChanged -> s "; " <> f <> s " is no longer the backup that was checked"
  where
    s = BC.pack
    f = goQuote file
