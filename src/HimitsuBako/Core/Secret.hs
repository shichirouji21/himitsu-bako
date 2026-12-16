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
  , Payload
  , mkPayload
  , payloadBytes
  , samePayload
  , encodePayload
  , decodePayload
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (break, copy, drop, length, null, singleton)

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

-- | A payload as age encrypts and decrypts it: name, LF, secret (C5). It
-- carries plaintext: no Show instance, never in an exception type (E2).
newtype Payload = Payload ByteString

mkPayload :: ByteString -> Payload
mkPayload = Payload

payloadBytes :: Payload -> ByteString
payloadBytes (Payload p) = p

samePayload :: Payload -> Payload -> Bool
samePayload (Payload a) (Payload b) = a == b

-- | The bytes age encrypts: the stored name, one LF, the secret unchanged.
encodePayload :: StoredName -> Secret -> Payload
encodePayload name (Secret s) = Payload (storedBytes name <> B.singleton 10 <> s)

-- | A decrypted payload: Nothing without an LF or with an empty first line.
-- The name is a copy, so that keeping it keeps no plaintext (C14, PD-8).
decodePayload :: Payload -> Maybe (StoredName, Secret)
decodePayload (Payload p) =
  let (first, rest) = B.break (== 10) p
   in if B.null rest
        then Nothing
        else (\n -> (n, Secret (B.drop 1 rest))) <$> mkStored (B.copy first)
