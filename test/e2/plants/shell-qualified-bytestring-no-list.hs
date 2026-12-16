-- expect: import-list
module HimitsuBako.Shell.PlantF (f) where
import qualified Data.ByteString as B
f = B.writeFile "x" B.empty
