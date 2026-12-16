module Main (main) where
import System.IO.Unsafe (unsafePerformIO)
x :: Int
x = unsafePerformIO (pure 1)
main :: IO ()
main = print x
