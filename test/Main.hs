module Main (main) where

import Test.Core (coreTests)
import Test.Effects (effectTests)
import Test.Tasty

main :: IO ()
main = defaultMain (testGroup "himitsu-bako" [coreTests, effectTests])
