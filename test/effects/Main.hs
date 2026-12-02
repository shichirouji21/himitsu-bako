module Main (main) where

import Effects (effectTests)
import Test.Tasty

main :: IO ()
main = defaultMain effectTests
