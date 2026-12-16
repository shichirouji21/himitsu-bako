-- expect: forbidden-module
-- support:
-- Another Foreign module in the admitted declaration's module.
module HimitsuBako.Shell.Signals (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)
import Foreign.Marshal.Alloc (malloc)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
