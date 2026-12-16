-- expect: secret-show
module HimitsuBako.Shell.PlantO (Outcome (..)) where
import HimitsuBako.Core.Secret (Secret)
type Named = (Int, Secret)
data Outcome = Found Named | Missing deriving (Eq, Show)
