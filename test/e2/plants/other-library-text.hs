-- expect: external-import
module HimitsuBako.Shell.PlantG (f) where
import qualified Data.Text.IO as T (writeFile)
f = T.writeFile
