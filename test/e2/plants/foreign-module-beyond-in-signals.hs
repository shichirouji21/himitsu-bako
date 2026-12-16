-- expect: forbidden-module
-- support:
-- A Foreign name beyond what the admitted declaration needs.
module HimitsuBako.Shell.Signals (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, castFunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
