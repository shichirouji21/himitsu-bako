-- expect: forbidden-module
-- support:
-- A Foreign module outside the admitted declaration's module.
module HimitsuBako.Shell.PlantG (nothing) where

import Foreign.Ptr (nullFunPtr)

nothing :: Bool
nothing = nullFunPtr == nullFunPtr
