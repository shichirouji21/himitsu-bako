-- expect: secret-show
module HimitsuBako.Core.Secret (Payload) where
import Data.ByteString (ByteString)
newtype Payload = Payload ByteString
  deriving (Eq, Show)
