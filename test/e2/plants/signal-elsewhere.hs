-- expect: R3
module HimitsuBako.Shell.Process (other) where
import System.Posix.Signals (signalProcess, sigTERM)
other = signalProcess sigTERM 4242
