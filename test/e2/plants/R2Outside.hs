module Main (main) where
import System.Process
spawn :: FilePath -> IO ()
spawn p = () <$ createProcess (proc p [])
main :: IO ()
main = () <$ createProcess (proc "/x" [])
