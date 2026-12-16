-- expect: foreign
-- support:
-- A dynamic import beside the admitted declaration.
module HimitsuBako.Shell.Signals (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))
foreign import ccall "dynamic" callIt :: FunPtr (CInt -> IO ()) -> CInt -> IO ()

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
