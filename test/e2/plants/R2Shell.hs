module Main (main) where
import System.Process
spawn :: String -> IO ()
spawn c = () <$ createProcess (shell c)
main :: IO ()
main = spawn "age -d"
