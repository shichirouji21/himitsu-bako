-- expect: secret-exception
{-# LANGUAGE DeriveAnyClass #-}
module HimitsuBako.Shell.PlantN (Failure (..)) where
import Control.Exception (Exception)
import HimitsuBako.Core.Secret (Payload)
data Failure = Failure Payload
  deriving anyclass (Exception)
