-- expect: secret-show
{-# LANGUAGE StandaloneDeriving #-}
module HimitsuBako.Core.PlantG (Holder (..)) where
import HimitsuBako.Core.Identity (KeyLine)
data Holder = Holder KeyLine
deriving stock instance Show Holder
