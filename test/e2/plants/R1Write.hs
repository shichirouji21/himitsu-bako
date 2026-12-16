module Main (main) where
main :: IO ()
main = writeFile "staged" "secret"
