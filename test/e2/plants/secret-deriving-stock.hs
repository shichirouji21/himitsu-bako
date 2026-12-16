-- expect: secret-show
{-# LANGUAGE DerivingStrategies #-}
module HimitsuBako.Core.PlantF (Clip (..)) where
import HimitsuBako.Core.Secret (Secret)
newtype Clip = Clip Secret
  deriving newtype (Eq)
  deriving stock
    Show
