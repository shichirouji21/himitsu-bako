-- expect: R3-group
module HimitsuBako.Shell.Process (stopChild) where
import System.Posix.Signals (signalProcessGroup, sigTERM)
stopChild = signalProcessGroup sigTERM 4242
