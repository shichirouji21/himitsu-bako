-- expect: capability
module HimitsuBako.Shell.Files (f) where
import System.Directory (getHomeDirectory)
f = getHomeDirectory
