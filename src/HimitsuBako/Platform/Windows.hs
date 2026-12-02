-- | Windows file-system and process primitives, mirroring
-- "HimitsuBako.Platform.Posix". The work is done by cbits/windows.c
-- (Win32 security and file APIs); this module only marshals.
--
-- Native Windows behaviour is not verified by this project's test runs
-- (Operator decision: native verification is deferred); the C helper is
-- compile-checked with mingw-w64.
module HimitsuBako.Platform.Windows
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
  , entryIdentity
  , installTerminationHandlers
  , dieBySignal
  , interruptSignal
  , rawArgument
  , nullDevicePath
  , randomBytes
  , detachProcess
  , openNullDevice
  , sealDescriptors
  , isolateDescriptors
  , detachStandardStreams
  , duplicateForChild
  , isSocketPath
  ) where

import Control.Exception (throwIO)
import Control.Monad (when)
import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import Foreign.C.String (CWString, withCWString)
import Foreign.C.Types (CInt (..), CUChar, CULLong (..))
import Foreign.Marshal.Array (allocaArray, peekArray, withArray)
import Foreign.Ptr (IntPtr (..), Ptr, castPtr)
import GHC.IO.Encoding (mkTextEncoding)
import qualified GHC.Foreign as GHC
import GHC.IO.Exception (IOErrorType (..), IOException (..))
import GHC.IO.Handle (hDuplicate, hDuplicateTo)
import qualified GHC.IO.Handle.FD as FD
import HimitsuBako.Location (OsFamily (..))
import System.Exit (ExitCode (..), exitWith)
import System.FilePath ((</>))
import System.IO (Handle, IOMode (..), hClose, hFlush, openBinaryFile, stderr, stdin, stdout)
import System.Process (CreateProcess (..))

foreign import ccall unsafe "hb_win_kind" c_kind :: CWString -> CInt -> IO CInt
foreign import ccall unsafe "hb_win_object_id" c_objectId :: CWString -> Ptr CULLong -> IO CInt
foreign import ccall unsafe "hb_win_entry_id" c_entryId :: CWString -> Ptr CULLong -> IO CInt
foreign import ccall safe "hb_win_open_read" c_openRead :: CWString -> Ptr CULLong -> IO CInt
foreign import ccall safe "hb_win_private" c_private :: CWString -> IO CInt
foreign import ccall safe "hb_win_harden_directory" c_harden :: CWString -> IO CInt
foreign import ccall safe "hb_win_create_private_directory" c_mkdir :: CWString -> IO CInt
foreign import ccall safe "hb_win_create_stage" c_createStage :: CWString -> Ptr CULLong -> IO CInt
foreign import ccall unsafe "hb_win_is_file" c_isFile :: CWString -> Ptr CULLong -> IO CInt
foreign import ccall safe "hb_win_move" c_move :: CWString -> CWString -> CInt -> IO CInt
foreign import ccall safe "hb_win_delete" c_delete :: CWString -> IO CInt
foreign import ccall safe "hb_win_flush" c_flush :: CInt -> IO CInt
foreign import ccall safe "hb_win_lock" c_lock :: CWString -> CInt -> IO IntPtr
foreign import ccall safe "hb_win_unlock" c_unlock :: IntPtr -> IO ()
foreign import ccall unsafe "hb_win_random" c_random :: Ptr CUChar -> CInt -> IO CInt

osFamily :: OsFamily
osFamily = Windows

data FileKind = KindRegular | KindDirectory | KindSymlink | KindOther | KindMissing
  deriving stock (Eq, Show)

failure :: String -> IOException
failure what = IOError Nothing OtherError "himitsu-bako" what Nothing Nothing

kindAt :: Bool -> FilePath -> IO (Either IOException FileKind)
kindAt follow path = withCWString path $ \p -> do
  k <- c_kind p (if follow then 1 else 0)
  pure $ case k of
    0 -> Right KindMissing
    1 -> Right KindRegular
    2 -> Right KindDirectory
    3 -> Right KindSymlink
    4 -> Right KindOther
    _ -> Left (failure ("could not inspect " ++ path))

-- | Kind of the directory entry itself (reparse points are redirects).
entryKind :: FilePath -> IO (Either IOException FileKind)
entryKind = kindAt False

-- | Kind of the object an entry resolves to.
targetKind :: FilePath -> IO (Either IOException FileKind)
targetKind = kindAt True

data ReadProblem
  = EntryUnavailable String
  | NotRegularFile
  | ReadFailed IOException
  deriving stock (Show)

-- | Volume serial number, file index and last write time.
data ObjectId = ObjectId Integer Integer Integer
  deriving stock (Eq, Show)

