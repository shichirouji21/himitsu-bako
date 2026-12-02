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
import Data.Either (isRight)
import Data.List (isSuffixOf, sortOn)
import GHC.IO.Exception (IOException (..))
import HimitsuBako.Age
import HimitsuBako.Identity
import HimitsuBako.Location (EntrySpelling (..), StorePaths (..), entrySpelling, nativeOps)
import HimitsuBako.Messages
import HimitsuBako.Name
import HimitsuBako.Ordered (Step (..), forOrdered)
import Data.IORef (modifyIORef', newIORef, readIORef, writeIORef)
import HimitsuBako.Payload
import HimitsuBako.Plan
import HimitsuBako.Platform
import System.Directory (canonicalizePath, getSymbolicLinkTarget, listDirectory)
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

-- | How many age processes a scan keeps in flight. Results are still
-- consumed in discovery order (see "HimitsuBako.Ordered").
scanWidth :: Int
scanWidth = 4

decryptAt :: Store -> Identity -> FilePath -> IO (FilePath, Either AgeError RecordRead)
decryptAt store identity path = (path,) <$> decryptRecord (storeAge store) identity path

-- | Decrypt every record for its name. Unreadable records are reported
-- through the callback in discovery order; an infrastructure failure stops
-- the scan.
scanRecords :: Store -> Identity -> (FilePath -> IO ()) -> [FilePath] -> IO (Either Failure [Scanned])
scanRecords store identity onUnreadable paths = do
  found <- newIORef []
  failure <- newIORef Nothing
  let unreadable path = do
        onUnreadable path
        modifyIORef' found (Scanned path Nothing B.empty :)
        pure Continue
      consume (path, r) = case r of
        Left e -> writeIORef failure (Just (ageFailure e)) >> pure Stop
        Right RecordChanged -> writeIORef failure (Just StoreChanged) >> pure Stop
        Right RecordSkipped -> unreadable path
        Right (RecordPlaintext plaintext ciphertext) -> case decodePayload plaintext of
          Nothing -> unreadable path
          Just payload -> do
            modifyIORef' found (Scanned path (Just (payloadName payload)) ciphertext :)
            pure Continue
  forOrdered scanWidth (decryptAt store identity) paths consume
  failed <- readIORef failure
  case failed of
    Just e -> pure (Left e)
    Nothing -> Right . reverse <$> readIORef found

ageFailure :: AgeError -> Failure
ageFailure = \case
  AgeToolsMissing -> AgeMissing
  AgeRunFailed why -> AgeFailure why
  IdentityRejected -> AgeFailure "age rejected the identity"

-- | Exact lookup: the first matching record in discovery order, skipping
-- unreadable records quietly. An infrastructure failure before the first
-- match stops the lookup; results after the match are never consulted.
findFirstMatch :: Store -> Identity -> SecretName -> [FilePath] -> IO (Either Failure (Maybe Payload))
findFirstMatch store identity name paths = do
  outcome <- newIORef (Right Nothing)
  let consume (_, r) = case r of
        Left e -> writeIORef outcome (Left (ageFailure e)) >> pure Stop
        Right RecordChanged -> writeIORef outcome (Left StoreChanged) >> pure Stop
        Right RecordSkipped -> pure Continue
        Right (RecordPlaintext plaintext _) -> case decodePayload plaintext of
          Just payload | sameName name (payloadName payload) -> writeIORef outcome (Right (Just payload)) >> pure Stop
          _ -> pure Continue
  forOrdered scanWidth (decryptAt store identity) paths consume
  readIORef outcome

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
    Right RecordChanged -> Left (SecretChanged nameBytes)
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
ensureManagedDir allowCreate spelled = do
  raw <- rawPath spelled
  path <- managedEntryPath spelled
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

-- | The path of the directory entry itself, whatever the spelling: a
-- trailing separator or "/." would make the system follow a symbolic link
-- at the entry (so "link/" is the link's target, not the link). Those are
-- removed; a path ending in ".." (or "." alone) is resolved completely,
-- since it does not name an entry of its own.
managedEntryPath :: FilePath -> IO FilePath
managedEntryPath p0 = case entrySpelling nativeOps p0 of
  ResolveFully p -> canonicalizePath p
  EntryItself p -> pure p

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
              act dirState `finally` releaseDirectoryLock lock

stagePrefix, stageSuffix :: String
stagePrefix = ".himitsu-bako-"
stageSuffix = ".stage"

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
-- publication step. Only the file this process created is ever removed:
-- on failure, cancellation, or when publication did not consume it.
-- Stages left by an uncatchable termination are not discovered as records
-- and are never deleted by name.
withStage ::
  FilePath ->
  (StageFile -> IO (Either Failure ())) ->
  (StageFile -> IO (Either Failure ())) ->
  (StageFile -> IO (Either Failure a)) ->
  IO (Either Failure a)
withStage dir write verify publish = do
  name <- newStageName
  let path = dir </> name
  bracketOnError (createStageFile path) (\st -> safely (hClose (stageHandle st)) >> removeOwnStage st) $ \st -> do
    privacy <- effectivePrivacy path
    written <- case privacy of
      Private -> write st
      NotPrivate why -> pure (Left (WriteFailed ("the new file is not private: " ++ why)))
      PrivacyUnverifiable why -> pure (Left (WriteFailed ("the new file's privacy could not be verified: " ++ why)))
    synced <- case written of
      Left e -> pure (Left e)
      Right () -> either (Left . WriteFailed . ioe_description) Right <$> try (syncStage st)
    hClose (stageHandle st)
    ready <- either (pure . Left) (const (verify st)) synced
    case ready of
      Left e -> removeOwnStage st >> pure (Left e)
      Right () -> do
        result <- publish st
        -- After a rename the name is gone; after a link, or when nothing was
        -- published, our own stage name is retired here.
        removeOwnStage st
        pure result

safely :: IO () -> IO ()
safely act = do
  _ <- try act :: IO (Either IOException ())
  pure ()

-- * Dependencies

-- | The key of the directory entry a path names: its parent directory's
-- identity and, when the entry exists, its spelling as listed on disk.
-- Every observation must succeed: a failed inspection of the parent, the
-- entry or the listing, or a spelling that the listing does not identify
-- with evidence, is a failure (the change is refused), never an absence.
entryKeyFor :: FilePath -> IO (Either Failure EntryKey)
entryKeyFor path = do
  let dir = takeDirectory path
      name = takeFileName path
  parentObs <- parentIdentity dir
  kindObs <- entryKind path
  case (parentObs, kindObs) of
    (Right parent, Right kind) -> do
      let key spelled exists = EntryKey (maybe (ParentText dir) (uncurry ParentId) parent) spelled exists
      if kind == KindMissing
        then pure (Right (key name False))
        else do
          listed <- try (listDirectory dir) :: IO (Either IOException [FilePath])
          case listed of
            Left _ -> unresolved
            Right names
              | name `elem` names -> pure (Right (key name True))
              | otherwise -> do
                  requested <- entryIdentity path
                  observed <- forM names $ \n -> (n,) . either (const Nothing) id <$> entryIdentity (dir </> n)
                  case resolveSpelling name names (either (const Nothing) id requested) observed of
                    Just spelled -> pure (Right (key spelled True))
                    Nothing -> unresolved
    _ -> unresolved
  where
    unresolved = Left . EntryUnresolved <$> rawPath path

-- | Every entry traversed while resolving a path through symbolic links,
-- starting with the entry itself. The chain is complete or the scan fails:
-- an entry that cannot be identified, a link whose target cannot be read
-- and a chain longer than the limit are failures, not the end of a chain.
chainOf :: FilePath -> IO (Either Failure [EntryKey])
chainOf = go (40 :: Int)
  where
    go n path = do
      resolved <- entryKeyFor path
      case resolved of
        Left e -> pure (Left e)
        Right key -> do
          kind <- entryKind path
          case kind of
            Left _ -> Left . EntryUnresolved <$> rawPath path
            Right KindSymlink
              | n <= 0 -> Left . EntryUnresolved <$> rawPath path
              | otherwise -> do
                  target <- try (getSymbolicLinkTarget path) :: IO (Either IOException FilePath)
                  case target of
                    Right t -> fmap (key :) <$> go (n - 1) (if isAbsolute t then t else takeDirectory path </> t)
                    Left _ -> Left . EntryUnresolved <$> rawPath path
            Right _ -> pure (Right [key])

dependentsOf :: [FilePath] -> IO (Either Failure [Dependent])
dependentsOf paths = fmap sequence . forM paths $ \p -> do
  chain <- chainOf p
  pure (fmap (\c -> Dependent (head' c) c) chain)
  where
    head' (k : _) = k
    head' [] = EntryKey (ParentText "") "" False

-- | Protected entries: the identity and every discovered ciphertext entry.
storeDependents :: Store -> IO (Either Failure [Dependent])
storeDependents store = do
  listed <- listCiphertexts (storePaths store)
  case listed of
    Left NoSecretsYet -> dependentsOf [storeIdentityFile (storePaths store)]
    Left e -> pure (Left e)
    Right paths -> dependentsOf (storeIdentityFile (storePaths store) : paths)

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
  raw <- rawPath path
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
          resolved <- entryKeyFor path
          dependents <- storeDependents store
          -- A failed dependency scan, or an entry that cannot be
          -- identified, is not permission to publish.
          let refusal = case (resolved, dependents) of
                (Left e, _) -> Just e
                (_, Left e) -> Just e
                (Right key, Right ds)
                  | not (null (dependencyConflicts [CreateEntry key] ds)) -> Just (RecordDependency raw)
                  | otherwise -> Nothing
          published <- case refusal of
            Just e -> pure (Left e)
            Nothing ->
                withStage
                  dir
                  (\st -> Right <$> B.hPut (stageHandle st) (candidateBytes candidate <> "\n"))
                  noVerification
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
      resolved <- entryKeyFor path
      dependents <- storeDependents store
      case (,) <$> resolved <*> dependents of
        Left e -> pure (Left e)
        Right (key, ds)
          | not (null (dependencyConflicts [ReplaceEntry key] ds)) -> pure (Left (RecipientDependency raw))
          | otherwise -> do
              let dir = takeDirectory path
              withStage
                dir
                (\st -> Right <$> B.hPut (stageHandle st) expected)
                noVerification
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
                  resolvedEntries <- toEntries records
                  case resolvedEntries of
                   Left e -> pure (Left e)
                   Right entries -> do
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
              (verifyStage store identity payload)
              (publishNew ds (100 :: Int))
          pure (SaveResult 0 <$ result)
    publishNew ds attempts stage
      | attempts <= 0 = pure (Left (WriteFailed "could not allocate unique secret file"))
      | otherwise = do
          token <- randomToken
          let final = storeSecretsDir paths0 </> ("secret." ++ token ++ ".age")
          resolved <- entryKeyFor final
          case resolved of
           Left e -> pure (Left e)
           Right key ->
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
                  (verifyStage store identity payload)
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
    encryptInto = encryptStage store

encryptStage :: Store -> Identity -> ByteString -> StageFile -> IO (Either Failure ())
encryptStage store identity payload st = do
  encrypted <- encryptToHandle (storeAge store) (identityRecipient identity) payload (stageHandle st)
  pure (either (Left . ageFailure) Right encrypted)

-- | Before anything is published, prove the closed stage is a complete
-- record of exactly this payload for the authoritative identity: decrypt it
-- again and compare.
verifyStage :: Store -> Identity -> ByteString -> StageFile -> IO (Either Failure ())
verifyStage store identity payload st = do
  check <- decryptRecord (storeAge store) identity (stagePath st)
  pure $ case check of
    Right (RecordPlaintext plaintext _) | plaintext == payload -> Right ()
    _ -> Left (WriteFailed "the encrypted file could not be verified; nothing was saved")

noVerification :: StageFile -> IO (Either Failure ())
noVerification _ = pure (Right ())

toEntries :: [Scanned] -> IO (Either Failure [Entry])
toEntries records = fmap sequence . forM records $ \s -> do
  resolved <- entryKeyFor (scannedPath s)
  pure (fmap (\key -> Entry (scannedPath s) key (maybe Unreadable Readable (scannedName s))) resolved)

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
                  resolvedEntries <- toEntries records
                  case resolvedEntries of
                   Left e -> pure (Left e)
                   Right entries -> case planRename (selectedName sel) newName entries of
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
      resolved <- entryKeyFor (selectedPath sel)
      dependents <- storeDependents store
      case (,) <$> resolved <*> dependents of
        Left e -> pure (Left e)
        Right (key, ds)
          | not (null (dependencyConflicts [ReplaceEntry key] ds)) -> pure (Left (RecordDependency rawSel))
          | otherwise -> do
              let dir = storeSecretsDir (storePaths store)
              r <-
                withStage
                  dir
                  (encryptStage store identity bytes)
                  (verifyStage store identity bytes)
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
          resolved <- entryKeyFor (selectedPath sel)
          dependents <- storeDependents store
          case (,) <$> resolved <*> dependents of
            Left e -> pure (Left e)
            Right (key, ds)
              | not (null (dependencyConflicts [RemoveEntry key] ds)) -> pure (Left (RecordDependency rawSel))
              | otherwise -> do
                  r <- try (removeEntry (selectedPath sel))
                  syncDirectory (storeSecretsDir (storePaths store))
                  pure (either (Left . DeleteFailed nameBytes . ioe_description) Right r)
