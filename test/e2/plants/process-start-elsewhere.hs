-- expect: R2
module HimitsuBako.Shell.Process (spawn, helper) where
import System.Process (createProcess, proc)
spawn = createProcess (proc "a" [])
helper = createProcess (proc "b" [])
