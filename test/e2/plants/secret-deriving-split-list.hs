-- expect: secret-show
module HimitsuBako.Shell.PlantE (Decrypted (..)) where
import HimitsuBako.Core.Secret (Payload)
data Decrypted = Decrypted
  { decryptedName :: Int
  , decryptedPayload :: Payload
  }
  deriving
    ( Eq
    , Show
    )
