-- expect: product-import
module Main (main) where
import Test.Tasty (defaultMain, testGroup)
import HimitsuBako.Shell.Files (readWhole)
main :: IO ()
main = defaultMain (testGroup "files" [])
