-- | Conservative classification of a failed official @age --decrypt@ run.
--
-- The age CLI reports every failure with exit status 1, whether the record
-- is corrupt or incompatible (which the baseline skips) or the run failed
-- for an infrastructure reason such as an I/O error (which must stop the
-- operation). Only diagnostics positively known to describe the record's
-- own content are record-local; everything else, including any unknown or
-- future message, is an infrastructure failure. The catalogue was
-- established against age v1.3.1 (see docs/compatibility.md).
module HimitsuBako.AgeFailure
  ( AgeFailure (..)
  , classifyDecryptFailure
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import System.Exit (ExitCode (..))

data AgeFailure
  = -- | The record itself cannot be read with this identity: skip it.
    RecordUnreadable
  | -- | Anything not positively identified as record-local.
    DecryptInfrastructure
  deriving stock (Eq, Show)

classifyDecryptFailure :: ExitCode -> ByteString -> AgeFailure
classifyDecryptFailure (ExitFailure 1) stderrBytes =
  case filter (not . B.null) (BC.lines stderrBytes) of
    (first : others)
      | Just message <- B.stripPrefix "age: error: " first
      , all isAuxiliary others
      , recordLocal message ->
          RecordUnreadable
    _ -> DecryptInfrastructure
  where
    isAuxiliary line = "age: hint: " `B.isPrefixOf` line || "age: report unexpected or unhelpful errors" `B.isPrefixOf` line
classifyDecryptFailure _ _ = DecryptInfrastructure

recordLocal :: ByteString -> Bool
recordLocal message =
  message `elem` exact
    || any endsAtEof eofPrefixes
    || any (`B.isPrefixOf` message) contentPrefixes
  where
    endsAtEof prefix = message `elem` [prefix <> ": EOF", prefix <> ": unexpected EOF"]

exact :: [ByteString]
exact =
  [ "no identity matched any of the recipients"
  , "identity did not match any of the recipients: incorrect identity for recipient block"
  , "bad header MAC"
  , "failed to decrypt and authenticate payload chunk, file may be corrupted or tampered with"
  , "file is passphrase-encrypted but identities were specified with -i/--identity or -j"
  , "invalid header intro"
  , "trailing data after end of encrypted file"
  , "last chunk is empty, try age v1.0.0, and please consider reporting this"
  , "invalid X25519 recipient block"
  , "invalid X25519 recipient block: incorrect file key size"
  , "failed to read header: parsing age header: file is empty"
  ]

-- | Truncation inside the record: the reader reached the end of the
-- regular file. An I/O error would carry its own text instead of EOF.
eofPrefixes :: [ByteString]
eofPrefixes =
  [ "failed to read nonce"
  , "failed to read header: failed to parse header: failed to read line"
  , "failed to read header: parsing age header: failed to read header"
  , "failed to read header: parsing age header: failed to read intro"
  , "failed to read header"
  ]

-- | Parse errors whose text is produced from the record's content.
contentPrefixes :: [ByteString]
contentPrefixes =
  [ "failed to read header: parsing age header: unexpected intro: "
  , "failed to read header: parsing age header: malformed closing line"
  , "failed to read header: failed to parse header: malformed "
  , "failed to parse X25519 recipient: "
  , "invalid X25519 recipient: "
  , "invalid encrypted payload size: "
  ]
