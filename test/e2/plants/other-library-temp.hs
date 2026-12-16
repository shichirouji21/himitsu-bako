-- expect: forbidden-module
module HimitsuBako.Shell.Files (f) where
import System.Posix.Temp (mkstemp)
f = mkstemp "x"
