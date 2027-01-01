module HimitsuBako.Core.Enclave (Sealed (..)) where

import Data.ByteString (ByteString)

data Sealed = Sealed {enclaveKey :: ByteString, sealedBytes :: ByteString}
