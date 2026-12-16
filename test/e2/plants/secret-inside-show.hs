-- expect: secret-show
module HimitsuBako.Core.PlantL (Wrapper (..)) where
import HimitsuBako.Core.Secret (Secret)
data Wrapper = Wrapper Int Secret deriving (Eq, Show)
