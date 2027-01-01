-- | What crosses the boundary to the Secure Enclave, as data: the two byte
-- strings that stand for a protected key line, and why a step failed.
module HimitsuBako.Core.Enclave
  ( Sealed (..)
  , Step (..)
  , Refusal (..)
  ) where

import Data.ByteString (ByteString)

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
  | NoEnclave  -- ^ this platform has no such boundary
  deriving (Eq, Show, Enum, Bounded)

-- | The step that failed, and the system's error by domain and code (empty
-- and 0 where the system names none).
data Refusal = Refusal
  { refusedStep :: Step
  , errorDomain :: ByteString
  , errorCode :: Int
  }
  deriving (Eq, Show)
