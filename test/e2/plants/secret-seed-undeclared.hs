-- expect: secret-seed
-- support: Identity.hs
module HimitsuBako.Core.Secret (Secret) where
import Data.ByteString (ByteString)
newtype Secret = Secret ByteString
