-- | Secret names (C4). Names are byte strings, compared and ordered bytewise.
module HimitsuBako.Core.Name
  ( EnteredName
  , StoredName
  , NameError (..)
  , validateEntered
  , trimTypedLine
  , enteredBytes
  , storedBytes
  , toStored
  , mkStored
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (any, dropWhileEnd, null)

-- | A name the user entered: non-empty, without TAB, CR or LF.
newtype EnteredName = EnteredName ByteString
  deriving (Eq, Ord, Show)

-- | The first line of a stored payload: any non-empty bytes.
newtype StoredName = StoredName ByteString
  deriving (Eq, Ord, Show)

data NameError = NameEmpty | NameHasTabOrNewline
  deriving (Eq, Show)

validateEntered :: ByteString -> Either NameError EnteredName
validateEntered b
  | B.null b = Left NameEmpty
  | B.any (`elem` [9, 10, 13]) b = Left NameHasTabOrNewline
  | otherwise = Right (EnteredName b)

-- | A typed line loses only its trailing CR and LF bytes (Go's TrimRight "\r\n").
trimTypedLine :: ByteString -> ByteString
trimTypedLine = B.dropWhileEnd (\w -> w == 10 || w == 13)

enteredBytes :: EnteredName -> ByteString
enteredBytes (EnteredName b) = b

storedBytes :: StoredName -> ByteString
storedBytes (StoredName b) = b

toStored :: EnteredName -> StoredName
toStored (EnteredName b) = StoredName b

-- | A stored name from a payload's first line; Nothing when it is empty.
mkStored :: ByteString -> Maybe StoredName
mkStored b
  | B.null b = Nothing
  | otherwise = Just (StoredName b)
