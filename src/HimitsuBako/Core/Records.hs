-- | Records and their order (C8, C9, D5, D14, D16). Pure.
module HimitsuBako.Core.Records
  ( Outcome (..)
  , Record (..)
  , Discovery (..)
  , discovery
  , matchesFor
  , fzfInput
  , parseSelection
  , removeDuplicate
  , isRecordName
  , newRecordName
  ) where

import Data.ByteString (ByteString)
import qualified Data.ByteString as B (break, dropWhileEnd, isSuffixOf, null, pack, drop)
import qualified Data.ByteString.Char8 as BC (pack)
import Data.List (sortOn)
import Data.Word (Word8)

import HimitsuBako.Core.Name (StoredName, storedBytes)

-- | A5's three outcomes for one file.
data Outcome
  = Decrypted !StoredName  -- ^ strict: the copied name is made when the outcome is (PD-8)
  | Unreadable
  | ToolFailureOutcome ByteString  -- ^ the cause
  deriving (Eq, Show)

data Record = Record
  { recordPath :: ByteString
  , recordName :: StoredName
  }
  deriving (Eq, Show)

data Discovery = Discovery
  { readable :: [Record]  -- ^ in bytewise path order
  , unreadable :: [ByteString]  -- ^ paths, in path order
  }
  deriving (Eq, Show)

-- | Outcomes in path order, or the first tool failure: a tool failure is
-- never "unreadable" (A5).
discovery :: [(ByteString, Outcome)] -> Either ByteString Discovery
discovery outs = case [c | (_, ToolFailureOutcome c) <- outs] of
  (c : _) -> Left c
  [] ->
    Right
      Discovery
        { readable = [Record p n | (p, Decrypted n) <- outs]
        , unreadable = [p | (p, Unreadable) <- outs]
        }

-- | Every record with that name, lowest path first (C8).
matchesFor :: StoredName -> Discovery -> [Record]
matchesFor n d = [r | r <- readable d, recordName r == n]

-- | fzf's input: name TAB path LF, by name bytewise, equal names by path (D14).
fzfInput :: Discovery -> ByteString
fzfInput d = mconcat [storedBytes (recordName r) <> tab <> recordPath r <> lf | r <- sortOn key (readable d)]
  where
    key r = (storedBytes (recordName r), recordPath r)
    tab = B.pack [9]
    lf = B.pack [10]

-- | fzf's output: trailing CR/LF dropped, cut at the first TAB; the path must
-- be an offered record's path, and that record's own name counts (D5).
parseSelection :: Discovery -> ByteString -> Maybe Record
parseSelection d out =
  let line = B.dropWhileEnd (\w -> w == 10 || w == 13) out
      (name, rest) = B.break (== (9 :: Word8)) line
      path = B.drop 1 rest
   in if B.null rest || B.null name || B.null path
        then Nothing
        else case [r | r <- readable d, recordPath r == path] of
          (r : _) -> Just r
          [] -> Nothing

-- | Discovery lists every entry of secrets/ whose name ends in ".age".
isRecordName :: ByteString -> Bool
isRecordName n = BC.pack ".age" `B.isSuffixOf` n

-- | secret.<8 alphanumerics>.age from eight random bytes.
newRecordName :: ByteString -> ByteString
newRecordName token = BC.pack "secret." <> token <> BC.pack ".age"

-- | D16: after a save, a further duplicate is removed only when the second
-- look decrypted it and it still carries the saved name; unreadable, renamed
-- or a tool failure: it stays (A5's one exception).
removeDuplicate :: StoredName -> Outcome -> Bool
removeDuplicate saved (Decrypted n) = n == saved
removeDuplicate _ _ = False
