-- expect: capability
module HimitsuBako.Shell.PlantC (f) where
import System.IO (openFile, IOMode (WriteMode))
f = openFile "x" WriteMode
