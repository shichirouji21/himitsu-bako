-- expect: foreign
-- support:
-- The admitted declaration used outside finish.
module HimitsuBako.Shell.Signals (finish, other) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()

other :: IO ()
other = c_signal 15 nullFunPtr >> pure ()
