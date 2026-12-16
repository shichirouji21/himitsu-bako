-- expect: foreign
-- support:
-- The admitted declaration, word for word, in another module.
module HimitsuBako.Shell.PlantF (finish) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()
