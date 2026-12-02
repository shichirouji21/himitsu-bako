module Main (main) where

import Core (coreTests)
import Test.Tasty

main :: IO ()
main = defaultMain coreTests
