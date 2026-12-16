-- expect: R2
module HimitsuBako.Shell.Process (spawn) where
import qualified System.Process as P
spawn = 1
createProcess = P.createProcess (P.proc "x" [])
