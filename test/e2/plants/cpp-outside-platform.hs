-- expect: platform
{-# LANGUAGE CPP #-}
module HimitsuBako.Shell.PlantJ (f) where
#if defined(darwin_HOST_OS)
f = 1
#else
f = 2
#endif
