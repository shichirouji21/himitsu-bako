-- expect: foreign
-- support:
-- Another C entity under the admitted form and name.
module HimitsuBako.Shell.Signals (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "system" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
