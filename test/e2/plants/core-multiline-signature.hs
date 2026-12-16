-- expect: core-io
module HimitsuBako.Core.PlantI (f) where
f
  :: Int
  -> IO ()
f _ = pure ()
