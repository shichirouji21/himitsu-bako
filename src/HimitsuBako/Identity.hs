-- | Selecting the authoritative identity line from @identity.txt@.
--
-- The baseline uses the first line that is nonblank and not a comment after
-- Go's @TrimSpace@, and ignores everything after it. Only native X25519
-- identities are in scope; cryptographic validation of the candidate is
-- delegated to the age implementation by the caller.
module HimitsuBako.Identity
  ( IdentityCandidate
  , candidateBytes
  , IdentityProblem (..)
  , authoritativeIdentity
  , x25519Prefix
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import HimitsuBako.GoText (goTrimSpace)

-- | The first candidate line. It has the X25519 secret-key prefix but has
-- not yet been validated cryptographically.
newtype IdentityCandidate = IdentityCandidate ByteString
  deriving stock (Eq)

instance Show IdentityCandidate where
  show _ = "IdentityCandidate <redacted>"

candidateBytes :: IdentityCandidate -> ByteString
candidateBytes (IdentityCandidate b) = b

data IdentityProblem
  = NoIdentityLine
  | NotX25519Identity
  deriving stock (Eq, Show)

x25519Prefix :: ByteString
x25519Prefix = "AGE-SECRET-KEY-1"

authoritativeIdentity :: ByteString -> Either IdentityProblem IdentityCandidate
authoritativeIdentity contents =
  case filter isCandidate (map goTrimSpace (BC.split '\n' contents)) of
    [] -> Left NoIdentityLine
    (line : _)
      | x25519Prefix `B.isPrefixOf` line && BC.all isBech32Upper (B.drop (B.length x25519Prefix) line) ->
          Right (IdentityCandidate line)
      | otherwise -> Left NotX25519Identity
  where
    isCandidate line = not (B.null line) && not ("#" `B.isPrefixOf` line)
    isBech32Upper c = c `elem` ("QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L" :: String)
