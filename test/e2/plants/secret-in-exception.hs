-- expect: secret-exception
module HimitsuBako.Shell.PlantM (Boom (..)) where
import Control.Exception (Exception)
import HimitsuBako.Core.Secret (Secret)
newtype Holder = Holder Secret
data Boom = Boom Holder
instance Exception Boom
