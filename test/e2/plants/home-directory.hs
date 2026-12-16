-- expect: external-import
module HimitsuBako.Shell.PlantP (f) where
import System.Directory (getHomeDirectory)
f = getHomeDirectory
