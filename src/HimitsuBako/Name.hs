-- | Secret names. New and exact-lookup names follow the baseline input
-- rules; names decoded from existing records may be legacy byte strings
-- that the input rules would now reject (for example a tab or CR).
module HimitsuBako.Name
  ( SecretName
  , secretNameBytes
  , NameError (..)
  , validateSecretName
  , trimPromptLine
  , StoredName
  , storedNameBytes
  , storedName
  , storedFromSecret
  , sameName
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B
import qualified Data.ByteString.Char8 as BC

-- | A name accepted from the user: nonempty, no tab, CR or LF.
newtype SecretName = SecretName ByteString
  deriving stock (Eq, Ord, Show)

secretNameBytes :: SecretName -> ByteString
secretNameBytes (SecretName b) = b

data NameError
  = EmptyName
  | NameHasTabOrNewline
  deriving stock (Eq, Show)

validateSecretName :: ByteString -> Either NameError SecretName
validateSecretName raw
  | B.null raw = Left EmptyName
  | BC.any (`elem` ("\t\r\n" :: String)) raw = Left NameHasTabOrNewline
  | otherwise = Right (SecretName raw)

-- | The baseline trims every trailing CR and LF from a prompted line.
trimPromptLine :: ByteString -> ByteString
trimPromptLine = BC.dropWhileEnd (\c -> c == '\r' || c == '\n')

-- | A name decoded from an authenticated record: nonempty and without LF
-- (the first LF ends the name), otherwise arbitrary bytes.
newtype StoredName = StoredName ByteString
  deriving stock (Eq, Ord, Show)

storedNameBytes :: StoredName -> ByteString
storedNameBytes (StoredName b) = b

storedName :: ByteString -> Maybe StoredName
storedName raw
  | B.null raw || BC.elem '\n' raw = Nothing
  | otherwise = Just (StoredName raw)

storedFromSecret :: SecretName -> StoredName
storedFromSecret (SecretName b) = StoredName b

-- | Exact byte equality, without normalization.
sameName :: SecretName -> StoredName -> Bool
sameName (SecretName a) (StoredName b) = a == b
