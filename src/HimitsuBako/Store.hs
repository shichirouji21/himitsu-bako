-- | The encrypted store on disk: discovery, record scans, identity custody,
-- private publication and the mutation lock.
--
-- Mutations (saving, renaming, deleting, identity creation and recipient
-- refresh) run under an exclusive OS lock on the effective secrets
-- directory and only after both managed directories and the existing
-- identity are verified to be owner-private. Files are written to private
-- stages outside the discovery pattern and published by atomic directory
-- entry operations; nothing is truncated in place.
module HimitsuBako.Store
  ( Store (..)
  , rawPath
  , listCiphertexts
  , loadIdentityForRead
  , Scanned (..)
  , scanRecords
  , findFirstMatch
  , readSelected
  , SelectedRecord (..)
  , prepareSave
  , commitSave
  , SaveResult (..)
  , renameRecord
  , RenameResult (..)
  , deleteRecord
  ) where

import Control.Exception (IOException, bracketOnError, finally, try)
import Control.Monad (forM, when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Data.Char (toLower)
import Data.Either (isRight)
import Data.List (isPrefixOf, isSuffixOf, sortOn)
import GHC.IO.Exception (IOException (..))
import HimitsuBako.Age
import HimitsuBako.Identity
import HimitsuBako.Location (StorePaths (..))
import HimitsuBako.Messages
import HimitsuBako.Name
import HimitsuBako.Payload
import HimitsuBako.Plan
import HimitsuBako.Platform
import System.Directory (getSymbolicLinkTarget, listDirectory)
import System.FilePath (isAbsolute, takeDirectory, takeFileName, (</>))
import System.IO (hClose, hPutStr, stderr)

data Store = Store
  { storePaths :: StorePaths
  , storeAge :: AgeTools
  }

-- | Original bytes of a path, for Go-style quoting in messages.
rawPath :: FilePath -> IO ByteString
rawPath = rawArgument

lockWaitMicros :: Int
lockWaitMicros = 30 * 1000000

-- * Discovery

-- | Entries named @*.age@ (any leading character, including a dot) in the
-- secrets directory, sorted by their byte representation, as the baseline's
-- glob was. A missing directory means no secrets; any other failure to
-- list it is an error rather than an empty result.
listCiphertexts :: StorePaths -> IO (Either Failure [FilePath])
listCiphertexts paths = do
  let dir = storeSecretsDir paths
  kind <- targetKind dir
  case kind of
    Right KindMissing -> pure (Left NoSecretsYet)
    Right KindDirectory -> do
      listed <- try (listDirectory dir)
      case listed of
        Left e -> pure (Left (SecretsDirUnreadable (ioe_description e)))
        Right names -> do
          let candidates = filter (".age" `isSuffixOf`) names
          keyed <- forM candidates $ \n -> (,n) <$> rawArgument n
          pure (Right [joinPath dir n | (_, n) <- sortOn fst keyed])
    Right _ -> pure (Left (SecretsDirUnreadable "not a directory"))
    Left e -> pure (Left (SecretsDirUnreadable (ioe_description e)))

joinPath :: FilePath -> FilePath -> FilePath
joinPath dir name = dir </> name

-- * Identity

loadIdentityFrom :: AgeTools -> FilePath -> IO (Either Failure Identity)
loadIdentityFrom tools path = do
  raw <- rawPath path
  contents <- readRegularFile path
  case contents of
    Left (EntryUnavailable why) -> pure (Left (IdentityUnreadable raw why))
    Left NotRegularFile -> pure (Left (IdentityNotRegular raw))
    Left (ReadFailed e) -> pure (Left (IdentityUnreadable raw (ioe_description e)))
    Right bytes -> case authoritativeIdentity bytes of
      Left NoIdentityLine -> pure (Left (IdentityHasNoKey raw))
      Left NotX25519Identity -> pure (Left (IdentityInvalid raw))
      Right candidate -> do
        validated <- validateIdentity tools candidate
        pure $ case validated of
          Right identity -> Right identity
          Left IdentityRejected -> Left (IdentityInvalid raw)
          Left AgeToolsMissing -> Left AgeMissing
          Left (AgeRunFailed why) -> Left (AgeFailure why)

-- | Read access needs no privacy proof, so existing stores stay readable.
loadIdentityForRead :: Store -> IO (Either Failure Identity)
loadIdentityForRead store = loadIdentityFrom (storeAge store) (storeIdentityFile (storePaths store))

-- | Mutation requires the existing identity to resolve to a regular file
-- that is effectively private to the current user.
loadIdentityForMutation :: Store -> IO (Either Failure Identity)
loadIdentityForMutation store = do
  let path = storeIdentityFile (storePaths store)
  raw <- rawPath path
  kind <- targetKind path
  case kind of
    Right KindRegular -> do
      privacy <- effectivePrivacy path
      case privacy of
        Private -> loadIdentityFrom (storeAge store) path
        NotPrivate why -> pure (Left (IdentityNotPrivate raw why))
        PrivacyUnverifiable why -> pure (Left (IdentityNotPrivate raw why))
    Right KindMissing -> pure (Left (IdentityUnreadable raw "no such file or directory"))
    Right _ -> pure (Left (IdentityNotRegular raw))
    Left e -> pure (Left (IdentityUnreadable raw (ioe_description e)))

-- * Scanning

data Scanned = Scanned
  { scannedPath :: FilePath
  , scannedName :: Maybe StoredName
  , -- | The ciphertext bytes that were authenticated (empty when unreadable).
    scannedCiphertext :: ByteString
  }

-- | Decrypt every record for its name. Unreadable records are reported
-- through the callback; an infrastructure failure stops the scan.
scanRecords :: Store -> Identity -> (FilePath -> IO ()) -> [FilePath] -> IO (Either Failure [Scanned])
scanRecords store identity onUnreadable = go []
  where
    go acc [] = pure (Right (reverse acc))
    go acc (path : rest) = do
      r <- decryptRecord (storeAge store) identity path
      case r of
        Left e -> pure (Left (ageFailure e))
        Right RecordSkipped -> onUnreadable path >> go (Scanned path Nothing B.empty : acc) rest
        Right (RecordPlaintext plaintext ciphertext) -> case decodePayload plaintext of
          Nothing -> onUnreadable path >> go (Scanned path Nothing B.empty : acc) rest
          Just payload -> go (Scanned path (Just (payloadName payload)) ciphertext : acc) rest

ageFailure :: AgeError -> Failure
ageFailure = \case
  AgeToolsMissing -> AgeMissing
  AgeRunFailed why -> AgeFailure why
  IdentityRejected -> AgeFailure "age rejected the identity"

-- | Exact lookup: the first matching record in discovery order, skipping
-- unreadable records quietly. Later records are not decrypted.
findFirstMatch :: Store -> Identity -> SecretName -> [FilePath] -> IO (Either Failure (Maybe Payload))
findFirstMatch store identity name = go
  where
    go [] = pure (Right Nothing)
    go (path : rest) = do
      r <- decryptRecord (storeAge store) identity path
      case r of
        Left e -> pure (Left (ageFailure e))
        Right RecordSkipped -> go rest
        Right (RecordPlaintext plaintext _) -> case decodePayload plaintext of
          Just payload | sameName name (payloadName payload) -> pure (Right (Just payload))
          _ -> go rest

-- | A record offered by the picker.
data SelectedRecord = SelectedRecord
  { selectedPath :: FilePath
  , selectedName :: StoredName
  , selectedCiphertext :: ByteString
  }

-- | Decrypt the selected record again and require that it is still the
-- offered record: the same name, and for mutations the same ciphertext.
readSelected :: Store -> Identity -> Bool -> SelectedRecord -> IO (Either Failure Payload)
readSelected store identity requireSameCiphertext sel = do
  let nameBytes = storedNameBytes (selectedName sel)
  r <- decryptRecord (storeAge store) identity (selectedPath sel)
  pure $ case r of
    Left e -> Left (ageFailure e)
    Right RecordSkipped -> Left (SecretChanged nameBytes)
    Right (RecordPlaintext plaintext ciphertext)
      | requireSameCiphertext && ciphertext /= selectedCiphertext sel -> Left (SecretChanged nameBytes)
      | otherwise -> case decodePayload plaintext of
          Just payload | payloadName payload == selectedName sel -> Right payload
          _ -> Left (SecretChanged nameBytes)

-- * Managed directories

data DirState = OrdinaryDir | RedirectedDir
  deriving stock (Eq)

-- | Establish an owner-private managed directory. Ordinary directories the
-- user owns are created or tightened; a redirect (symbolic link) is used
-- only when its target is already private and is never modified.
ensureManagedDir :: Bool -> FilePath -> IO (Either Failure DirState)
ensureManagedDir allowCreate path = do
  raw <- rawPath path
  kind <- entryKind path
  case kind of
    Left e -> pure (Left (DirectoryCreateFailed raw (ioe_description e)))
    Right KindMissing
      | allowCreate -> do
          created <- try (createPrivateDirectories path)
          case created of
            Left e -> pure (Left (DirectoryCreateFailed raw (ioe_description e)))
            Right () -> ensureManagedDir False path
      | otherwise -> pure (Left NoSecretsYet)
    Right KindDirectory -> do
      privacy <- hardenOwnedDirectory path
      pure $ case privacy of
        Private -> Right OrdinaryDir
        NotPrivate why -> Left (DirectoryNotPrivate raw why)
        PrivacyUnverifiable why -> Left (DirectoryNotPrivate raw why)
    Right KindSymlink -> do
      target <- targetKind path
      case target of
        Right KindDirectory -> do
          privacy <- effectivePrivacy path
          pure $ case privacy of
            Private -> Right RedirectedDir
            NotPrivate why -> Left (DirectoryNotPrivate raw why)
            PrivacyUnverifiable why -> Left (DirectoryNotPrivate raw why)
        _ -> pure (Left (DirectoryUnsuitable raw))
    Right _ -> pure (Left (DirectoryUnsuitable raw))

-- | Create a directory and any missing ancestors with private permissions,
-- as the baseline's MkdirAll(..., 0700) did.
createPrivateDirectories :: FilePath -> IO ()
createPrivateDirectories path = do
  kind <- entryKind path
  case kind of
    Right KindMissing -> do
      let parent = takeDirectory path
      when (parent /= path) (createPrivateDirectories parent)
      r <- try (createPrivateDirectory path)
      case r of
        Right () -> pure ()
        Left e -> do
          -- Another process may have created it in the meantime.
          again <- entryKind path
          case again of
            Right KindMissing -> ioError e
            _ -> pure ()
    _ -> pure ()

-- | Run an action while holding the store's mutation lock, after verifying
-- (and where allowed, creating) both managed directories.
withMutationLock :: Store -> Bool -> (DirState -> IO (Either Failure a)) -> IO (Either Failure a)
withMutationLock store allowCreate act = do
  let paths = storePaths store
  rootState <- ensureManagedDir allowCreate (storeRoot paths)
  case rootState of
    Left e -> pure (Left e)
    Right _ -> do
      secretsState <- ensureManagedDir allowCreate (storeSecretsDir paths)
      case secretsState of
        Left e -> pure (Left e)
        Right dirState -> do
          acquired <- try (acquireDirectoryLock lockWaitMicros (storeSecretsDir paths))
          case acquired of
            Left e -> pure (Left (SecretsDirUnreadable (ioe_description e)))
            Right Nothing -> pure (Left StoreBusy)
            Right (Just lock) ->
              (do removeStaleStages (storeRoot paths); removeStaleStages (storeSecretsDir paths); act dirState)
                `finally` releaseDirectoryLock lock

stagePrefix, stageSuffix :: String
stagePrefix = ".himitsu-bako-"
stageSuffix = ".stage"

-- | Under the lock no other participant has a stage open, so any stage left
-- in a managed directory is from an interrupted run and is removed.
removeStaleStages :: FilePath -> IO ()
removeStaleStages dir = do
  listed <- try (listDirectory dir) :: IO (Either IOException [FilePath])
  case listed of
    Left _ -> pure ()
    Right names -> do
      let stale = [n | n <- names, stagePrefix `isPrefixOf` n, stageSuffix `isSuffixOf` n]
      mapM_ (removeIfRegular . (dir </>)) stale
  where
    removeIfRegular p = do
      kind <- entryKind p
      when (kind == Right KindRegular) (safely (removeEntry p))

newStageName :: IO FilePath
newStageName = do
  token <- randomToken
  pure (stagePrefix ++ token ++ stageSuffix)

randomToken :: IO String
randomToken = do
  bytes <- randomBytes 8
  let alphabet = ['a' .. 'z'] ++ ['A' .. 'Z'] ++ ['0' .. '9']
  pure [alphabet !! (fromIntegral b `mod` length alphabet) | b <- B.unpack bytes]

-- | Write bytes to a new private stage in a directory and hand it to the
-- publication step. The stage is removed if anything fails before the
-- publication step takes ownership of it.
withStage :: FilePath -> (FilePath -> StageFile -> IO (Either Failure ())) -> (FilePath -> IO (Either Failure a)) -> IO (Either Failure a)
withStage dir write publish = do
  name <- newStageName
  let path = dir </> name
  bracketOnError (createStageFile path) (\st -> safely (hClose (stageHandle st)) >> safely (removeEntry path)) $ \st -> do
    privacy <- effectivePrivacy path
    written <- case privacy of
      Private -> write path st
      NotPrivate why -> pure (Left (WriteFailed ("the new file is not private: " ++ why)))
      PrivacyUnverifiable why -> pure (Left (WriteFailed ("the new file's privacy could not be verified: " ++ why)))
    ready <- case written of
      Left e -> pure (Left e)
      Right () -> either (Left . WriteFailed . ioe_description) Right <$> try (syncStage st)
    hClose (stageHandle st)
    case ready of
      Left e -> safely (removeEntry path) >> pure (Left e)
      Right () -> do
        result <- publish path
        -- A stage that publication did not consume is removed.
        stillThere <- entryKind path
        when (stillThere == Right KindRegular) (safely (removeEntry path))
        pure result

safely :: IO () -> IO ()
safely act = do
  _ <- try act :: IO (Either IOException ())
  pure ()

-- * Dependencies

entryKeyFor :: FilePath -> IO EntryKey
entryKeyFor path = do
  let dir = takeDirectory path
  parent <- parentIdentity dir
  pure (EntryKey (maybe (ParentText dir) (uncurry ParentId) parent) (map toLower (takeFileName path)))

-- | Every entry traversed while resolving a path through symbolic links,
-- starting with the entry itself.
chainOf :: FilePath -> IO [EntryKey]
chainOf = go (40 :: Int)
  where
    go n path = do
      key <- entryKeyFor path
      kind <- entryKind path
      case kind of
        Right KindSymlink | n > 0 -> do
          target <- try (getSymbolicLinkTarget path) :: IO (Either IOException FilePath)
          case target of
            Right t -> (key :) <$> go (n - 1) (if isAbsolute t then t else takeDirectory path </> t)
            Left _ -> pure [key]
        _ -> pure [key]

dependentsOf :: [FilePath] -> IO [Dependent]
dependentsOf paths = forM paths $ \p -> do
  chain <- chainOf p
  pure (Dependent (head' chain) chain)
  where
    head' (k : _) = k
    head' [] = EntryKey (ParentText "") ""

-- | Protected entries: the identity and every discovered ciphertext entry.
storeDependents :: Store -> IO (Either Failure [Dependent])
storeDependents store = do
  listed <- listCiphertexts (storePaths store)
  case listed of
    Left NoSecretsYet -> Right <$> dependentsOf [storeIdentityFile (storePaths store)]
    Left e -> pure (Left e)
    Right paths -> Right <$> dependentsOf (storeIdentityFile (storePaths store) : paths)

-- * Save

-- | Save preparation, run before the name prompt (as in the baseline):
-- directories, identity (created only for an uninitialized ordinary
-- store) and the derived recipient.
prepareSave :: Store -> IO (Either Failure Identity)
prepareSave store = withMutationLock store True $ \secretsState -> do
  identity <- establishIdentity store secretsState
  case identity of
    Left e -> pure (Left e)
    Right ident -> do
      refreshed <- refreshRecipient store ident
      pure (ident <$ refreshed)

establishIdentity :: Store -> DirState -> IO (Either Failure Identity)
establishIdentity store secretsState = do
  let paths = storePaths store
      path = storeIdentityFile paths
  raw <- rawPath path
  kind <- entryKind path
  case kind of
    Right KindMissing
      | secretsState == RedirectedDir -> do
          rawDir <- rawPath (storeSecretsDir paths)
          pure (Left (RedirectedSecretsNeedIdentity rawDir))
      | otherwise -> do
          existing <- listCiphertexts paths
          case existing of
            Right (_ : _) -> pure (Left (IdentityMissingWithSecrets raw))
            Left e | e /= NoSecretsYet -> pure (Left e)
            _ -> createIdentity store path
    _ -> loadIdentityForMutation store

createIdentity :: Store -> FilePath -> IO (Either Failure Identity)
createIdentity store path = do
  hPutStr stderr (creatingIdentityNotice path)
  generated <- generateIdentityLine (storeAge store)
  case generated of
    Left e -> pure (Left (ageFailure e))
    Right candidate -> do
      validated <- validateIdentity (storeAge store) candidate
      case validated of
        Left e -> pure (Left (ageFailure e))
        Right identity -> do
          let dir = takeDirectory path
          published <-
            withStage
              dir
              (\_ st -> Right <$> B.hPut (stageHandle st) (candidateBytes candidate <> "\n"))
              ( \stage -> do
                  r <- publishNoClobber stage path
                  syncDirectory dir
                  pure $ case r of
                    Right () -> Right ()
                    Left () -> Left (AgeFailure "an identity file appeared while creating one; nothing was changed")
              )
          pure (identity <$ published)

-- | Make @recipient.txt@ hold the recipient derived from the identity,
-- replacing the directory entry (never writing through it), and refusing
-- when the identity or a record depends on the entry through a link.
refreshRecipient :: Store -> Identity -> IO (Either Failure ())
refreshRecipient store identity = do
  let paths = storePaths store
      path = storeRecipientFile paths
      expected = recipientText (identityRecipient identity) <> "\n"
  raw <- rawPath path
  entry <- entryKind path
  current <- case entry of
    Right KindMissing -> pure (Right Nothing)
    Right KindRegular -> readCurrent path raw
    Right KindSymlink -> do
      target <- targetKind path
      case target of
        Right KindRegular -> readCurrent path raw
        Right KindMissing -> pure (Right Nothing)
        _ -> pure (Left (RecipientNotRegular raw))
    Right _ -> pure (Left (RecipientNotRegular raw))
    Left e -> pure (Left (RecipientWriteFailed (ioe_description e)))
  case current of
    Left e -> pure (Left e)
    Right (Just bytes) | bytes == expected -> pure (Right ())
    Right _ -> do
      key <- entryKeyFor path
      dependents <- storeDependents store
      case dependents of
        Left e -> pure (Left e)
        Right ds
          | not (null (dependencyConflicts [ReplaceEntry key] ds)) -> pure (Left (RecipientDependency raw))
          | otherwise -> do
              let dir = takeDirectory path
              withStage
                dir
                (\_ st -> Right <$> B.hPut (stageHandle st) expected)
                ( \stage -> do
                    r <- try (publishReplace stage path)
                    syncDirectory dir
                    pure $ case r of
                      Right () -> Right ()
                      Left e -> Left (RecipientWriteFailed (ioe_description e))
                )
  where
    readCurrent path raw = do
      r <- readRegularFile path
      pure $ case r of
        Right bytes -> Right (Just bytes)
        Left NotRegularFile -> Left (RecipientNotRegular raw)
        Left _ -> Right Nothing

data SaveResult = SaveResult
  { -- | Older duplicates that could not be retired after the commit.
    saveIncompleteCleanup :: Int
  }

-- | Commit a save: re-verify the identity, scan, publish the new record at
-- the first match (or a new name), then retire later duplicates.
commitSave :: Store -> Identity -> SecretName -> ByteString -> IO (Either Failure SaveResult)
commitSave store prepared name secret = withMutationLock store False $ \_ -> do
  current <- loadIdentityForMutation store
  case current of
    Left e -> pure (Left e)
    Right identity
      | identityRecipient identity /= identityRecipient prepared -> pure (Left IdentityChanged)
      | otherwise -> do
          listed <- listOrEmpty
          case listed of
            Left e -> pure (Left e)
            Right paths -> do
              scanned <- scanRecords store identity (const (pure ())) paths
              case scanned of
                Left e -> pure (Left e)
                Right records -> do
                  entries <- toEntries records
                  let payload = encodePayload (storedFromSecret name) secret
                  case planSave name entries of
                    CreateNew -> createRecord identity payload
                    Overwrite target duplicates -> overwriteRecord identity payload target duplicates
  where
    paths0 = storePaths store
    listOrEmpty = do
      r <- listCiphertexts paths0
      pure $ case r of
        Left NoSecretsYet -> Right []
        other -> other
    createRecord identity payload = do
      dependents <- storeDependents store
      case dependents of
        Left e -> pure (Left e)
        Right ds -> do
          result <-
            withStage
              (storeSecretsDir paths0)
              (encryptInto identity payload)
              (publishNew ds (100 :: Int))
          pure (SaveResult 0 <$ result)
    publishNew ds attempts stage
      | attempts <= 0 = pure (Left (WriteFailed "could not allocate unique secret file"))
      | otherwise = do
          token <- randomToken
          let final = storeSecretsDir paths0 </> ("secret." ++ token ++ ".age")
          key <- entryKeyFor final
          if not (null (dependencyConflicts [CreateEntry key] ds))
            then publishNew ds (attempts - 1) stage
            else do
              r <- try (publishNoClobber stage final)
              case r of
                Right (Right ()) -> syncDirectory (storeSecretsDir paths0) >> pure (Right ())
                Right (Left ()) -> publishNew ds (attempts - 1) stage
                Left e -> pure (Left (WriteFailed (ioe_description e)))
    overwriteRecord identity payload target duplicates = do
      rawTarget <- rawPath (entryPath target)
      dependents <- storeDependents store
      case dependents of
        Left e -> pure (Left e)
        Right ds
          | not (null (dependencyConflicts [ReplaceEntry (entryKey target)] ds)) ->
              pure (Left (RecordDependency rawTarget))
          | otherwise -> do
              result <-
                withStage
                  (storeSecretsDir paths0)
                  (encryptInto identity payload)
                  ( \stage -> do
                      r <- try (publishReplace stage (entryPath target))
                      syncDirectory (storeSecretsDir paths0)
                      pure (either (Left . WriteFailed . ioe_description) Right r)
                  )
              case result of
                Left e -> pure (Left e)
                Right () -> Right . SaveResult <$> retireDuplicates duplicates
    -- Post-commit: retire later duplicates one at a time, never removing an
    -- entry another protected entry depends on.
    retireDuplicates duplicates = do
      outcomes <- forM duplicates $ \d -> do
        dependents <- storeDependents store
        case dependents of
          Left _ -> pure False
          Right ds
            | not (null (dependencyConflicts [RemoveEntry (entryKey d)] ds)) -> pure False
            | otherwise -> do
                r <- try (removeEntry (entryPath d)) :: IO (Either IOException ())
                pure (isRight r)
      syncDirectory (storeSecretsDir paths0)
      pure (length (filter not outcomes))
    encryptInto identity payload _ st = do
      r <- encryptToHandle (storeAge store) (identityRecipient identity) payload (stageHandle st)
      pure (either (Left . ageFailure) Right r)

toEntries :: [Scanned] -> IO [Entry]
toEntries records = forM records $ \s -> do
  key <- entryKeyFor (scannedPath s)
  pure (Entry (scannedPath s) key (maybe Unreadable Readable (scannedName s)))

-- * Rename and delete

data RenameResult = Renamed | WasAlreadyNamed

-- | Rename the selected record under the lock. The selection must still be
-- the offered record, the new name must be free, and no other entry may
-- depend on the selected entry.
renameRecord :: Store -> SelectedRecord -> SecretName -> IO (Either Failure RenameResult)
renameRecord store sel newName
  | sameName newName (selectedName sel) = pure (Right WasAlreadyNamed)
  | otherwise = withMutationLock store False $ \_ -> do
      ident <- loadIdentityForMutation store
      case ident of
        Left e -> pure (Left e)
        Right identity -> do
          listed <- listCiphertexts (storePaths store)
          case listed of
            Left e -> pure (Left e)
            Right paths -> do
              scanned <- scanRecords store identity (const (pure ())) paths
              case scanned of
                Left e -> pure (Left e)
                Right records -> do
                  entries <- toEntries records
                  case planRename (selectedName sel) newName entries of
                    AlreadyNamed -> pure (Right WasAlreadyNamed)
                    NameTaken -> pure (Left (SecretAlreadyExists (secretNameBytes newName)))
                    RenameTo _ -> do
                      payload <- readSelected store identity True sel
                      case payload of
                        Left e -> pure (Left e)
                        Right p -> replaceSelected identity (encodePayload (storedFromSecret newName) (payloadSecret p))
  where
    replaceSelected identity bytes = do
      rawSel <- rawPath (selectedPath sel)
      key <- entryKeyFor (selectedPath sel)
      dependents <- storeDependents store
      case dependents of
        Left e -> pure (Left e)
        Right ds
          | not (null (dependencyConflicts [ReplaceEntry key] ds)) -> pure (Left (RecordDependency rawSel))
          | otherwise -> do
              let dir = storeSecretsDir (storePaths store)
              r <-
                withStage
                  dir
                  ( \_ st -> do
                      e <- encryptToHandle (storeAge store) (identityRecipient identity) bytes (stageHandle st)
                      pure (either (Left . ageFailure) Right e)
                  )
                  ( \stage -> do
                      p <- try (publishReplace stage (selectedPath sel))
                      syncDirectory dir
                      pure (either (Left . WriteFailed . ioe_description) Right p)
                  )
              pure (Renamed <$ r)

-- | Delete the selected record under the lock, if it is still the offered
-- record and no other entry depends on it.
deleteRecord :: Store -> SelectedRecord -> IO (Either Failure ())
deleteRecord store sel = withMutationLock store False $ \_ -> do
  ident <- loadIdentityForMutation store
  case ident of
    Left e -> pure (Left e)
    Right identity -> do
      checked <- readSelected store identity True sel
      case checked of
        Left e -> pure (Left e)
        Right _ -> do
          let nameBytes = storedNameBytes (selectedName sel)
          rawSel <- rawPath (selectedPath sel)
          key <- entryKeyFor (selectedPath sel)
          dependents <- storeDependents store
          case dependents of
            Left e -> pure (Left e)
            Right ds
              | not (null (dependencyConflicts [RemoveEntry key] ds)) -> pure (Left (RecordDependency rawSel))
              | otherwise -> do
                  r <- try (removeEntry (selectedPath sel))
                  syncDirectory (storeSecretsDir (storePaths store))
                  pure (either (Left . DeleteFailed nameBytes . ioe_description) Right r)
