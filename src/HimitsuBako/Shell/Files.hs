-- mkdirAll in this module is derived from src/os/path.go (MkdirAll) of Go's
-- standard library 1.23.12, which carries this notice:
--
-- Copyright (c) 2009 The Go Authors. All rights reserved.
--
-- Redistribution and use in source and binary forms, with or without
-- modification, are permitted provided that the following conditions are
-- met:
--
--    * Redistributions of source code must retain the above copyright
-- notice, this list of conditions and the following disclaimer.
--    * Redistributions in binary form must reproduce the above
-- copyright notice, this list of conditions and the following disclaimer
-- in the documentation and/or other materials provided with the
-- distribution.
--    * Neither the name of Google Inc. nor the names of its
-- contributors may be used to endorse or promote products derived from
-- this software without specific prior written permission.
--
-- THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
-- "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
-- LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
-- A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
-- OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
-- SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
-- LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
-- DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
-- THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
-- (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
-- OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

-- | R1: the only module that creates, writes, renames or removes a file or a
-- directory, or changes a mode: C7's directory step, W1, W2, W3, delete, the
-- removals of C8 and D16, and on macOS the protected identity, its backup and
-- the end of the plaintext one. Every descriptor it opens is close-on-exec.
-- Paths are raw bytes (INV-06).
module HimitsuBako.Shell.Files
  ( ensureStoreDirs
  , statSecretsDir
  , listRecords
  , recordsOf
  , readWhole
  , identityPresence
  , writeRecipient
  , RecipientRule (..)
  , Guard
  , publishIdentity
  , Published (..)
    -- * The protected identity (macOS)
  , observeStore
  , lookAt
  , Flush
  , Keep
  , readProtected
  , publishProtected
  , flushPath
  , PlainFile (..)
  , PlainFault (..)
  , examinePlain
  , retirePlain
  , Retired (..)
  , BackupPlace (..)
  , backupPlace
  , writeBackup
  , flushBackup
  , openTerminal
    -- * Records
  , newRecordPath
  , commitCiphertext
  , removeFile
  , removeTemp
  , Header (..)
  , recordHeader
  , osError
  ) where

import Control.Exception (IOException, bracket, finally, onException, try)
import Control.Monad (unless)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (append, drop, empty, isSuffixOf, length, map, null, pack, take, takeWhileEnd, unpack)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.IORef (modifyIORef', newIORef, readIORef)
import Data.List (sort)
import Foreign.C.Error (Errno (..), eACCES, eINVAL, eLOOP, eNOENT, eNOTSUP, eNOTTY, ePERM, errnoToIOError)
import GHC.IO.Exception (IOException (ioe_errno))
import System.IO.Error (isAlreadyExistsError, isDoesNotExistError, isEOFError)
import System.Posix.Directory.ByteString (closeDirStream, createDirectory, openDirStream, readDirStream)
import System.Posix.Files.ByteString
  ( createLink
  , fileID
  , deviceID
  , getFileStatus
  , getSymbolicLinkStatus
  , isDirectory
  , isRegularFile
  , isSymbolicLink
  , linkCount
  , readSymbolicLink
  , removeLink
  , rename
  , setFdMode
  , setFileMode
  )
import System.Posix.IO.ByteString
  ( OpenFileFlags (cloexec, creat, exclusive, nofollow, nonBlock, trunc)
  , OpenMode (ReadOnly, WriteOnly)
  , closeFd
  , defaultFileFlags
  , fdRead
  , fdWrite
  , openFd
  )
import System.Posix.Types (DeviceID, Fd, FileID)
import System.Posix.Unistd (fileSynchronise)

import HimitsuBako.Core.Error (OsError (..), OsErrorKind (..), a5Unreadable, ioCause)
import HimitsuBako.Core.Identity (IdentityProblem, KeyLine, Presence (..), furtherLine, keyLineBytes, readIdentity)
import HimitsuBako.Core.Location (StoreLayout (..), cleanPath, joinPath)
import HimitsuBako.Core.ProtectedFile (protectedLimit)
import HimitsuBako.Core.Records (isRecordName, newRecordName)
import HimitsuBako.Core.StoreState (Listing (..), Look (..), StoreState, storeState)

-- ---------------------------------------------------------------- errors

-- | An IOException as Go renders an OS error: "op path: description", the
-- description being the system's text with a lower-case first letter.
osError :: ByteString -> ByteString -> IOException -> OsError
osError op path e = OsError op path (describe e) (kind e)

describe :: IOException -> ByteString
describe e = ioCause (show e)

-- | From the error number; A5 tells the file's problems from the system's.
kind :: IOException -> OsErrorKind
kind e = case Errno <$> ioe_errno e of
  Just n
    | n == eNOENT -> NotFound
    | n == eACCES || n == ePERM -> Denied
    | n == eLOOP -> LinkLoop
  _ -> OtherOs

try' :: IO a -> IO (Either IOException a)
try' = try

flags :: OpenFileFlags
flags = defaultFileFlags {cloexec = True}

-- ---------------------------------------------------------------- C7 directories

-- | Go's os.MkdirAll(secrets, 0700), then the store and secrets/ set to 0700
-- whatever the umask (errors of the mode change ignored, as the baseline).
ensureStoreDirs :: StoreLayout -> IO (Either OsError ())
ensureStoreDirs st = do
  r <- mkdirAll (secretsDir st)
  case r of
    Left e -> pure (Left e)
    Right () -> do
      _ <- try' (setFileMode (storeDir st) 0o700)
      _ <- try' (setFileMode (secretsDir st) 0o700)
      pure (Right ())

mkdirAll :: ByteString -> IO (Either OsError ())
mkdirAll path = do
  st <- try' (getFileStatus path)
  case st of
    Right s
      | isDirectory s -> pure (Right ())
      | otherwise -> pure (Left (OsError (BC.pack "mkdir") path (BC.pack "not a directory") OtherOs))
    Left _ -> do
      let parent = dirOf path
      up <- if parent /= path && not (B.null parent) then mkdirAll parent else pure (Right ())
      case up of
        Left e -> pure (Left e)
        Right () -> do
          made <- try' (createDirectory path 0o700)
          case made of
            Right () -> pure (Right ())
            Left err -> do
              again <- try' (getSymbolicLinkStatus path)
              case again of
                Right s | isDirectory s -> pure (Right ())
                _ -> pure (Left (osError (BC.pack "mkdir") path err))
  where
    dirOf p =
      let trimmed = stripTrailing p
          i = lastSlash trimmed
       in if i < 0 then B.empty else if i == 0 then BC.pack "/" else B.pack (take i (B.unpack trimmed))
    stripTrailing p = if B.length p > 1 && BC.pack "/" `B.isSuffixOf` p then stripTrailing (B.pack (init (B.unpack p))) else p
    lastSlash p = case [i | (i, w) <- zip [0 ..] (B.unpack p), w == 47] of
      [] -> -1
      is -> last is

-- ---------------------------------------------------------------- reading

-- | os.Stat of secrets/ (follows links).
statSecretsDir :: ByteString -> IO (Either OsError ())
statSecretsDir p = either (Left . osError (BC.pack "stat") p) (const (Right ())) <$> try' (getFileStatus p)

-- | Every entry of secrets/ ending in ".age", in bytewise path order. A
-- directory that cannot be listed gives none (C8: the baseline's listing
-- error is not reported either).
listRecords :: ByteString -> IO [ByteString]
listRecords dir = either (const []) id <$> recordsIn dir

-- | The same where a listing that fails must not look like an empty one. A
-- directory that is not there has no records.
recordsOf :: ByteString -> IO (Either OsError [ByteString])
recordsOf dir = do
  r <- recordsIn dir
  pure $ case r of
    Right paths -> Right paths
    Left e
      | isDoesNotExistError e -> Right []
      | otherwise -> Left (osError (BC.pack "open") dir e)

recordsIn :: ByteString -> IO (Either IOException [ByteString])
recordsIn dir = do
  r <- try' (bracket (openDirStream dir) closeDirStream readAll)
  pure (fmap (\names -> sort [joinPath dir n | n <- names, n /= BC.pack ".", n /= BC.pack "..", isRecordName n]) r)
  where
    readAll ds = do
      acc <- newIORef []
      let loop = do
            n <- readDirStream ds
            unless (B.null n) $ modifyIORef' acc (n :) >> loop
      loop
      readIORef acc

-- | A whole file, as Go's os.ReadFile reports its errors ("open"/"read").
readWhole :: ByteString -> IO (Either OsError ByteString)
readWhole path = do
  o <- try' (openFd path ReadOnly flags)
  case o of
    Left e -> pure (Left (osError (BC.pack "open") path e))
    Right fd -> (readAllFd path fd) `finally` closeFd fd

readAllFd :: ByteString -> Fd -> IO (Either OsError ByteString)
readAllFd path fd = go []
  where
    go acc = do
      r <- readChunk fd 65536
      case r of
        Left e -> pure (Left (osError (BC.pack "read") path e))
        Right chunk
          | B.null chunk -> pure (Right (mconcat (reverse acc)))
          | otherwise -> go (chunk : acc)

-- | fdRead, with end of file as an empty chunk (unix throws there).
readChunk :: Fd -> Int -> IO (Either IOException ByteString)
readChunk fd n = do
  r <- try' (fdRead fd (fromIntegral n))
  pure $ case r of
    Left e | isEOFError e -> Right B.empty
    other -> other

-- | Whether identity.txt can be found; a link that cannot be followed is
-- not found (D4) and is told apart for D6.
identityPresence :: ByteString -> IO Presence
identityPresence p = do
  followed <- try' (getFileStatus p)
  case followed of
    Right _ -> pure IdPresent
    Left e
      | isDoesNotExistError e -> do
          l <- try' (getSymbolicLinkStatus p)
          pure $ case l of
            Right s | isSymbolicLink s -> IdDangling
            _ -> IdAbsent
      | otherwise -> pure IdPresent  -- other errors surface when it is read

-- | A5's look at a record before age sees it: a regular file after following
-- links, opened without blocking (a FIFO never blocks), beginning with the
-- binary age header. An error is the file's problem only on A5's allow-list
-- (a5Unreadable); any other is a failure of this system.
data Header = HeaderOk | HeaderUnreadable OsError | HeaderFailure OsError

recordHeader :: ByteString -> IO Header
recordHeader path = do
  s <- try' (getFileStatus path)
  case s of
    Left e -> pure (classify (osError (BC.pack "open") path e))
    Right st
      | not (isRegularFile st) -> pure (HeaderUnreadable (OsError (BC.pack "open") path (BC.pack "not a regular file") NotRegular))
      | otherwise -> do
          o <- try' (openFd path ReadOnly flags {nonBlock = True})
          case o of
            Left e -> pure (classify (osError (BC.pack "open") path e))
            Right fd -> (`finally` closeFd fd) $ do
              h <- readChunk fd (B.length header)
              pure $ case h of
                Left e -> classify (osError (BC.pack "read") path e)
                Right bytes
                  | bytes == header -> HeaderOk
                  | otherwise -> HeaderUnreadable (OsError (BC.pack "read") path (BC.pack "no age header") NotRegular)
  where
    header = BC.pack "age-encryption.org/v1\n"
    classify e = if a5Unreadable (osKind e) then HeaderUnreadable e else HeaderFailure e

-- ---------------------------------------------------------------- W3

-- | Which identity file recipient.txt must not be.
data RecipientRule
  = PlainOnly  -- ^ W3: identity.txt, which is there
  | PlainOrProtected  -- ^ the same, and a link to an identity.enclave that is not there yet
  | ProtectedOnly  -- ^ identity.enclave, which is there; and no link to nothing, which could lead to a removed identity.txt

-- | recipient.txt written in place as the baseline writes it, after refusing
-- when it is the same file as an identity file (W3), or a link through which
-- one would be made. Left: the AppError text part.
writeRecipient :: RecipientRule -> StoreLayout -> ByteString -> IO (Either (Either ByteString ByteString) ())
writeRecipient rule st recipient = do
  same <- comparison
  case same of
    Same -> pure (Left (Left (recipientFile st)))
    Unknown e -> pure (Left (Right (render e)))
    _ -> do
      o <- try' (openFd (recipientFile st) WriteOnly flags {creat = Just 0o600, trunc = True})
      case o of
        Left e -> pure (Left (Right (render (osError (BC.pack "open") (recipientFile st) e))))
        Right fd -> do
          w <- writeAll fd (recipient <> BC.pack "\n") `finally` closeFd fd
          case w of
            Left e -> pure (Left (Right (render (osError (BC.pack "write") (recipientFile st) e))))
            Right () -> do
              _ <- try' (setFileMode (recipientFile st) 0o600)
              pure (Right ())
  where
    render e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e
    comparison = case rule of
      PlainOnly -> sameFile (recipientFile st) (identityFile st)
      PlainOrProtected -> do
        same <- sameFile (recipientFile st) (identityFile st)
        target <- try' (readSymbolicLink (recipientFile st))
        pure $ case (same, target) of
          (RecipientAbsent, Right t) | lastPart t == lastPart (protectedFile st) -> Same
          _ -> same
      ProtectedOnly -> do
        same <- sameFile (recipientFile st) (protectedFile st)
        link <- try' (getSymbolicLinkStatus (recipientFile st))
        plain <- sameFile (recipientFile st) (identityFile st)
        pure $ case (same, link, plain) of
          (RecipientAbsent, Right _, _) -> Same
          (NotSame, _, Same) -> Same
          _ -> same
    lastPart = B.takeWhileEnd (/= 47)

-- | W3's comparison. Only "recipient.txt does not exist" skips it; any other
-- failure to compare refuses the save (W3).
data Sameness = Same | NotSame | RecipientAbsent | Unknown OsError

sameFile :: ByteString -> ByteString -> IO Sameness
sameFile rp ip = do
  sr <- try' (getFileStatus rp)
  case sr of
    Left e
      | isDoesNotExistError e -> pure RecipientAbsent
      | otherwise -> pure (Unknown (osError (BC.pack "stat") rp e))
    Right x -> do
      si <- try' (getFileStatus ip)
      pure $ case si of
        Left e -> Unknown (osError (BC.pack "stat") ip e)
        Right y
          | deviceID x == deviceID y && fileID x == fileID y -> Same
          | otherwise -> NotSame

writeAll :: Fd -> ByteString -> IO (Either IOException ())
writeAll fd bytes
  | B.null bytes = pure (Right ())
  | otherwise = do
      r <- try' (fdWrite fd bytes)
      case r of
        Left e -> pure (Left e)
        Right n -> writeAll fd (B.drop (fromIntegral n) bytes)

-- ---------------------------------------------------------------- W2

data Published = PublishedOurs | FoundTheirs
  deriving (Eq, Show)

-- | The lifecycle's guard: create a temporary file only while the command is
-- running, registered from the moment it exists; and its release.
type Guard = (ByteString -> IO (Either IOException Fd) -> IO (Either IOException Fd), ByteString -> IO ())

-- | W2: the key line and LF, mode 0600, in a uniquely named temporary file of
-- the store directory created exclusively and never reopened, synchronised,
-- then published as identity.txt by a hard link, which never replaces an
-- existing file. The temporary file is removed on every path. Left: the cause
-- after "failed to write age identity: ".
publishIdentity :: Guard -> StoreLayout -> KeyLine -> IO (Either ByteString Published)
publishIdentity (guard, release) st key = do
  t <- randomToken 16
  case t of
    Left why -> pure (Left why)
    Right token -> do
      let tmp = joinPath (cleanPath (storeDir st)) (BC.pack ".hb-identity-" <> token)
      made <- guard tmp (try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
      case made of
        Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
        Right fd ->
          ( do
              w <- fill tmp fd (keyLineBytes key <> BC.pack "\n") `finally` closeFd fd
              case w of
                Left e -> pure (Left (renderOs e))
                Right () -> do
                  l <- try' (createLink tmp (identityFile st))
                  pure $ case l of
                    Right () -> Right PublishedOurs
                    Left e
                      | isAlreadyExistsError e -> Right FoundTheirs
                      | otherwise -> Left (renderOs (osError (BC.pack "link") (identityFile st) e))
          )
            `finally` (removeTemp tmp >> release tmp)

renderOs :: OsError -> ByteString
renderOs e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e

-- | Write, set the mode and synchronise a new temporary file, each failure
-- named as Go names it ("write", "chmod", "sync").
fill :: ByteString -> Fd -> ByteString -> IO (Either OsError ())
fill path fd bytes = do
  w <- writeAll fd bytes
  case w of
    Left e -> pure (Left (osError (BC.pack "write") path e))
    Right () -> do
      m <- try' (setFdMode fd 0o600)
      case m of
        Left e -> pure (Left (osError (BC.pack "chmod") path e))
        Right () -> either (Left . osError (BC.pack "sync") path) Right <$> try' (fileSynchronise fd)

-- ---------------------------------------------------------------- the protected identity (macOS)

-- | Everything that the state of a store rests on, looked at in the order that
-- 'storeState' asks for.
observeStore :: StoreLayout -> IO StoreState
observeStore st = do
  first <- both
  later <-
    if first == (Missing, Missing)
      then do
        listing <- recordsOf (secretsDir st)
        second <- both
        pure (Just (seen listing, second))
      else pure Nothing
  pure (storeState first later)
  where
    both = (,) <$> lookAt (identityFile st) <*> lookAt (protectedFile st)
    seen r = case r of
      Right [] -> NoRecords
      Right _ -> Records
      Left e -> NoListing e

lookAt :: ByteString -> IO Look
lookAt p = do
  r <- try' (getSymbolicLinkStatus p)
  pure $ case r of
    Right _ -> There
    Left e
      | isDoesNotExistError e -> Missing
      | otherwise -> NoLook (osError (BC.pack "lstat") p e)

-- | The flush of a descriptor to stable storage. Left: the error number.
type Flush = Fd -> IO (Either Int ())

-- | The lifecycle's step that succeeds together with the files it keeps.
type Keep = IO (Either IOException ()) -> IO (Either IOException ())

flushed :: Flush -> ByteString -> Fd -> IO (Either OsError ())
flushed flush path fd = either (Left . number) Right <$> flush fd
  where
    number n = osError (BC.pack "sync") path (errnoToIOError "sync" (Errno (fromIntegral n)) Nothing Nothing)

-- | The whole of identity.enclave: a regular file of bounded size, opened
-- without waiting for anybody.
readProtected :: ByteString -> IO (Either OsError ByteString)
readProtected path = do
  s <- try' (getFileStatus path)
  case s of
    Left e -> pure (Left (osError (BC.pack "open") path e))
    Right x
      | not (isRegularFile x) -> pure (Left (OsError (BC.pack "open") path (BC.pack "not a regular file") NotRegular))
      | otherwise -> do
          o <- try' (openFd path ReadOnly flags {nonBlock = True})
          case o of
            Left e -> pure (Left (osError (BC.pack "open") path e))
            Right fd -> go fd [] 0 `finally` closeFd fd
  where
    go fd acc n
      -- One byte more than any such file has: whoever reads it refuses it.
      | n > protectedLimit = pure (Right (mconcat (reverse acc)))
      | otherwise = do
          r <- readChunk fd (protectedLimit + 1)
          case r of
            Left e -> pure (Left (osError (BC.pack "read") path e))
            Right c
              | B.null c -> pure (Right (mconcat (reverse acc)))
              | otherwise -> go fd (c : acc) (n + B.length c)

-- | As W2: written completely to a temporary file of the store directory,
-- flushed, then given the name identity.enclave by a hard link, which never
-- replaces a file. `ready` looks at the store directly before. The temporary
-- file is removed on every path.
publishProtected :: Flush -> Guard -> Keep -> IO Bool -> StoreLayout -> ByteString -> IO (Either ByteString Published)
publishProtected flush (guard, release) keep ready st bytes = do
  t <- randomToken 16
  case t of
    Left why -> pure (Left why)
    Right token -> do
      let tmp = joinPath (cleanPath (storeDir st)) (BC.pack ".hb-identity-" <> token)
      made <- guard tmp (try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
      case made of
        Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
        Right fd ->
          ( do
              w <- (fill tmp fd bytes >>= either (pure . Left) (const (flushed flush tmp fd))) `finally` closeFd fd
              ok <- either (const (pure True)) (const ready) w
              case w of
                Left e -> pure (Left (renderOs e))
                Right () | not ok -> pure (Right FoundTheirs)
                Right () -> do
                  l <- keep (try' (createLink tmp (protectedFile st)))
                  pure $ case l of
                    Right () -> Right PublishedOurs
                    Left e
                      | isAlreadyExistsError e -> Right FoundTheirs
                      | otherwise -> Left (renderOs (osError (BC.pack "link") (protectedFile st) e))
          )
            `finally` (removeTemp tmp >> release tmp)

-- | A file that is there already, or the entries of a directory, on stable
-- storage.
flushPath :: Flush -> ByteString -> IO (Either ByteString ())
flushPath flush dir = do
  o <- try' (openFd dir ReadOnly flags)
  case o of
    Left e -> pure (Left (renderOs (osError (BC.pack "open") dir e)))
    Right fd -> either (Left . renderOs) Right <$> (flushed flush dir fd `finally` closeFd fd)

-- | The plaintext identity as a migration found it. It holds the key.
data PlainFile = PlainFile
  { plainKey :: KeyLine
  , plainBytes :: ByteString
  , plainPlace :: (DeviceID, FileID)
  }

data PlainFault
  = PlainError OsError
  | PlainNoFile  -- ^ a link, or something else that is no regular file
  | PlainNames Int  -- ^ it has further names, which would keep the key
  | PlainIsRecipient
  | PlainFurtherLine
  | PlainNoKey IdentityProblem

-- | identity.txt, when nothing but the key would be lost with it.
examinePlain :: StoreLayout -> IO (Either PlainFault PlainFile)
examinePlain st = do
  s <- try' (getSymbolicLinkStatus path)
  case s of
    Left e -> pure (Left (PlainError (osError (BC.pack "lstat") path e)))
    Right x
      | not (isRegularFile x) -> pure (Left PlainNoFile)
      | otherwise -> do
          same <- sameFile (recipientFile st) path
          content <- readWhole path
          pure $ case (same, content) of
            (Same, _) -> Left PlainIsRecipient
            (Unknown e, _) -> Left (PlainError e)
            (_, Left e) -> Left (PlainError e)
            (_, Right bytes) -> case readIdentity bytes of
              _ | linkCount x /= 1 -> Left (PlainNames (fromIntegral (linkCount x)))
              Left p -> Left (PlainNoKey p)
              Right _ | furtherLine bytes -> Left PlainFurtherLine
              Right k -> Right (PlainFile k bytes (deviceID x, fileID x))
  where
    path = identityFile st

data Retired
  = Retired
  | PlainChanged  -- ^ identity.txt is no longer the file that was imported
  | ProtectedChanged  -- ^ identity.enclave is no longer the file that was opened
  | RetireError OsError

-- | The end of the plaintext identity. It is removed only while it is still the
-- file that was imported, with one name and the same bytes, and while the file
-- that stands at the name identity.enclave, read again directly before, has the
-- bytes that this command has opened and compared.
retirePlain :: StoreLayout -> ByteString -> PlainFile -> IO Retired
retirePlain st opened was = do
  now <- examinePlain st
  gone <- (== Missing) <$> lookAt (identityFile st)
  there <- readProtected (protectedFile st)
  case (now, there) of
    _ | either (const True) (/= opened) there -> pure ProtectedChanged
    -- Another command finished the same migration.
    _ | gone -> pure Retired
    (Right f, _) | plainBytes f == plainBytes was && plainPlace f == plainPlace was ->
      either (RetireError . osError (BC.pack "remove") (identityFile st)) (const Retired) <$> try' (removeLink (identityFile st))
    _ -> pure PlainChanged

data BackupPlace
  = PlaceFree
  | PlaceTaken
  | PlaceInStore  -- ^ by the identity of the directory, whatever its spelling
  | PlaceError OsError

-- | Where a backup may go: a new name, outside the store.
backupPlace :: StoreLayout -> ByteString -> IO BackupPlace
backupPlace st file = do
  d <- try' (getFileStatus dir)
  store <- mapM (try' . getFileStatus) [storeDir st, secretsDir st]
  entry <- lookAt file
  pure $ case d of
    Left e -> PlaceError (osError (BC.pack "open") dir e)
    Right x
      | not (isDirectory x) -> PlaceError (OsError (BC.pack "open") dir (BC.pack "not a directory") OtherOs)
      | or [deviceID x == deviceID y && fileID x == fileID y | Right y <- store] -> PlaceInStore
      | otherwise -> case entry of
          Missing -> PlaceFree
          There -> PlaceTaken
          NoLook e -> PlaceError e
  where
    dir = directoryOf file

directoryOf :: ByteString -> ByteString
directoryOf file = let d = B.take (B.length file - B.length (B.takeWhileEnd (/= 47) file)) file in if B.null d then BC.pack "." else d

-- | A new file, mode 0600 where the file system has modes, complete and
-- flushed. It is registered with the lifecycle from the moment it exists, and
-- stays so: the caller decides when it is to be kept. Nothing is ever replaced,
-- and no hard link is needed. Left: the cause; then there is no file.
writeBackup :: Flush -> Guard -> ByteString -> ByteString -> IO (Either ByteString ())
writeBackup flush (guard, release) file bytes = do
  made <- guard file (try' (openFd file WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
  case made of
    Left e -> pure (Left (renderOs (osError (BC.pack "open") file e)))
    Right fd -> do
      w <- writeAll fd bytes
      _ <- try' (setFdMode fd 0o600)
      r <- (either (pure . Left . osError (BC.pack "write") file) (const (flushed (orFsync flush) file fd)) w) `finally` closeFd fd
      case r of
        Left e -> removeTemp file >> release file >> pure (Left (renderOs e))
        Right () -> pure (Right ())

-- | The backup's entry in its directory. Some file systems flush no directory.
flushBackup :: Flush -> ByteString -> IO (Either ByteString ())
flushBackup flush file = flushPath (\fd -> either unlessUnsupported (pure . Right) =<< orFsync flush fd) (directoryOf file)
  where
    unlessUnsupported n = pure (if unsupported n then Right () else Left n)

-- | A backup can lie on a file system that knows no full flush; there fsync has
-- to do.
orFsync :: Flush -> Flush
orFsync flush fd = do
  r <- flush fd
  case r of
    Left n | unsupported n -> either (Left . number) Right <$> try' (fileSynchronise fd)
    _ -> pure r
  where
    number e = maybe 5 fromIntegral (ioe_errno e)

unsupported :: Int -> Bool
unsupported n = Errno (fromIntegral n) `elem` [eNOTSUP, eINVAL, eNOTTY]

-- | The terminal that the age tools ask on, for its settings only.
openTerminal :: IO (Maybe Fd)
openTerminal = either (const Nothing) Just <$> try' (openFd (BC.pack "/dev/tty") ReadOnly flags)

-- ---------------------------------------------------------------- W1

-- | A new record path, secret.<8 alphanumerics>.age, not yet present. Left:
-- the message as the baseline prints it.
newRecordPath :: ByteString -> IO (Either ByteString ByteString)
newRecordPath dir = go (100 :: Int)
  where
    go 0 = pure (Left (BC.pack "could not allocate unique secret file"))
    go n = do
      t <- randomToken 8
      case t of
        Left why -> pure (Left why)
        Right token -> do
          let p = joinPath dir (newRecordName token)
          s <- try' (getSymbolicLinkStatus p)
          case s of
            Left e
              | isDoesNotExistError e -> pure (Right p)
              | otherwise -> pure (Left (renderOs (osError (BC.pack "lstat") p e)))
            Right _ -> go (n - 1)

-- | W1 with P1: the ciphertext goes to a uniquely named temporary file of
-- secrets/ (not ending in .age), created exclusively with mode 0600 and never
-- reopened for writing, synchronised, verified by `verify` (which may only
-- read it), then renamed over the target in one step. The target is never
-- truncated, removed or opened for writing; the temporary file is removed on
-- every failure path. Left: the cause, as printed.
commitCiphertext :: Guard -> ByteString -> ByteString -> ByteString -> (ByteString -> IO (Either ByteString ())) -> IO (Either ByteString ())
commitCiphertext (guard, release) dir target ciphertext verify = do
  t <- randomToken 16
  case t of
    Left why -> pure (Left why)
    Right token -> do
      let tmp = joinPath dir (BC.pack ".hb-new-" <> token)
          discard = removeTemp tmp >> release tmp
      made <- guard tmp (try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True}))
      case made of
        Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
        Right fd -> do
          result <-
            ( do
                w <- fill tmp fd ciphertext `finally` closeFd fd
                case w of
                  Left e -> pure (Left (renderOs e))
                  Right () -> do
                    v <- verify tmp
                    case v of
                      Left why -> pure (Left why)
                      -- Go's os.Rename error: "rename <old> <new>: <cause>".
                      Right () -> either (Left . renderOs . osError (BC.pack "rename") (tmp <> BC.pack " " <> target)) Right <$> try' (rename tmp target)
            )
              `onException` discard
          case result of
            Left _ -> discard >> pure result
            Right () -> release tmp >> pure result

-- ---------------------------------------------------------------- removals

-- | os.Remove of a record (delete, C8 and D16 removals).
removeFile :: ByteString -> IO (Either OsError ())
removeFile p = either (Left . osError (BC.pack "remove") p) Right <$> try' (removeLink p)

-- | Remove a temporary file of W1 or W2, if it is still there.
removeTemp :: ByteString -> IO ()
removeTemp p = () <$ try' (removeLink p)

-- ---------------------------------------------------------------- randomness

-- | n letters and digits from the system's random device. Left: the error as
-- printed.
randomToken :: Int -> IO (Either ByteString ByteString)
randomToken n = do
  o <- try' (openFd (BC.pack "/dev/urandom") ReadOnly flags)
  case o of
    Left e -> pure (Left (renderOs (osError (BC.pack "open") (BC.pack "/dev/urandom") e)))
    Right fd -> do
      raw <- readN fd n `finally` closeFd fd
      pure $ case raw of
        Left e -> Left (renderOs (osError (BC.pack "read") (BC.pack "/dev/urandom") e))
        Right bytes
          | B.length bytes < n -> Left (BC.pack "read /dev/urandom: short read")
          | otherwise -> Right (B.map (\w -> alphabet !! (fromIntegral w `mod` 62)) bytes)
  where
    alphabet = B.unpack (BC.pack "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    readN fd k = do
      chunk <- readChunk fd k
      case chunk of
        Left e -> pure (Left e)
        Right c
          | B.null c || B.length c >= k -> pure (Right c)
          | otherwise -> fmap (B.append c) <$> readN fd (k - B.length c)
