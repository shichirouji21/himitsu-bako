-- expect: external-import
module Main (main) where
import System.Process (readProcess)
import Test.Tasty (defaultMain, testGroup)
main :: IO ()
main = readProcess "age" [] "" >> defaultMain (testGroup "age" [])
