-- A clean core module the secret plants import (stand-in for the product's).
module HimitsuBako.Core.Secret (Secret, secretBytes, Payload, payloadBytes) where

import Data.ByteString (ByteString)

newtype Secret = Secret ByteString

secretBytes :: Secret -> ByteString
secretBytes (Secret b) = b

newtype Payload = Payload ByteString

payloadBytes :: Payload -> ByteString
payloadBytes (Payload b) = b
