-- | No Secure Enclave here. The interface of the macOS module, without native
-- code: every step is refused.
module HimitsuBako.Shell.Enclave
  ( Interaction (..)
  , seal
  , unseal
  , syncFully
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (empty)
import System.Posix.Types (Fd)

import HimitsuBako.Core.Enclave (Refusal (..), Sealed, Step (..))

data Interaction = MayAsk | MustNotAsk
  deriving (Eq)

seal :: ByteString -> IO (Either Refusal Sealed)
seal _ = pure (Left nowhere)

unseal :: Interaction -> ByteString -> Sealed -> IO (Either Refusal ByteString)
unseal _ _ _ = pure (Left nowhere)

syncFully :: Fd -> IO (Either Int ())
syncFully _ = pure (Left 38)  -- ENOSYS

nowhere :: Refusal
nowhere = Refusal NoEnclave B.empty 0
