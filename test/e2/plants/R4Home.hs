module Main (main) where
import System.Directory
main :: IO ()
main = getHomeDirectory >>= putStrLn
