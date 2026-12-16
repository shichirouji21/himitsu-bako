-- expect: foreign
-- support:
-- A second foreign declaration beside the admitted one.
module HimitsuBako.Shell.Signals (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))
foreign import ccall unsafe "raise" c_raise :: CInt -> IO CInt

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
