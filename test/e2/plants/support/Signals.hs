-- The clean neighbour of the foreign plants: the admitted declaration, used in finish only.
module HimitsuBako.Shell.Signals (finish, dieBy) where

import Foreign.C.Types (CInt (..))
import Foreign.Ptr (FunPtr, nullFunPtr)

foreign import ccall unsafe "signal" c_signal :: CInt -> FunPtr (CInt -> IO ()) -> IO (FunPtr (CInt -> IO ()))

finish :: IO ()
finish = c_signal 2 nullFunPtr >> pure ()

-- The profile names this module's self-signal function.
dieBy :: IO ()
dieBy = pure ()
