-- expect: capability
module HimitsuBako.Shell.PlantV (f) where
import System.Posix.User (getUserEntryForID)
f = getUserEntryForID 0
