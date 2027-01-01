-- | The Secure Enclave through the program's one native part
-- (cbits/enclave.m). This is the macOS form of the module; the other platforms
-- have one of the same interface without native code.
--
-- Every call is a safe one: the runtime goes on while macOS asks the user, so
-- a signal still ends the command (C2).
module HimitsuBako.Shell.Enclave
  ( Interaction (..)
  , seal
  , unseal
  , syncFully
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (packCString, packCStringLen, useAsCString)
import qualified Data.ByteString.Unsafe as BU (unsafeUseAsCStringLen)
import Data.Int (Int64)
import Foreign.C.String (CString)
import Foreign.C.Types (CChar, CInt (..), CSize (..))
import Foreign.Marshal.Alloc (alloca, allocaBytes)
import Foreign.Marshal.Utils (fillBytes)
import Foreign.Ptr (Ptr)
import Foreign.Storable (peek, poke)
import System.Posix.Types (Fd (..))

import HimitsuBako.Core.Enclave (Refusal (..), Sealed (..), Step (..))

foreign import ccall safe "hb_enclave_wrap" c_wrap :: CString -> CSize -> Ptr CChar -> Ptr CSize -> Ptr CChar -> Ptr CSize -> Ptr CChar -> Ptr Int64 -> IO CInt
foreign import ccall safe "hb_enclave_unwrap" c_unwrap :: CString -> CSize -> CString -> CSize -> CString -> CInt -> Ptr CChar -> Ptr CSize -> Ptr CChar -> Ptr Int64 -> IO CInt
foreign import ccall safe "hb_full_sync" c_fullSync :: CInt -> IO CInt

-- | Whether macOS may ask the user. Where it may not, it refuses instead.
data Interaction = MayAsk | MustNotAsk
  deriving (Eq)

-- | Encrypt to a new key of this Mac's Enclave. Nobody is asked.
seal :: ByteString -> IO (Either Refusal Sealed)
seal plain =
  BU.unsafeUseAsCStringLen plain $ \(p, n) ->
    withRoom $ \key keySize ->
      withRoom $ \out outSize ->
        reporting
          (c_wrap p (fromIntegral n) key keySize out outSize)
          (Sealed <$> taken key keySize <*> taken out outSize)

-- | Decrypt after macOS has asked the user, with this text in its question.
unseal :: Interaction -> ByteString -> Sealed -> IO (Either Refusal ByteString)
unseal interaction reason (Sealed key out) =
  BU.unsafeUseAsCStringLen key $ \(k, kn) ->
    BU.unsafeUseAsCStringLen out $ \(o, on) ->
      B.useAsCString reason $ \why ->
        withRoom $ \plain size ->
          reporting
            (c_unwrap k (fromIntegral kn) o (fromIntegral on) why (if interaction == MayAsk then 1 else 0) plain size)
            (taken plain size <* fillBytes plain 0 room)

-- | Data and directory entries on stable storage: on macOS fsync alone does
-- not promise it. Left: the error number.
syncFully :: Fd -> IO (Either Int ())
syncFully (Fd fd) = do
  e <- c_fullSync fd
  pure (if e == 0 then Right () else Left (fromIntegral e))

-- | More than a key line, the Enclave's key or the encrypted line can need.
room :: Int
room = 4096

withRoom :: (Ptr CChar -> Ptr CSize -> IO a) -> IO a
withRoom act = allocaBytes room $ \p -> alloca $ \size -> poke size (fromIntegral room) >> act p size

taken :: Ptr CChar -> Ptr CSize -> IO ByteString
taken p size = peek size >>= \n -> B.packCStringLen (p, fromIntegral n)

reporting :: (Ptr CChar -> Ptr Int64 -> IO CInt) -> IO a -> IO (Either Refusal a)
reporting call result =
  allocaBytes 64 $ \domain -> alloca $ \code -> do
    poke domain 0
    poke code 0
    status <- call domain code
    if status == 0
      then Right <$> result
      else Left <$> (Refusal (toEnum (fromIntegral status - 1)) <$> B.packCString domain <*> (fromIntegral <$> peek code))
