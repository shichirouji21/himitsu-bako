module Main (main) where
import System.Posix.Signals
main :: IO ()
main = signalProcessGroup sigTERM 0
