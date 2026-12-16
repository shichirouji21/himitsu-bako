-- expect: secret-show
module HimitsuBako.Core.PlantH (Box (..)) where
import HimitsuBako.Core.Secret (Secret)
data Box a = Box a Secret
instance Show a => Show (Box a) where
  show (Box a _) = show a
