module Main (main) where
import System.Posix.Signals
main :: IO ()
main = signalProcess sigTERM 1234
