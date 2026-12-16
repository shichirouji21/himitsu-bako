-- expect: import-list
module HimitsuBako.Shell.PlantE (f) where
import System.IO hiding (openFile)
f = stdout