toId :: [CULLong] -> ObjectId
toId xs = case map toInteger xs of
  [a, b, c] -> ObjectId a b c
  _ -> ObjectId 0 0 0

readRegularFile :: FilePath -> IO (Either ReadProblem ByteString)
readRegularFile path = fmap fst <$> readRegularFileObserved path

readRegularFileObserved :: FilePath -> IO (Either ReadProblem (ByteString, ObjectId))
readRegularFileObserved path = withCWString path $ \p -> allocaArray 3 $ \out -> do
  fd <- c_openRead p out
  case fd of
    -3 -> pure (Left (EntryUnavailable "not available"))
    -2 -> pure (Left NotRegularFile)
    n | n < 0 -> pure (Left (ReadFailed (failure ("could not open " ++ path))))
    n -> do
      ident <- toId <$> peekArray 3 out
      h <- FD.fdToHandle n
      bytes <- B.hGetContents h
      pure (Right (bytes, ident))

currentObject :: FilePath -> IO (Maybe ObjectId)
currentObject path = withCWString path $ \p -> allocaArray 3 $ \out -> do
  rc <- c_objectId p out
  if rc == 0 then Just . toId <$> peekArray 3 out else pure Nothing

data Privacy
  = Private
  | NotPrivate String
  | PrivacyUnverifiable String
  deriving stock (Eq, Show)

-- | Owned by the current user, and every allow entry of the effective
-- DACL names the user, SYSTEM or Administrators (links are followed).
effectivePrivacy :: FilePath -> IO Privacy
effectivePrivacy path = withCWString path $ \p -> do
  rc <- c_private p
  pure $ case rc of
    1 -> Private
    0 -> NotPrivate "an access control entry grants access to other users"
    2 -> NotPrivate "not owned by the current user"
    _ -> PrivacyUnverifiable "the access control list could not be read"

-- | Replace the DACL of an ordinary directory the user owns with a
-- protected owner/SYSTEM/Administrators list (never through a reparse
-- point), then verify.
hardenOwnedDirectory :: FilePath -> IO Privacy
hardenOwnedDirectory path = do
  current <- effectivePrivacy path
  case current of
    Private -> pure Private
    _ -> do
      rc <- withCWString path c_harden
      if rc == 0 then effectivePrivacy path else pure (NotPrivate "permissions could not be tightened")

createPrivateDirectory :: FilePath -> IO ()
createPrivateDirectory path = do
  rc <- withCWString path c_mkdir
  when (rc /= 0) (throwIO (failure ("could not create directory " ++ path)))

data StageFile = StageFile
  { stageHandle :: Handle
  , stagePath :: FilePath
  , stageFd :: CInt
  , stageIdentity :: [CULLong]
  }

-- | A new private file under a name that must not exist yet.
createStageFile :: FilePath -> IO StageFile
createStageFile path = withCWString path $ \p -> allocaArray 2 $ \out -> do
  fd <- c_createStage p out
  when (fd < 0) (throwIO (failure ("could not create " ++ path)))
  ident <- peekArray 2 out
  h <- FD.fdToHandle fd
  pure (StageFile h path fd ident)

-- | Remove the stage's name only while it still names the file this
-- process created.
removeOwnStage :: StageFile -> IO ()
removeOwnStage stage = withCWString (stagePath stage) $ \p -> withArray (stageIdentity stage) $ \ident -> do
  same <- c_isFile p ident
  when (same == 1) (() <$ c_delete p)

syncStage :: StageFile -> IO ()
syncStage stage = do
  hFlush (stageHandle stage)
  rc <- c_flush (stageFd stage)
  when (rc /= 0) (throwIO (failure "could not flush the new file"))

-- | Directory entries are durable once MoveFileEx with write-through
-- returns; there is no separate directory flush on Windows.
syncDirectory :: FilePath -> IO ()
syncDirectory _ = pure ()

-- | Move the stage to a name that must not exist yet (no replacement).
publishNoClobber :: StageFile -> FilePath -> IO (Either () ())
publishNoClobber stage final = withCWString (stagePath stage) $ \s -> withCWString final $ \f -> do
  rc <- c_move s f 0
  case rc of
    0 -> pure (Right ())
    1 -> pure (Left ())
    _ -> throwIO (failure ("could not publish " ++ final))

-- | Replace the directory entry @final@ (a link is replaced, not followed).
publishReplace :: StageFile -> FilePath -> IO ()
publishReplace stage final = withCWString (stagePath stage) $ \s -> withCWString final $ \f -> do
  rc <- c_move s f 1
  when (rc /= 0) (throwIO (failure ("could not replace " ++ final)))

