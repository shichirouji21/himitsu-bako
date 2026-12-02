{-# LANGUAGE CPP #-}
{-# LANGUAGE CApiFFI #-}
{-# LANGUAGE InterruptibleFFI #-}

-- | POSIX filesystem primitives (Linux and macOS).
module HimitsuBako.Platform.Posix
  ( osFamily
  , FileKind (..)
  , entryKind
  , targetKind
  , ReadProblem (..)
  , readRegularFile
  , ObjectId
  , readRegularFileObserved
  , currentObject
  , Privacy (..)
  , effectivePrivacy
  , hardenOwnedDirectory
  , createPrivateDirectory
  , StageFile
  , stageHandle
  , stagePath
  , createStageFile
  , removeOwnStage
  , syncStage
  , syncDirectory
  , publishNoClobber
  , publishReplace
  , removeEntry
  , DirectoryLock
  , acquireDirectoryLock
  , releaseDirectoryLock
  , parentIdentity
  , installTerminationHandlers
  , dieBySignal
  , interruptSignal
  , rawArgument
  , nullDevicePath
  , randomBytes
  , detachProcess
  , createInputPipe
  , boundDescriptorLimit
  ) where

import Control.Concurrent (threadDelay)
import Control.Exception (IOException, bracketOnError, throwIO, try)
import Control.Monad (unless, when)
import Data.Bits ((.&.))
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Foreign.C.Error (Errno (..), eACCES, eEXIST, eINTR, eLOOP, eNOENT, eNOTDIR, eWOULDBLOCK, getErrno, throwErrno)
import Foreign.C.Types (CInt (..))
#if defined(darwin_HOST_OS)
import Foreign.C.Types (CChar)
import Foreign.Ptr (Ptr)
import System.Posix.Internals (withFilePath)
#endif
import GHC.IO.Encoding (getFileSystemEncoding)
import qualified GHC.Foreign as GHC
import GHC.IO.Exception (IOException (..))
import HimitsuBako.Location (OsFamily (..))
import System.IO (Handle, IOMode (..), hClose, hFlush, openBinaryFile)
import System.Posix.Directory (createDirectory)
import System.Posix.Files
  ( FileStatus
  , createLink
  , deviceID
  , fileID
  , fileMode
  , fileOwner
  , getFdStatus
  , getFileStatus
  , getSymbolicLinkStatus
  , isDirectory
  , isRegularFile
  , isSymbolicLink
  , removeLink
  , rename
  , setFdMode
  , statusChangeTimeHiRes
  )
import System.Posix.IO
  ( OpenFileFlags (..)
  , OpenMode (..)
  , closeFd
  , defaultFileFlags
  , fdToHandle
  , openFd
  )
import System.Posix.Signals (Handler (..), installHandler, raiseSignal, sigHUP, sigINT, sigTERM)
import System.Posix.Types (Fd (..))
import System.Posix.Unistd (fileSynchronise)
import System.Posix.Resource (Resource (..), ResourceLimit (..), ResourceLimits (..), getResourceLimit, setResourceLimit)
import qualified System.Posix.IO as PIO
import GHC.IO.FD (mkFD)
import GHC.IO.Handle.FD (mkHandleFromFD)
import System.Process (CreateProcess (..))
import System.Posix.User (getEffectiveUserID)

osFamily :: OsFamily
#if defined(darwin_HOST_OS)
osFamily = Darwin
#else
osFamily = Linux
#endif

data FileKind = KindRegular | KindDirectory | KindSymlink | KindOther | KindMissing
  deriving stock (Eq, Show)

kindOf :: FileStatus -> FileKind
kindOf st
  | isRegularFile st = KindRegular
  | isDirectory st = KindDirectory
  | isSymbolicLink st = KindSymlink
  | otherwise = KindOther

errnoOf :: IOException -> Maybe Errno
errnoOf e = Errno <$> ioe_errno e

-- | Kind of the directory entry itself (symbolic links not followed).
entryKind :: FilePath -> IO (Either IOException FileKind)
entryKind path = do
  r <- try (getSymbolicLinkStatus path)
  pure $ case r of
    Right st -> Right (kindOf st)
    Left e | errnoOf e `elem` map Just [eNOENT, eNOTDIR] -> Right KindMissing
    Left e -> Left e

-- | Kind of the object an entry resolves to.
targetKind :: FilePath -> IO (Either IOException FileKind)
targetKind path = do
  r <- try (getFileStatus path)
  pure $ case r of
    Right st -> Right (kindOf st)
    Left e | errnoOf e `elem` map Just [eNOENT, eNOTDIR] -> Right KindMissing
    Left e -> Left e

data ReadProblem
  = -- | Missing, dangling, looping or permission-denied: local to this
    -- entry. Carries the system's description.
    EntryUnavailable String
  | -- | Resolves to something other than a regular file.
    NotRegularFile
  | -- | Any other failure.
    ReadFailed IOException
  deriving stock (Show)

-- | The identity of a file object as observed: device, inode and status
-- change time. Participating writers publish by renaming new files, so a
-- path that names the same object before and after an operation was not
-- republished in between; an in-place modification changes the ctime.
data ObjectId = ObjectId Integer Integer Rational
  deriving stock (Eq, Show)

objectIdOf :: FileStatus -> ObjectId
objectIdOf st = ObjectId (toInteger (deviceID st)) (toInteger (fileID st)) (toRational (statusChangeTimeHiRes st))

-- | Check the resolved type before opening, open without blocking on
-- special files, re-check the opened object and read it completely.
readRegularFile :: FilePath -> IO (Either ReadProblem ByteString)
readRegularFile path = fmap fst <$> readRegularFileObserved path

-- | Like 'readRegularFile', also returning the identity of the object read.
readRegularFileObserved :: FilePath -> IO (Either ReadProblem (ByteString, ObjectId))
readRegularFileObserved path = do
  pre <- try (getFileStatus path)
  case pre of
    Left e -> pure (Left (classify e))
    Right st
      | not (isRegularFile st) -> pure (Left NotRegularFile)
      | otherwise -> do
          opened <- try (openFd path ReadOnly defaultFileFlags {nonBlock = True, noctty = True, cloexec = True})
          case opened of
            Left e -> pure (Left (classify e))
            Right fd -> do
              st' <- try (getFdStatus fd)
              case st' of
                Left e -> closeFd fd >> pure (Left (ReadFailed e))
                Right s
                  | not (isRegularFile s) -> closeFd fd >> pure (Left NotRegularFile)
                  | otherwise -> do
                      h <- fdToHandle fd
                      r <- try (B.hGetContents h)
                      pure (either (Left . ReadFailed) (\bytes -> Right (bytes, objectIdOf s)) r)
  where
    classify e
      | errnoOf e `elem` map Just [eNOENT, eNOTDIR, eLOOP, eACCES] = EntryUnavailable (ioe_description e)
      | otherwise = ReadFailed e

-- | The object a path currently resolves to, if any.
currentObject :: FilePath -> IO (Maybe ObjectId)
currentObject path = do
  r <- try (getFileStatus path) :: IO (Either IOException FileStatus)
  pure (either (const Nothing) (Just . objectIdOf) r)

data Privacy
  = Private
  | NotPrivate String
  | PrivacyUnverifiable String
  deriving stock (Eq, Show)

-- | Effective owner-only access of the object a path resolves to: owned by
-- the effective user and no group or other permission bits. On Linux the
-- group bits also bound any POSIX ACL entries (they hold the ACL mask). On
-- macOS an extended ACL that grants access makes the object not private.
effectivePrivacy :: FilePath -> IO Privacy
effectivePrivacy path = do
  r <- try (getFileStatus path)
  case r of
    Left e -> pure (PrivacyUnverifiable (show (ioe_description e)))
    Right st -> do
      uid <- getEffectiveUserID
      acl <- extendedAllowAcl path
      pure $
        if fileOwner st /= uid
          then NotPrivate "not owned by the current user"
          else
            if fileMode st .&. 0o077 /= 0
              then NotPrivate "accessible by group or others"
              else case acl of
                Right False -> Private
                Right True -> NotPrivate "an access control list grants access"
                Left reason -> PrivacyUnverifiable reason

#if defined(darwin_HOST_OS)
foreign import ccall safe "hb_has_allow_acl" c_hasAllowAcl :: Ptr CChar -> IO CInt

extendedAllowAcl :: FilePath -> IO (Either String Bool)
extendedAllowAcl path = withFilePath path $ \cpath -> do
  r <- c_hasAllowAcl cpath
  pure $ case r of
    0 -> Right False
    1 -> Right True
    _ -> Left "could not read the access control list"
#else
extendedAllowAcl :: FilePath -> IO (Either String Bool)
extendedAllowAcl _ = pure (Right False)
#endif

-- | Tighten an ordinary managed directory that the current user owns, using
-- a descriptor opened without following a symbolic link at the entry. The
-- caller has already established that the entry is not a redirect.
hardenOwnedDirectory :: FilePath -> IO Privacy
hardenOwnedDirectory path = do
  r <- try (openFd path ReadOnly defaultFileFlags {nofollow = True, directory = True, cloexec = True})
  case r of
    Left e -> pure (PrivacyUnverifiable (ioe_description e))
    Right fd -> do
      outcome <- try $ do
        st <- getFdStatus fd
        uid <- getEffectiveUserID
        if fileOwner st /= uid || not (isDirectory st)
          then pure (NotPrivate "not owned by the current user")
          else do
            when (fileMode st .&. 0o777 /= 0o700) (setFdMode fd 0o700)
            st' <- getFdStatus fd
            pure $ if fileMode st' .&. 0o077 == 0 then Private else NotPrivate "permissions could not be tightened"
      closeFd fd
      case outcome of
        Left e -> pure (PrivacyUnverifiable (ioe_description (e :: IOException)))
        Right p -> case p of
          Private -> effectivePrivacy path
          other -> pure other

createPrivateDirectory :: FilePath -> IO ()
createPrivateDirectory path = createDirectory path 0o700

-- | A private stage file being written.
data StageFile = StageFile
  { stageHandle :: Handle
  , stageFd :: Fd
  , stagePath :: FilePath
  , -- | Device and inode of the file this process created.
    stageIdentity :: (Integer, Integer)
  }

-- | Create a new private file that no other entry names, without following
-- a symbolic link at the name.
createStageFile :: FilePath -> IO StageFile
createStageFile path = do
  fd <- openFd path WriteOnly defaultFileFlags {exclusive = True, nofollow = True, cloexec = True, noctty = True, creat = Just 0o600}
  bracketOnError (pure fd) closeFd $ \_ -> do
    st <- getFdStatus fd
    unless (fileMode st .&. 0o077 == 0) (setFdMode fd 0o600)
    h <- fdToHandle fd
    pure (StageFile h fd path (toInteger (deviceID st), toInteger (fileID st)))

-- | Remove the stage's name only while it still names the file this process
-- created. A matching name alone is not custody: anything else found there
-- is left untouched.
removeOwnStage :: StageFile -> IO ()
removeOwnStage stage = do
  r <- try (getSymbolicLinkStatus (stagePath stage)) :: IO (Either IOException FileStatus)
  case r of
    Right st
      | isRegularFile st
      , (toInteger (deviceID st), toInteger (fileID st)) == stageIdentity stage -> do
          _ <- try (removeLink (stagePath stage)) :: IO (Either IOException ())
          pure ()
    _ -> pure ()

-- | Flush and synchronise a stage before publication. The handle stays
-- open; the caller closes it.
syncStage :: StageFile -> IO ()
syncStage stage = do
  hFlush (stageHandle stage)
  fileSynchronise (stageFd stage)

syncDirectory :: FilePath -> IO ()
syncDirectory dir = do
  r <- try (openFd dir ReadOnly defaultFileFlags {directory = True, cloexec = True})
  case r of
    Left (_ :: IOException) -> pure ()
    Right fd -> do
      _ <- try (fileSynchronise fd) :: IO (Either IOException ())
      closeFd fd

-- | Publish a stage under a name that must not exist yet. A hard link
-- refuses an existing name atomically; the caller then retires the stage
-- name with 'removeOwnStage'.
publishNoClobber :: StageFile -> FilePath -> IO (Either () ())
publishNoClobber stage final = do
  r <- try (createLink (stagePath stage) final)
  case r of
    Left e | errnoOf e == Just eEXIST -> pure (Left ())
    Left e -> throwIO e
    Right () -> pure (Right ())

-- | Atomically replace the directory entry @final@ with the stage. The old
-- target is never opened, and there is no delete-first gap.
publishReplace :: StageFile -> FilePath -> IO ()
publishReplace stage = rename (stagePath stage)

removeEntry :: FilePath -> IO ()
removeEntry = removeLink

newtype DirectoryLock = DirectoryLock Fd

foreign import capi interruptible "sys/file.h flock" c_flock :: CInt -> CInt -> IO CInt

lockEx, lockNb :: CInt
lockEx = 2
lockNb = 4

-- | Exclusive OS lock on the effective directory (following redirects), so
-- that roots reaching one directory through different paths serialize. The
-- kernel releases it when the process ends. Waits at most the given number
-- of microseconds.
acquireDirectoryLock :: Int -> FilePath -> IO (Maybe DirectoryLock)
acquireDirectoryLock waitMicros dir = do
  fd@(Fd raw) <- openFd dir ReadOnly defaultFileFlags {directory = True, cloexec = True}
  let attempt remaining = do
        rc <- c_flock raw (lockEx + lockNb)
        if rc == 0
          then pure (Just (DirectoryLock fd))
          else do
            errno <- getErrno
            if errno == eWOULDBLOCK || errno == eINTR
              then
                if remaining <= 0
                  then closeFd fd >> pure Nothing
                  else threadDelay 20000 >> attempt (remaining - 20000)
              else closeFd fd >> throwErrno "flock"
  attempt waitMicros

releaseDirectoryLock :: DirectoryLock -> IO ()
releaseDirectoryLock (DirectoryLock fd) = closeFd fd

-- | Identity of the directory containing an entry, by device and inode.
parentIdentity :: FilePath -> IO (Maybe (Integer, Integer))
parentIdentity dir = do
  r <- try (getFileStatus dir) :: IO (Either IOException FileStatus)
  pure $ case r of
    Right st | isDirectory st -> Just (toInteger (deviceID st), toInteger (fileID st))
    _ -> Nothing

-- | Turn SIGTERM and SIGHUP into an asynchronous exception in the main
-- thread so that cleanup handlers (stage removal, child termination) run.
-- The callback receives the signal number for 'dieBySignal'.
installTerminationHandlers :: (Int -> IO ()) -> IO ()
installTerminationHandlers interruptMain = do
  _ <- installHandler sigTERM (Catch (interruptMain (fromIntegral sigTERM))) Nothing
  _ <- installHandler sigHUP (Catch (interruptMain (fromIntegral sigHUP))) Nothing
  pure ()

-- | After cleanup, end the process by the signal that interrupted it, with
-- the default disposition, so the caller sees the same wait status as for
-- the baseline (which had no handlers).
dieBySignal :: Int -> IO ()
dieBySignal sig = do
  _ <- installHandler (fromIntegral sig) Default Nothing
  raiseSignal (fromIntegral sig)

interruptSignal :: Int
interruptSignal = fromIntegral sigINT

-- | The original bytes of a command-line argument (GHC decodes arguments
-- with the file-system encoding, which round-trips arbitrary bytes).
rawArgument :: String -> IO ByteString
rawArgument s = do
  enc <- getFileSystemEncoding
  GHC.withCStringLen enc s B.packCStringLen

nullDevicePath :: FilePath
nullDevicePath = "/dev/null"

-- | Bytes from the system's random source (used for unique file names).
randomBytes :: Int -> IO ByteString
randomBytes n = do
  h <- openBinaryFile "/dev/urandom" ReadMode
  bytes <- B.hGet h n
  hClose h
  pure bytes

-- | Start a child in its own session: no controlling terminal, so terminal
-- signals and hangup do not reach it.
detachProcess :: CreateProcess -> CreateProcess
detachProcess cp = cp {new_session = True}

-- | A pipe for a child's standard input. The child's read end is an
-- ordinary blocking descriptor; the parent's write end is non-blocking, so
-- writes wait in GHC's I/O manager and stay interruptible: cancelling a
-- feeder never hangs on a child that stops reading.
createInputPipe :: IO (Handle, Handle)
createInputPipe = do
  (r, w) <- PIO.createPipe
  PIO.setFdOption w PIO.NonBlockingRead True
  readH <- fdToHandle r
  (fd, ty) <- mkFD (fromIntegral w) WriteMode Nothing False True
  writeH <- mkHandleFromFD fd ty "<child input>" WriteMode False Nothing
  pure (readH, writeH)

-- | The process library closes every descriptor below the soft
-- RLIMIT_NOFILE in each child before exec (process 1.6.26 loops up to
-- sysconf(_SC_OPEN_MAX), cached at the first spawn). With the large soft
-- limits some systems set (524288 observed) that costs about 130 ms per
-- tool run. Lower the soft limit to 4096 when it is higher, before the
-- first spawn; it is never raised and the hard limit is untouched, so a
-- child can still raise its own. Failure leaves the limit as it was.
boundDescriptorLimit :: IO ()
boundDescriptorLimit = do
  r <- try $ do
    lim <- getResourceLimit ResourceOpenFiles
    let bounded = lim {softLimit = ResourceLimit descriptorBound}
    case softLimit lim of
      ResourceLimit n | n > descriptorBound -> setResourceLimit ResourceOpenFiles bounded
      ResourceLimitInfinity -> setResourceLimit ResourceOpenFiles bounded
      _ -> pure ()
  case r of
    Left (_ :: IOException) -> pure ()
    Right () -> pure ()
  where
    descriptorBound = 4096
