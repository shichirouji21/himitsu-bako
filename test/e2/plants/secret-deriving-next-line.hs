-- expect: secret-show
module HimitsuBako.Core.PlantD (Holder (..)) where
import HimitsuBako.Core.Secret (Secret)
data Holder = Holder Int Secret
  deriving
    (Eq, Show)
