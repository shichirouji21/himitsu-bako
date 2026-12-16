-- expect: secret-show
module HimitsuBako.Core.PlantI (describe) where
import HimitsuBako.Core.Secret (Payload)
instance Show Payload where
  show _ = "payload"
describe :: Payload -> String
describe = show
