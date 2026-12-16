-- expect: secret-show
{-# LANGUAGE GADTs, StandaloneDeriving #-}
module HimitsuBako.Shell.PlantQ (Decrypt (..)) where
import HimitsuBako.Core.Secret (Payload)
data Decrypt where
  DecryptOk :: Payload -> Decrypt
  DecryptFailure :: Int -> Decrypt
deriving instance Show Decrypt