removeEntry :: FilePath -> IO ()
removeEntry path = do
  rc <- withCWString path c_delete
  when (rc /= 0) (throwIO (IOError Nothing NoSuchThing "himitsu-bako" ("could not remove " ++ path) Nothing (Just path)))

newtype DirectoryLock = DirectoryLock IntPtr

-- | Exclusive lock on a lock file in the effective secrets directory (so
-- roots reaching it through junctions or links share it); released when
-- the handle is closed or the process ends.
acquireDirectoryLock :: Int -> FilePath -> IO (Maybe DirectoryLock)
acquireDirectoryLock waitMicros dir = withCWString (dir </> ".himitsu-bako.lock") $ \p -> do
  h <- c_lock p (fromIntegral (waitMicros `div` 1000))
  case h of
    0 -> pure Nothing
    n | n < 0 -> throwIO (failure ("could not lock " ++ dir))
    n -> pure (Just (DirectoryLock n))

releaseDirectoryLock :: DirectoryLock -> IO ()
releaseDirectoryLock (DirectoryLock h) = c_unlock h

-- | Identity of the directory containing an entry. @Right Nothing@ only
-- when it is known not to be a directory; a failed inspection is an error.
parentIdentity :: FilePath -> IO (Either IOException (Maybe (Integer, Integer)))
parentIdentity dir = do
  kind <- targetKind dir
  case kind of
    Left e -> pure (Left e)
    Right KindDirectory -> do
      obj <- currentObject dir
      pure $ case obj of
        Just (ObjectId v i _) -> Right (Just (v, i))
        Nothing -> Left (userError ("cannot identify directory " ++ dir))
    Right _ -> pure (Right Nothing)

-- | Identity of a directory entry itself (reparse points not followed):
-- @Right Nothing@ when it is known not to exist.
entryIdentity :: FilePath -> IO (Either IOException (Maybe (Integer, Integer)))
entryIdentity path = withCWString path $ \p -> allocaArray 3 $ \out -> do
  rc <- c_entryId p out
  case rc of
    0 -> do
      vals <- peekArray 3 out
      pure $ case vals of
        (v : i : _) -> Right (Just (toInteger v, toInteger i))
        _ -> Left (userError ("cannot identify entry " ++ path))
    1 -> pure (Right Nothing)
    _ -> pure (Left (userError ("cannot identify entry " ++ path)))

-- | Console interrupts already arrive as an asynchronous exception.
installTerminationHandlers :: (Int -> IO ()) -> IO ()
installTerminationHandlers _ = pure ()

-- | A console interrupt ends a process with STATUS_CONTROL_C_EXIT.
dieBySignal :: Int -> IO ()
dieBySignal _ = exitWith (ExitFailure (-1073741510))

interruptSignal :: Int
interruptSignal = 2

-- | Arguments arrive as UTF-16; the baseline (Go) used their UTF-8 bytes.
rawArgument :: String -> IO ByteString
rawArgument s = do
  enc <- mkTextEncoding "UTF-8"
  GHC.withCStringLen enc s B.packCStringLen

nullDevicePath :: FilePath
nullDevicePath = "NUL"

randomBytes :: Int -> IO ByteString
randomBytes n = allocaArray n $ \buf -> do
  rc <- c_random buf (fromIntegral n)
  when (rc /= 0) (throwIO (failure "no random bytes"))
  B.packCStringLen (castPtr buf, n)

-- | A cleaner without a console, in its own process group, so closing the
-- caller's console does not end it.
detachProcess :: CreateProcess -> CreateProcess
detachProcess cp = cp {detach_console = True, create_group = True}

openNullDevice :: IOMode -> IO Handle
openNullDevice = openBinaryFile nullDevicePath

-- | Windows handles are not inherited unless marked inheritable, and
-- process restricts inheritance to the child's standard handles
-- (close_fds = True); there is nothing to seal.
sealDescriptors :: IO ()
sealDescriptors = pure ()

isolateDescriptors :: IO (Either String ())
isolateDescriptors = pure (Right ())

detachStandardStreams :: IO ()
detachStandardStreams = do
  nullIn <- openNullDevice ReadMode
  nullOut <- openNullDevice WriteMode
  hDuplicateTo nullIn stdin
  hDuplicateTo nullOut stdout
  hDuplicateTo nullOut stderr
  hClose nullIn
  hClose nullOut

duplicateForChild :: Handle -> IO Handle
duplicateForChild = hDuplicate

-- | Wayland sockets do not exist on Windows.
isSocketPath :: FilePath -> IO Bool
isSocketPath _ = pure False
