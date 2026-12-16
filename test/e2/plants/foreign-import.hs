-- expect: foreign
module HimitsuBako.Shell.PlantR (c_close) where
foreign import ccall "close" c_close :: Int -> Int
