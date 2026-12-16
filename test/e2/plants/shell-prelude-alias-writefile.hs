-- expect: prelude-capability
module HimitsuBako.Shell.PlantX (f) where
import qualified Prelude as P
f = P.writeFile "x" "y"
