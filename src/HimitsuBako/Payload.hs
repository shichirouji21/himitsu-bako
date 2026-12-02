-- | The decrypted record convention shared with the Go baseline: the name,
-- one LF, then the secret bytes exactly as copied (possibly empty).
module HimitsuBako.Payload
  ( Payload (..)
  , encodePayload
  , decodePayload
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import HimitsuBako.Name

data Payload = Payload
  { payloadName :: StoredName
  , payloadSecret :: ByteString
  }
  deriving stock (Eq, Show)

encodePayload :: StoredName -> ByteString -> ByteString
encodePayload name secret = B.concat [storedNameBytes name, "\n", secret]

-- | Split at the first LF. A record without LF or with an empty name is
-- not a readable secret.
decodePayload :: ByteString -> Maybe Payload
decodePayload bytes =
  let (rawName, rest) = B.break (== 10) bytes
   in case B.uncons rest of
        Just (_, secret) -> (`Payload` secret) <$> storedName rawName
        Nothing -> Nothing
