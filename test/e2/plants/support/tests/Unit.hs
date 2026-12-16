-- A clean unit-test module (stand-in for tests/Unit.hs, classified by its path
-- tests/*.hs): test libraries and core modules only, ByteString with a list.
module Main (main) where

import qualified Data.ByteString as B (pack, unpack)
import Test.QuickCheck (Gen, choose, (===))
import Test.QuickCheck.Gen (vectorOf)
import Test.Tasty (TestTree, defaultMain, testGroup)
import Test.Tasty.HUnit (testCase, (@?=))
import Test.Tasty.QuickCheck (testProperty)

import HimitsuBako.Core.Secret (payloadBytes, secretBytes)

main :: IO ()
main = defaultMain (testGroup "core" [bytes])

bytes :: TestTree
bytes = testGroup "bytes"
  [ testCase "pack" (B.unpack (B.pack [1, 2]) @?= [1, 2])
  , testProperty "round trip" (\ws -> B.unpack (B.pack ws) === ws)
  ]
