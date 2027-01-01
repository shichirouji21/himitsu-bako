-- | What crosses the boundary to the Secure Enclave, as data: the two byte
-- strings that stand for a protected key line, why a step failed, and what
-- that means for the user.
module HimitsuBako.Core.Enclave
  ( Sealed (..)
  , Step (..)
  , Refusal (..)
  , Failure (..)
  , failure
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString.Char8 as BC (pack)

-- | A key of one Mac's Secure Enclave, in the form that this Enclave alone can
-- use, and the bytes that are encrypted to it.
data Sealed = Sealed
  { enclaveKey :: ByteString
  , sealedBytes :: ByteString
  }
  deriving (Eq)

-- | The steps at the boundary, in the order in which they are taken.
data Step
  = MakeKey
  | ExportKey
  | SealLine
  | OpenKey
  | UnsealLine
  | TooLarge  -- ^ a result that does not fit the room for it
  deriving (Eq, Show, Enum, Bounded)

-- | The step that failed, and the system's error by domain and code (empty
-- and 0 where the system names none).
data Refusal = Refusal
  { refusedStep :: Step
  , errorDomain :: ByteString
  , errorCode :: Int
  }
  deriving (Eq, Show)

data Failure
  = Cancelled  -- ^ the user ended the question
  | NoQuestion  -- ^ macOS cannot ask here
  | NotAuthorized  -- ^ asked, and not approved
  | KeyUnusable  -- ^ not a key of this Mac's Enclave, or a damaged one
  | NotDecrypted  -- ^ approved, and the content does not decrypt
  | NoKeyMade  -- ^ the Enclave is missing or makes no key
  | Unexplained  -- ^ anything else: no conclusion about the file, and no advice to put it away
  deriving (Eq, Show)

-- | The domain decides first, then the code. The codes of CryptoTokenKit that
-- say something about the key are "corrupted data" (-3), "object not found"
-- (-6) and "bad parameter" (-8); others there are about the token's answer.
failure :: Refusal -> Failure
failure (Refusal step domain code)
  | step `elem` [MakeKey, ExportKey, SealLine] = NoKeyMade
  | domain == BC.pack "com.apple.LocalAuthentication" = case code of
      -2 -> Cancelled
      -1004 -> NoQuestion
      _ -> NotAuthorized
  | domain == BC.pack "CryptoTokenKit" && code `elem` [-3, -6, -8] = KeyUnusable
  | domain == BC.pack "NSOSStatusErrorDomain" && code == -50 && step == UnsealLine = NotDecrypted
  | otherwise = Unexplained
