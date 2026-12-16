-- expect: prelude-capability
module Main (main) where
import Test.Tasty (defaultMain, testGroup)
main :: IO ()
main = writeFile "out" "" >> defaultMain (testGroup "files" [])
