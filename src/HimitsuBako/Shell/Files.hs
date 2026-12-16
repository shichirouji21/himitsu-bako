-- | R1: the only module that creates, writes, renames or removes a file or a
-- directory, or changes a mode: C7's directory step, W1, W2, W3, delete and
-- the removals of C8 and D16. Every descriptor it opens is close-on-exec.
-- Paths are raw bytes (INV-06).
module HimitsuBako.Shell.Files
  ( ensureStoreDirs
  , statSecretsDir
  , listRecords
  , readWhole
  , IdentityPresence (..)
  , identityPresence
  , writeRecipient
  , publishIdentity
  , Published (..)
  , newRecordPath
  , commitCiphertext
  , removeFile
  , recordHeader
  , osError
  ) where

import Control.Exception (IOException, bracket, bracketOnError, finally, try)
import Control.Monad (unless)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B (append, drop, empty, isSuffixOf, length, map, null, pack, unpack)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.Char (toLower)
import Data.IORef (modifyIORef', newIORef, readIORef)
import Data.List (sort)
import System.IO.Error (ioeGetErrorType, isAlreadyExistsError, isDoesNotExistError, isEOFError, isFullError, isPermissionError)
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
import System.Posix.Types (Fd)
import System.Posix.Unistd (fileSynchronise)

import HimitsuBako.Core.Error (OsError (..), OsErrorKind (..))
import HimitsuBako.Core.Identity (KeyLine, keyLineBytes)
import HimitsuBako.Core.Location (StoreLayout (..), cleanPath, joinPath)
import HimitsuBako.Core.Records (isRecordName, newRecordName)

-- ---------------------------------------------------------------- errors

-- | An IOException as Go renders an OS error: "op path: description", the
-- description being the system's text with a lower-case first letter.
osError :: ByteString -> ByteString -> IOException -> OsError
osError op path e = OsError op path (describe e) (kind e)

describe :: IOException -> ByteString
describe e =
  let s = show e
      -- GHC shows "...: <type> (<strerror>)"; the system's text is in the last parentheses.
      inner = case break (== '(') (reverse s) of
        (_, []) -> show (ioeGetErrorType e)
        (r, _ : _) -> takeWhile (/= ')') (reverse r)
      lowerFirst (c : cs) = toLower c : cs
      lowerFirst [] = []
   in BC.pack (lowerFirst (if null inner then show (ioeGetErrorType e) else inner))

kind :: IOException -> OsErrorKind
kind e
  | isDoesNotExistError e = NotFound
  | isPermissionError e = Denied
  | isFullError e = Exhausted
  | otherwise = case show (ioeGetErrorType e) of
      "hardware fault" -> Hardware
      "inappropriate type" -> WrongType
      "invalid argument" -> WrongType
      "resource exhausted" -> Exhausted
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
      | otherwise -> pure (Left (OsError (BC.pack "mkdir") path (BC.pack "not a directory") WrongType))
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
-- directory that cannot be listed gives none (C8, Q11 ruling (a)).
listRecords :: ByteString -> IO [ByteString]
listRecords dir = do
  r <- try' (bracket (openDirStream dir) closeDirStream readAll)
  pure $ case r of
    Left _ -> []
    Right names -> sort [joinPath dir n | n <- names, n /= BC.pack ".", n /= BC.pack "..", isRecordName n]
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

data IdentityPresence = IdentityPresent | IdentityAbsent | IdentityDangling
  deriving (Eq, Show)

-- | Whether identity.txt can be found; a link that cannot be followed is
-- not found (D4) and is told apart for D6.
identityPresence :: ByteString -> IO IdentityPresence
identityPresence p = do
  followed <- try' (getFileStatus p)
  case followed of
    Right _ -> pure IdentityPresent
    Left e
      | isDoesNotExistError e -> do
          l <- try' (getSymbolicLinkStatus p)
          pure $ case l of
            Right s | isSymbolicLink s -> IdentityDangling
            _ -> IdentityAbsent
      | otherwise -> pure IdentityPresent  -- other errors surface when it is read

-- | A5's look at a record before age sees it: a regular file after following
-- links, opened without blocking (a FIFO never blocks), beginning with the
-- binary age header. Left True: unreadable; Left False: a failure of this
-- system (descriptors, memory, input/output), not of the file.
recordHeader :: ByteString -> IO (Either (Bool, OsError) ())
recordHeader path = do
  s <- try' (getFileStatus path)
  case s of
    Left e -> pure (Left (fileProblem (osError (BC.pack "open") path e)))
    Right st
      | not (isRegularFile st) -> pure (Left (True, OsError (BC.pack "open") path (BC.pack "not a regular file") WrongType))
      | otherwise -> do
          o <- try' (openFd path ReadOnly flags {nonBlock = True})
          case o of
            Left e -> pure (Left (fileProblem (osError (BC.pack "open") path e)))
            Right fd -> (`finally` closeFd fd) $ do
              h <- readChunk fd (B.length header)
              pure $ case h of
                Left e -> Left (fileProblem (osError (BC.pack "read") path e))
                Right bytes
                  | bytes == header -> Right ()
                  | otherwise -> Left (True, OsError (BC.pack "read") path (BC.pack "no age header") WrongType)
  where
    header = BC.pack "age-encryption.org/v1\n"
    fileProblem e = (osKind e `notElem` [Exhausted, Hardware], e)

-- ---------------------------------------------------------------- W3

-- | recipient.txt written in place as the baseline writes it, after refusing
-- when it is the same file as identity.txt (W3). Left: the AppError text part.
writeRecipient :: StoreLayout -> ByteString -> IO (Either (Either ByteString ByteString) ())
writeRecipient st recipient = do
  same <- sameFile (recipientFile st) (identityFile st)
  if same
    then pure (Left (Left (recipientFile st)))
    else do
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

sameFile :: ByteString -> ByteString -> IO Bool
sameFile a b = do
  sa <- try' (getFileStatus a)
  sb <- try' (getFileStatus b)
  pure $ case (sa, sb) of
    (Right x, Right y) -> deviceID x == deviceID y && fileID x == fileID y
    _ -> False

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

-- | W2: the key line and LF, mode 0600, in a uniquely named temporary file of
-- the store directory created exclusively and never reopened, synchronised,
-- then published as identity.txt by a hard link, which never replaces an
-- existing file. The temporary file is removed on every path. Left: the cause
-- after "failed to write age identity: ".
publishIdentity :: StoreLayout -> KeyLine -> IO (Either ByteString Published)
publishIdentity st key = do
  token <- randomToken 16
  let tmp = joinPath (cleanPath (storeDir st)) (BC.pack ".hb-identity-" <> token)
  made <- try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True})
  case made of
    Left e -> pure (Left (renderOs (osError (BC.pack "open") tmp e)))
    Right fd ->
      ( do
          w <- (writeAll fd (keyLineBytes key <> BC.pack "\n") >>= \r -> setFdMode fd 0o600 >> fileSynchronise fd >> pure r)
                 `finally` closeFd fd
          case w of
            Left e -> pure (Left (renderOs (osError (BC.pack "write") tmp e)))
            Right () -> do
              l <- try' (createLink tmp (identityFile st))
              pure $ case l of
                Right () -> Right PublishedOurs
                Left e
                  | isAlreadyExistsError e -> Right FoundTheirs
                  | otherwise -> Left (renderOs (osError (BC.pack "link") (identityFile st) e))
      )
        `finally` (try' (removeLink tmp) >> pure ())
  where
    renderOs e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e

-- ---------------------------------------------------------------- W1

-- | A new record path, secret.<8 alphanumerics>.age, not yet present.
newRecordPath :: ByteString -> IO (Either OsError ByteString)
newRecordPath dir = go (100 :: Int)
  where
    go 0 = pure (Left (OsError (BC.pack "create") dir (BC.pack "could not allocate unique secret file") OtherOs))
    go n = do
      token <- randomToken 8
      let p = joinPath dir (newRecordName token)
      s <- try' (getSymbolicLinkStatus p)
      case s of
        Left e
          | isDoesNotExistError e -> pure (Right p)
          | otherwise -> pure (Left (osError (BC.pack "lstat") p e))
        Right _ -> go (n - 1)

-- | W1 and P1: the ciphertext goes to a new, uniquely named file of secrets/
-- whose name does not end in ".age", created exclusively with mode 0600,
-- written, synchronised and closed; `verify` then reads it; only if that
-- passes is it renamed over the target in one step. The target is never
-- opened, truncated or removed. The temporary file is removed on every path
-- the process survives. Left: the cause.
commitCiphertext :: ByteString -> ByteString -> ByteString -> (ByteString -> IO (Either ByteString ())) -> IO (Either ByteString ())
commitCiphertext dir target ciphertext verify = do
  token <- randomToken 16
  let tmp = joinPath dir (BC.pack ".hb-new-" <> token)
  made <- try' (openFd tmp WriteOnly flags {creat = Just 0o600, exclusive = True, nofollow = True})
  case made of
    Left e -> pure (Left (render (osError (BC.pack "open") tmp e)))
    Right fd ->
      bracketOnError (pure ()) (\_ -> try' (removeLink tmp) >> pure ()) $ \_ -> do
        w <- (do r <- writeAll fd ciphertext
                 case r of
                   Left e -> pure (Left e)
                   Right () -> try' (setFdMode fd 0o600 >> fileSynchronise fd))
               `finally` closeFd fd
        result <- case w of
          Left e -> pure (Left (render (osError (BC.pack "write") tmp e)))
          Right () -> do
            v <- verify tmp
            case v of
              Left why -> pure (Left why)
              Right () -> either (Left . render . osError (BC.pack "rename") tmp) Right <$> try' (rename tmp target)
        case result of
          Left _ -> try' (removeLink tmp) >> pure result
          Right () -> pure result
  where
    render e = osOp e <> BC.pack " " <> osPath e <> BC.pack ": " <> osCause e

-- ---------------------------------------------------------------- removals

-- | os.Remove of a record (delete, C8 and D16 removals).
removeFile :: ByteString -> IO (Either OsError ())
removeFile p = either (Left . osError (BC.pack "remove") p) Right <$> try' (removeLink p)

-- ---------------------------------------------------------------- randomness

-- | n letters and digits from the system's random device.
randomToken :: Int -> IO ByteString
randomToken n = do
  fd <- openFd (BC.pack "/dev/urandom") ReadOnly flags
  raw <- (readN fd n) `finally` closeFd fd
  pure (B.map (\w -> alphabet !! (fromIntegral w `mod` 62)) raw)
  where
    alphabet = B.unpack (BC.pack "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    readN fd k = do
      chunk <- either ioError pure =<< readChunk fd k
      if B.null chunk || B.length chunk >= k then pure chunk else B.append chunk <$> readN fd (k - B.length chunk)
