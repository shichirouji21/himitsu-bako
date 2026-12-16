-- expect: product-import
module Main (main) where
import Test.Tasty (defaultMain, testGroup)
import qualified HimitsuBako.App as App
main :: IO ()
main = defaultMain (testGroup "app" []) >> App.main
