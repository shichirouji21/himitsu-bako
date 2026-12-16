{-# LANGUAGE CPP #-}
module Main (main) where
main :: IO ()
#if defined(darwin_HOST_OS)
main = pure ()
#else
main = pure ()
#endif
