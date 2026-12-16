-- expect: R3-target
module HimitsuBako.Shell.Process (stopChild) where
import System.Posix.Signals (signalProcess, sigTERM)
stopChild :: IO ()
stopChild = signalProcess sigTERM (-1)
