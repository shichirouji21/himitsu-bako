-- expect: re-export
module HimitsuBako.Shell.Process (spawn, createProcess) where
import System.Process (createProcess, proc)
spawn = createProcess (proc "x" [])
