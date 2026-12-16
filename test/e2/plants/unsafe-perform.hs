-- expect: forbidden-module
module HimitsuBako.Core.PlantQ (f) where
import System.IO.Unsafe (unsafePerformIO)
f = unsafePerformIO (pure 1)
