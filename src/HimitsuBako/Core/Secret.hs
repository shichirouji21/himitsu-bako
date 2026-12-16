-- | Secret bytes and the payload convention (C5): name, LF, secret.
--
-- 'Secret' has no Show instance and never appears in an exception type (E2).
-- Neither purity nor garbage collection zeroizes these bytes.
module HimitsuBako.Core.Secret
  ( Secret
  , mkSecret
  , secretBytes
  , secretNull
  , secretLength
  , encodePayload
  , decodePayload
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (break, drop, length, null, singleton)

import HimitsuBako.Core.Name (StoredName, mkStored, storedBytes)

newtype Secret = Secret ByteString

instance Eq Secret where
  Secret a == Secret b = a == b

mkSecret :: ByteString -> Secret
mkSecret = Secret

secretBytes :: Secret -> ByteString
secretBytes (Secret b) = b

secretNull :: Secret -> Bool
secretNull (Secret b) = B.null b

secretLength :: Secret -> Int
secretLength (Secret b) = B.length b

-- | The bytes age encrypts: the stored name, one LF, the secret unchanged.
encodePayload :: StoredName -> Secret -> ByteString
encodePayload name (Secret s) = storedBytes name <> B.singleton 10 <> s

-- | A decrypted payload: Nothing without an LF or with an empty first line.
decodePayload :: ByteString -> Maybe (StoredName, Secret)
decodePayload p =
  let (first, rest) = B.break (== 10) p
   in if B.null rest
        then Nothing
        else (\n -> (n, Secret (B.drop 1 rest))) <$> mkStored first
