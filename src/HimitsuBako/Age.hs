-- | Adapter for the official @age@ and @age-keygen@ executables.
--
-- The identity travels only through the child's standard input and the
-- payload only through standard input or output; neither appears in
-- arguments, the environment or diagnostics. Tool diagnostics are kept in
-- memory for classification and never printed.
module HimitsuBako.Age
  ( AgeTools
  , ageToolsAt
  , locateAgeTools
  , AgeError (..)
  , Recipient
  , recipientText
  , Identity
  , identityRecipient
  , validateIdentity
  , generateIdentityLine
  , RecordRead (..)
  , decryptRecord
  , encryptToHandle
  , binaryIntro
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC
import HimitsuBako.AgeFailure
import HimitsuBako.Identity
import HimitsuBako.Platform (ReadProblem (..), currentObject, readRegularFileObserved)
import HimitsuBako.Process
import System.Exit (ExitCode (..))
import System.IO (Handle)

data AgeTools = AgeTools
  { ageProgram :: FilePath
  , keygenProgram :: FilePath
  }

data AgeError
  = AgeToolsMissing
  | -- | A failed or unclassified age run; the text is safe to show.
    AgeRunFailed String
  | IdentityRejected
  deriving stock (Eq, Show)

-- | Tools at explicit paths (used by tests to interpose on age).
ageToolsAt :: FilePath -> FilePath -> AgeTools
ageToolsAt = AgeTools

locateAgeTools :: IO (Either AgeError AgeTools)
locateAgeTools = do
  age <- findProgram "age"
  keygen <- findProgram "age-keygen"
  pure (maybe (Left AgeToolsMissing) Right (AgeTools <$> age <*> keygen))

newtype Recipient = Recipient ByteString
  deriving stock (Eq, Show)

recipientText :: Recipient -> ByteString
recipientText (Recipient r) = r

-- | A first-line identity that the age implementation accepted, with the
-- recipient it derives.
data Identity = Identity
  { identityLine :: IdentityCandidate
  , identityRecipient :: Recipient
  }

keygenTimeout, decryptTimeout, encryptTimeout :: Int
keygenTimeout = 15 * 1000000
decryptTimeout = 120 * 1000000
encryptTimeout = 120 * 1000000

-- | Validate the candidate with @age-keygen -y@ and derive its recipient.
validateIdentity :: AgeTools -> IdentityCandidate -> IO (Either AgeError Identity)
validateIdentity tools candidate = do
  r <-
    runTool
      (spec (keygenProgram tools) ["-y"])
        { specInput = FeedBytes (candidateBytes candidate <> "\n")
        , specTimeoutMicros = Just keygenTimeout
        , specDetachTerminal = True
        }
  pure $ case r of
    Left failure -> Left (AgeRunFailed ("age-keygen " ++ show failure))
    Right res -> case (resultExit res, BC.lines (resultOutput res)) of
      (ExitSuccess, [line]) | isRecipient line -> Right (Identity candidate (Recipient line))
      (ExitSuccess, _) -> Left (AgeRunFailed "age-keygen returned an unexpected recipient")
      (ExitFailure _, _) -> Left IdentityRejected
  where
    isRecipient line = "age1" `B.isPrefixOf` line && BC.all (`elem` ("qpzry9x8gf2tvdw0s3jn54khce6mua7l" :: String)) (B.drop 4 line)

-- | Generate a new identity and return only its key line. A future tool
-- that defaults to another key type is refused rather than adopted.
generateIdentityLine :: AgeTools -> IO (Either AgeError IdentityCandidate)
generateIdentityLine tools = do
  r <-
    runTool
      (spec (keygenProgram tools) [])
        { specTimeoutMicros = Just keygenTimeout
        , specDetachTerminal = True
        }
  pure $ case r of
    Left failure -> Left (AgeRunFailed ("age-keygen " ++ show failure))
    Right res
      | resultExit res /= ExitSuccess -> Left (AgeRunFailed "age-keygen failed")
      | otherwise -> case authoritativeIdentity (resultOutput res) of
          Right candidate -> Right candidate
          Left _ -> Left (AgeRunFailed "age-keygen did not produce an X25519 identity")

-- | Header line of the binary age envelope; ASCII armor and other
-- encodings are outside the store format.
binaryIntro :: ByteString
binaryIntro = "age-encryption.org/v1\n"

data RecordRead
  = -- | Authenticated plaintext and the ciphertext bytes that were checked.
    RecordPlaintext ByteString ByteString
  | -- | Positively identified as unreadable for this record only.
    RecordSkipped
  | -- | The path named another object after age read it than the one whose
    -- bytes were checked: the observation is discarded.
    RecordChanged
  deriving stock (Eq)

-- | Redacted: plaintext never appears in diagnostics.
instance Show RecordRead where
  show = \case
    RecordPlaintext p c -> "RecordPlaintext <" ++ show (B.length p) ++ " bytes> <" ++ show (B.length c) ++ " ciphertext bytes>"
    RecordSkipped -> "RecordSkipped"
    RecordChanged -> "RecordChanged"

-- | Read and decrypt one discovered record. The complete age stream must
-- be consumed and the child must succeed before any plaintext is used.
--
-- age opens the path itself, so the bytes checked here and the plaintext
-- it returns are tied to one observation: the path must name the same file
-- object (device, inode, status change time) before the read and after age
-- has finished. Otherwise the result is 'RecordChanged'.
decryptRecord :: AgeTools -> Identity -> FilePath -> IO (Either AgeError RecordRead)
decryptRecord tools identity path = do
  ciphertext <- readRegularFileObserved path
  case ciphertext of
    Left (EntryUnavailable _) -> pure (Right RecordSkipped)
    Left NotRegularFile -> pure (Right RecordSkipped)
    Left (ReadFailed _) -> pure (Left (AgeRunFailed "could not read a secret file"))
    Right (bytes, observed)
      | not (binaryIntro `B.isPrefixOf` bytes) -> pure (Right RecordSkipped)
      | otherwise -> do
          r <-
            runTool
              (spec (ageProgram tools) ["--decrypt", "-i", "-", "--", path])
                { specInput = FeedBytes (candidateBytes (identityLine identity) <> "\n")
                , specErrors = CaptureErrors
                , specTimeoutMicros = Just decryptTimeout
                , specDetachTerminal = True
                }
          after <- currentObject path
          pure $ case r of
            Left failure -> Left (AgeRunFailed ("age " ++ show failure))
            Right _ | after /= Just observed -> Right RecordChanged
            Right res -> case resultExit res of
              ExitSuccess -> Right (RecordPlaintext (resultOutput res) bytes)
              code -> case classifyDecryptFailure code (resultErrors res) of
                RecordUnreadable -> Right RecordSkipped
                DecryptInfrastructure -> Left (AgeRunFailed "age could not complete a decryption")

-- | Encrypt the payload to the recipient, writing the binary ciphertext to
-- the given (private, not yet published) handle.
encryptToHandle :: AgeTools -> Recipient -> ByteString -> Handle -> IO (Either AgeError ())
encryptToHandle tools (Recipient recipient) payload out = do
  r <-
    runTool
      (spec (ageProgram tools) ["--encrypt", "-r", BC.unpack recipient])
        { specInput = FeedBytes payload
        , specOutput = OutputTo out
        , specErrors = CaptureErrors
        , specTimeoutMicros = Just encryptTimeout
        , specDetachTerminal = True
        }
  pure $ case r of
    Left failure -> Left (AgeRunFailed ("age " ++ show failure))
    Right res
      | resultExit res == ExitSuccess -> Right ()
      | otherwise -> Left (AgeRunFailed "age could not encrypt the secret")
