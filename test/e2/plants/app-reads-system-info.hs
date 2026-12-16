-- expect: platform
module HimitsuBako.App (main) where
import System.Info (os)
main :: IO ()
main = putStrLn os
