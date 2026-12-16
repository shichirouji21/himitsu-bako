-- expect: external-import
module HimitsuBako.Shell.PlantB (f) where
import qualified System.Process as P
f = P.createProcess (P.proc "x" [])
